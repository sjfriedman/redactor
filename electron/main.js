const { app, BrowserWindow, dialog, ipcMain } = require("electron");
const path = require("path");
const fs = require("fs");
const { spawn } = require("child_process");

const BACKEND_HOST = "127.0.0.1";
const BACKEND_PORT = 8000;
const HEALTH_URL = `http://${BACKEND_HOST}:${BACKEND_PORT}/health`;
const VITE_URL = "http://127.0.0.1:5173";

let mainWindow = null;
let backendProcess = null;
let spawnedBackend = false;

function repoRoot() {
  return path.join(__dirname, "..");
}

function pythonPath() {
  const venv = path.join(repoRoot(), "backend", ".venv");
  const win = path.join(venv, "Scripts", "python.exe");
  const unix = path.join(venv, "bin", "python");
  if (fs.existsSync(win)) return win;
  if (fs.existsSync(unix)) return unix;
  return null;
}

async function waitFor(url, timeoutMs) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const res = await fetch(url);
      if (res.ok) return true;
    } catch {
      // still starting
    }
    await new Promise((resolve) => setTimeout(resolve, 300));
  }
  return false;
}

async function ensureBackend() {
  try {
    const res = await fetch(HEALTH_URL);
    if (res.ok) return;
  } catch {
    // not running
  }

  const python = pythonPath();
  if (!python) {
    await dialog.showErrorBox(
      "Python venv missing",
      "Create backend/.venv, then:\n\ncd presidio\npython3 -m venv backend/.venv\nsource backend/.venv/bin/activate  (Windows: backend\\.venv\\Scripts\\activate)\npip install -r requirements.txt\npython -m spacy download en_core_web_lg",
    );
    throw new Error("venv missing");
  }

  backendProcess = spawn(
    python,
    ["-m", "uvicorn", "app.main:app", "--host", BACKEND_HOST, "--port", String(BACKEND_PORT)],
    {
      cwd: path.join(repoRoot(), "backend"),
      stdio: "inherit",
      windowsHide: true,
      env: { ...process.env, MPLBACKEND: "Agg" },
    },
  );
  spawnedBackend = true;
  backendProcess.on("exit", (code) => {
    if (spawnedBackend) {
      backendProcess = null;
    }
    if (code && code !== 0) {
      console.error(`uvicorn exited with code ${code}`);
    }
  });

  const up = await waitFor(HEALTH_URL, 30000);
  if (!up) {
    await dialog.showErrorBox(
      "Engine failed to start",
      "uvicorn did not become healthy on 127.0.0.1:8000. Check the terminal for Python errors.",
    );
    throw new Error("backend failed");
  }
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1320,
    height: 860,
    minWidth: 960,
    minHeight: 640,
    backgroundColor: "#12141a",
    title: "Local PDF Redactor",
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  const startUrl = process.env.ELECTRON_START_URL || VITE_URL;
  mainWindow.loadURL(startUrl);
  mainWindow.on("closed", () => {
    mainWindow = null;
  });
}

ipcMain.handle("save-pdf", async (_event, defaultName, data) => {
  const result = await dialog.showSaveDialog(mainWindow ?? undefined, {
    title: "Save redacted PDF",
    defaultPath: defaultName,
    filters: [{ name: "PDF", extensions: ["pdf"] }],
  });
  if (result.canceled || !result.filePath) {
    return { saved: false };
  }
  const buffer = Buffer.isBuffer(data) ? data : Buffer.from(data);
  fs.writeFileSync(result.filePath, buffer);
  return { saved: true, filePath: result.filePath };
});

app.whenReady().then(async () => {
  try {
    await ensureBackend();
    createWindow();
  } catch {
    app.quit();
  }
});

app.on("window-all-closed", () => {
  app.quit();
});

app.on("before-quit", () => {
  try {
    fetch(`http://${BACKEND_HOST}:${BACKEND_PORT}/cleanup`, { method: "POST" }).catch(
      () => {},
    );
  } catch {
    // ignore
  }
  if (spawnedBackend && backendProcess && !backendProcess.killed) {
    backendProcess.kill();
  }
});
