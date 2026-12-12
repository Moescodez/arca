"""Live-record write guard for the test suite.

tests/conftest.py installs Guard in the pytest process and puts this folder on PYTHONPATH, so every Python
subprocess a test starts loads this file as `sitecustomize` and installs the same guard from the environment:

  THESISIQ_TEST_WRITE_GUARD_ROOTS  absolute folders tests must not write to, joined with os.pathsep
  THESISIQ_TEST_WRITE_GUARD        "enforce" (default: block and record) or "record" (record only, for diagnosis)
  THESISIQ_TEST_WRITE_GUARD_LOG    JSONL file where a subprocess records each write it attempted
  THESISIQ_TEST_OVERLAY_REPO, THESISIQ_TEST_OVERLAY   repository and clone folder for Overlay (below)

A write is any open for writing, create, rename, delete, mkdir of a new folder, truncate, link or SQLite connection
under a root. Reads are untouched. Standard library only: the project venv and the system python3 both load it.
Without THESISIQ_TEST_WRITE_GUARD_ROOTS (any process outside the test suite) importing this file does nothing.
"""
import errno
import json
import os
import sys
import threading

_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC
_EVENTS = frozenset({
    "open", "os.rename", "os.remove", "os.rmdir", "os.mkdir", "os.truncate", "os.link", "os.symlink",
    "shutil.rmtree", "sqlite3.connect",
})


class Guard:
    """sys.addaudithook callable. Audit hooks cannot be removed, so `active` switches it off instead."""

    def __init__(self, roots, mode="enforce", on_violation=None):
        self.roots = tuple(os.path.abspath(str(r)).rstrip(os.sep) for r in roots)
        self.mode = mode
        self.on_violation = on_violation
        self.active = True
        self._local = threading.local()

    def guarded(self, path):
        """Absolute form of `path` if it lies under a root, else None."""
        if path is None or isinstance(path, int):
            return None
        try:
            p = os.path.abspath(os.fsdecode(path))
        except (TypeError, ValueError):
            return None
        for root in self.roots:
            if p == root or p.startswith(root + os.sep):
                return p
        return None

    def guarded_at(self, path, dir_fd):
        """Like guarded(), but a path relative to a directory descriptor cannot be placed: shutil.rmtree and
        pytest's temp-folder cleanup pass bare names such as "data" there. An rmtree of a guarded folder is still
        caught by its own shutil.rmtree event, which carries the absolute path."""
        if dir_fd not in (None, -1) and not isinstance(path, int):  # CPython reports "no dir_fd" as -1
            try:
                if not os.path.isabs(os.fsdecode(path)):
                    return None
            except (TypeError, ValueError):
                return None
        return self.guarded(path)

    def target(self, event, args):
        args = tuple(args) + (None, None, None, None)
        if event == "open":
            path, mode, flags = args[:3]
            if isinstance(mode, str):
                writes = any(c in mode for c in "wax+")
            else:
                writes = isinstance(flags, int) and bool(flags & _WRITE_FLAGS)
            return self.guarded(path) if writes else None
        if event in ("os.rename", "os.link"):  # (src, dst, src_dir_fd, dst_dir_fd)
            found = self.guarded_at(args[1], args[3])
            return found or (self.guarded_at(args[0], args[2]) if event == "os.rename" else None)
        if event == "os.symlink":  # (src, dst, dir_fd)
            return self.guarded_at(args[1], args[2])
        if event == "os.mkdir":  # (path, mode, dir_fd)
            p = self.guarded_at(args[0], args[2])
            return p if p and not os.path.isdir(p) else None
        if event in ("os.remove", "os.rmdir", "shutil.rmtree"):  # (path, dir_fd)
            return self.guarded_at(args[0], args[1])
        return self.guarded(args[0])  # os.truncate, sqlite3.connect

    def __call__(self, event, args):
        if event not in _EVENTS or not self.active or getattr(self._local, "busy", False):
            return
        target = self.target(event, args)
        if target is None:
            return
        self._local.busy = True
        try:
            if self.on_violation is not None:
                self.on_violation(event, target)
        finally:
            self._local.busy = False
        if self.mode == "enforce":
            raise PermissionError(errno.EACCES, f"test write guard: tests may not write live files ({event})", target)


class Overlay:
    """Point module-level path constants of project modules at a copy-on-write clone of data/, reports/ and logs/.

    Installed as the first sys.meta_path finder: right after a project module (src.*, configs.*, main) executes, every
    module-level Path or absolute str under `repo`/data, /reports or /logs is rewritten to the same place under `root`.
    Tests then read the same contents as the live tree and write only the clone. Paths built at call time from the
    repository root are not rewritten; the write guard catches those.
    """

    PREFIXES = ("src.", "configs.")
    # reports/ is NOT redirected: it is the frozen, read-mostly evidence store, and research code derives
    # repository-relative paths and self-hashing plans from those constants (research_workbench, the M2K specs,
    # replay_service, strategy_evidence), which a clone path breaks. The write guard still blocks and fails every
    # test write under the real reports/; call-time writers that honour THESIQ_REPORTS_DIR still go to the clone.
    REDIRECTED = ("data", "logs")
    # Never cloned or redirected: licensed provider bars (data/futures/massive mixes partitions, including the sealed
    # holdout), private Databento history and the forward C1 ledger. Reads keep their real, binding-checked paths; the
    # write guard blocks any test write there.
    NOT_REDIRECTED = ("data/futures", "data/historical")
    NAMES = ("src", "configs", "main")

    def __init__(self, repo, root):
        repo, root = os.path.abspath(str(repo)), os.path.abspath(str(root))
        self.repo, self.root = repo, root
        self.pairs = tuple((os.path.join(repo, n), os.path.join(root, n)) for n in self.REDIRECTED)

    def wants(self, name):
        return name in self.NAMES or name.startswith(self.PREFIXES)

    def map_path(self, text):
        # A constant that is exactly the reports/ root (REPORTS = ROOT / "reports", used for timestamped report files)
        # is redirected; deeper reports/ constants (frozen evidence stores) keep their real paths.
        if text == os.path.join(self.repo, "reports"):
            return os.path.join(self.root, "reports")
        for keep in self.NOT_REDIRECTED:
            real = os.path.join(self.repo, keep)
            if text == real or text.startswith(real + os.sep):
                return None
        for live, clone in self.pairs:
            if text == live or text.startswith(live + os.sep):
                return clone + text[len(live):]
        return None

    def redirect(self, module):
        from pathlib import PurePath

        for name, value in list(vars(module).items()):
            if name.startswith("__"):
                continue
            if isinstance(value, PurePath):
                mapped = self.map_path(str(value))
                if mapped is not None:
                    setattr(module, name, type(value)(mapped))
            elif isinstance(value, str) and value.startswith(os.sep):
                mapped = self.map_path(value)
                if mapped is not None:
                    setattr(module, name, mapped)

    def find_spec(self, name, path=None, target=None):
        if not self.wants(name):
            return None
        for finder in sys.meta_path:
            if finder is self or not hasattr(finder, "find_spec"):
                continue
            spec = finder.find_spec(name, path, target)
            if spec is not None:
                break
        else:
            return None
        if spec.loader is not None and hasattr(spec.loader, "exec_module"):
            spec.loader = _RedirectingLoader(spec.loader, self)
        return spec

    def install(self):
        sys.meta_path.insert(0, self)
        for name, module in list(sys.modules.items()):
            if module is not None and self.wants(name):
                self.redirect(module)
        return self


class _RedirectingLoader:
    def __init__(self, loader, overlay):
        self._loader = loader
        self._overlay = overlay

    def __getattr__(self, name):
        return getattr(self._loader, name)

    def create_module(self, spec):
        return self._loader.create_module(spec)

    def exec_module(self, module):
        self._loader.exec_module(module)
        self._overlay.redirect(module)


def _overlay_from_environment():
    repo = os.environ.get("THESISIQ_TEST_OVERLAY_REPO", "")
    root = os.environ.get("THESISIQ_TEST_OVERLAY", "")
    if not repo or not root:
        return None
    return Overlay(repo, root).install()


def _install_from_environment():
    roots = os.environ.get("THESISIQ_TEST_WRITE_GUARD_ROOTS", "")
    if not roots:
        return None
    log_path = os.environ.get("THESISIQ_TEST_WRITE_GUARD_LOG", "")
    lock = threading.Lock()

    def record(event, target):
        if not log_path:
            return
        row = {"pid": os.getpid(), "argv": list(sys.argv[:6]), "thread": threading.current_thread().name,
               "event": event, "path": target}
        with lock, open(log_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")

    guard = Guard(roots.split(os.pathsep), os.environ.get("THESISIQ_TEST_WRITE_GUARD", "enforce"), record)
    sys.addaudithook(guard)
    return guard


SUBPROCESS_GUARD = _install_from_environment()
SUBPROCESS_OVERLAY = _overlay_from_environment()
