# Arca Command Portal: VS Code launcher

A zero-dependency extension: Node built-ins plus the `vscode` API, with no npm install and no build step.

- **Status bar:** an `Arca` item (pulse codicon) at the left. VS Code status bar items accept codicons only, so the custom mark appears in the Activity Bar instead.
- **Activity Bar:** the Arca mark (`media/arca.svg`). It opens a *Command Portal* view with buttons for Open, Stop and Show Log. Showing the view also opens the portal; turn this off with `arcaPortal.openOnViewClick`.

## What a click does

1. It sends `GET http://127.0.0.1:8740/api/health`.
2. If the portal is not running, it starts `.venv/bin/python scripts/arca_portal.py --port 8740` from the repository root as a detached background process, with `OMP_NUM_THREADS=1`. The log goes to `$TMPDIR/arca-portal.log`.
3. It waits up to 15 s for `/api/health` to return 200.
4. It opens the portal in the system browser, or in VS Code's Simple Browser if you set `arcaPortal.openIn` to `simpleBrowser`.

**Arca: Stop Command Portal** stops only a process that this window started.

## Install

```bash
bash tools/vscode-arca-portal/install.sh
```

The script does three things:

- It packs `dist/arca-portal-0.1.0.vsix` and installs it with the `code` CLI. If the CLI is missing, it symlinks this folder into `~/.vscode/extensions` instead.
- It adds `.vscode/tasks.json` with the task **Arca Portal: start**, if the repository has no `tasks.json` yet.
- After it finishes, reload the VS Code window.

## Settings

| Setting | Default | |
|---|---|---|
| `arcaPortal.port` | `8740` | must match `configs/arca_portal_v1.json` |
| `arcaPortal.openIn` | `browser` | or `simpleBrowser` |
| `arcaPortal.pythonPath` | `.venv/bin/python` | relative to the repository root |
| `arcaPortal.repoPath` | empty | default: the workspace folder holding `scripts/arca_portal.py`, else the path recorded by `install.sh` |
| `arcaPortal.openOnViewClick` | `true` | open the portal when the Arca view is shown |

## Boundaries

The portal is read-only, GET only and bound to 127.0.0.1. The extension makes no network call other than that loopback health check.
