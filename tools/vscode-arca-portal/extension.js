// Arca Command Portal launcher. Zero dependencies: Node built-ins and the vscode API only.
// Click -> GET http://127.0.0.1:<port>/api/health. If the portal is not up, start
// `<python> scripts/arca_portal.py --port <port>` detached (log in the OS temp folder), wait for a 200, then open it.
"use strict";
const vscode = require("vscode");
const http = require("http");
const cp = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const LOG = path.join(os.tmpdir(), "arca-portal.log");
const WAIT_MS = 15000;
let status;
let busy = false;

function settings() {
  const c = vscode.workspace.getConfiguration("arcaPortal");
  return {
    port: c.get("port", 8740),
    openIn: c.get("openIn", "browser"),
    python: c.get("pythonPath", ".venv/bin/python"),
    repoPath: c.get("repoPath", ""),
    openOnView: c.get("openOnViewClick", true),
  };
}

const isRepo = (p) => !!p && fs.existsSync(path.join(p, "scripts", "arca_portal.py"));

function repoRoot(cfg) {
  if (isRepo(cfg.repoPath)) return cfg.repoPath;
  for (const f of vscode.workspace.workspaceFolders || []) if (isRepo(f.uri.fsPath)) return f.uri.fsPath;
  try {
    const rec = JSON.parse(fs.readFileSync(path.join(__dirname, "repo.json"), "utf8")).repo;   // written by install.sh
    if (isRepo(rec)) return rec;
  } catch (_) { /* not installed through install.sh */ }
  const up = path.resolve(__dirname, "..", "..");                                              // symlinked from the repo
  return isRepo(up) ? up : null;
}

function health(port) {
  return new Promise((resolve) => {
    const req = http.get({ host: "127.0.0.1", port, path: "/api/health", timeout: 1500, headers: { Host: `127.0.0.1:${port}` } }, (res) => {
      let body = "";
      res.setEncoding("utf8");
      res.on("data", (c) => { body += c; });
      res.on("end", () => {
        try { resolve(res.statusCode === 200 && JSON.parse(body).service === "arca-portal"); } catch (_) { resolve(false); }
      });
    });
    req.on("timeout", () => { req.destroy(); resolve(false); });
    req.on("error", () => resolve(false));
  });
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function lastLogLine() {
  try { return fs.readFileSync(LOG, "utf8").trim().split("\n").pop().slice(0, 300); } catch (_) { return `see ${LOG}`; }
}

function setStatus(state) {
  const look = {
    up: ["$(pulse) Arca", "Arca Command Portal is running. Click to open."],
    down: ["$(pulse) Arca", "Arca Command Portal: click to start and open (127.0.0.1; desk actions write only the PAPER journal and the live cache)."],
    starting: ["$(sync~spin) Arca", "Starting the Arca Command Portal…"],
    error: ["$(warning) Arca", "The Arca Command Portal did not start. Click to retry; see 'Arca: Show Command Portal Log'."],
  }[state];
  status.text = look[0];
  status.tooltip = look[1];
}

function start(root, cfg, ctx) {
  const py = path.isAbsolute(cfg.python) ? cfg.python : path.join(root, cfg.python);
  if (!fs.existsSync(py)) throw new Error(`Python not found at ${py} (setting arcaPortal.pythonPath)`);
  const out = fs.openSync(LOG, "a");
  const child = cp.spawn(py, ["scripts/arca_portal.py", "--port", String(cfg.port)], {
    cwd: root, detached: true, stdio: ["ignore", out, out], env: { ...process.env, OMP_NUM_THREADS: "1" },
  });
  let exited = null;
  child.on("exit", (code) => { exited = code; });
  child.unref();
  fs.closeSync(out);
  ctx.workspaceState.update("arcaPortal.pid", child.pid);
  return () => exited;
}

async function open(ctx) {
  if (busy) return;
  busy = true;
  const cfg = settings();
  const url = `http://127.0.0.1:${cfg.port}/`;
  try {
    if (!(await health(cfg.port))) {
      const root = repoRoot(cfg);
      if (!root) throw new Error("Repository not found: open the arca folder or set arcaPortal.repoPath.");
      setStatus("starting");
      const exited = start(root, cfg, ctx);
      const t0 = Date.now();
      let up = false;
      while (Date.now() - t0 < WAIT_MS) {
        await sleep(300);
        if (await health(cfg.port)) { up = true; break; }
        if (exited() !== null) break;
      }
      if (!up) throw new Error(exited() !== null
        ? `The portal exited (code ${exited()}): ${lastLogLine()}`
        : `No /api/health 200 within ${WAIT_MS / 1000}s. Log: ${LOG}`);
    }
    setStatus("up");
    if (cfg.openIn === "simpleBrowser") await vscode.commands.executeCommand("simpleBrowser.show", url);
    else await vscode.env.openExternal(vscode.Uri.parse(url));
  } catch (e) {
    setStatus("error");
    vscode.window.showErrorMessage(`Arca Portal: ${e.message}`, "Show Log").then((c) => { if (c) showLog(); });
  } finally {
    busy = false;
  }
}

async function stop(ctx) {
  const pid = ctx.workspaceState.get("arcaPortal.pid");
  if (!pid) { vscode.window.showInformationMessage("Arca Portal: this window did not start a portal process."); return; }
  try { process.kill(pid, "SIGINT"); } catch (_) { /* already gone */ }
  ctx.workspaceState.update("arcaPortal.pid", undefined);
  await sleep(400);
  setStatus((await health(settings().port)) ? "up" : "down");
}

function showLog() {
  if (fs.existsSync(LOG)) vscode.window.showTextDocument(vscode.Uri.file(LOG), { preview: true });
  else vscode.window.showInformationMessage(`Arca Portal: no log yet (${LOG}).`);
}

function activate(ctx) {
  status = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 100);
  status.command = "arcaPortal.open";
  setStatus("down");
  status.show();
  health(settings().port).then((up) => setStatus(up ? "up" : "down"));

  const empty = new vscode.EventEmitter();
  const view = vscode.window.createTreeView("arcaPortal.home", {
    treeDataProvider: { onDidChangeTreeData: empty.event, getTreeItem: (x) => x, getChildren: () => [] },
  });
  view.onDidChangeVisibility((e) => { if (e.visible && settings().openOnView) open(ctx); });

  ctx.subscriptions.push(
    status, view, empty,
    vscode.commands.registerCommand("arcaPortal.open", () => open(ctx)),
    vscode.commands.registerCommand("arcaPortal.stop", () => stop(ctx)),
    vscode.commands.registerCommand("arcaPortal.showLog", showLog),
  );
}

function deactivate() {}

module.exports = { activate, deactivate, _test: { health, repoRoot, isRepo } };
