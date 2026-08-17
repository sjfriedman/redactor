const { spawn } = require("child_process");
const fs = require("fs");
const path = require("path");

const root = path.join(__dirname, "..");
const venv = path.join(root, "backend", ".venv");
const win = path.join(venv, "Scripts", "python.exe");
const unix = path.join(venv, "bin", "python");
const python = fs.existsSync(win) ? win : fs.existsSync(unix) ? unix : null;

if (!python) {
  console.error(
    "backend/.venv not found. Create it first:\n  cd presidio && python3 -m venv backend/.venv && backend/.venv/bin/pip install -r requirements.txt && backend/.venv/bin/python -m spacy download en_core_web_lg",
  );
  process.exit(1);
}

const child = spawn(
  python,
  ["-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000"],
  {
    cwd: path.join(root, "backend"),
    stdio: "inherit",
    windowsHide: true,
    env: { ...process.env, MPLBACKEND: "Agg" },
  },
);

child.on("exit", (code) => process.exit(code ?? 0));
