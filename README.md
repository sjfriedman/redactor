# Redactor

Desktop app that redacts PII from PDFs **on your machine**. Open a PDF, run on-device detection (Tesseract + Microsoft Presidio), dismiss or add blackout boxes, then save a flattened copy. Nothing is uploaded.

The window is Electron. The engine is FastAPI on `127.0.0.1:8000`. The UI is on `127.0.0.1:5173`.

You need **Python 3.10+**, **Node.js 18+**, and **Tesseract**. Open your platform below.

<details>
<summary><strong>macOS setup</strong></summary>

### 1. Tesseract

Used to read text and word boxes from each page. Detection runs on that OCR output.

```bash
brew install tesseract
```

Confirm with `tesseract --version`.

### 2. Python engine

```bash
python3 -m venv backend/.venv
source backend/.venv/bin/activate
pip install -r requirements.txt
python -m spacy download en_core_web_lg
```

`en_core_web_lg` is about 560MB and is required for name/address detection.

`llama-cpp-python` is in `requirements.txt`. After the venv is active, download the optional name filter (Qwen 2.5 1.5B, ~1GB):

```bash
python backend/scripts/download_judge_model.py
```

If that model is present, **Basic PII** can drop detector false positives. Detection still works without it.

### 3. Node packages

```bash
npm install
```

This also installs the Vite/React UI under `frontend/`.

### Daily use

```bash
npm run dev
```

That starts the UI on `http://127.0.0.1:5173` and opens the Electron window. Electron starts uvicorn on `127.0.0.1:8000` if it is not already running.

To run the engine by itself (browser-only, no Electron):

```bash
npm run backend
npm run frontend
```

Then open `http://127.0.0.1:5173`. Saving uses the browser download instead of a native file picker.

</details>

<details>
<summary><strong>Windows setup</strong></summary>

Use **PowerShell** or **Command Prompt**. Install [Python 3.10+](https://www.python.org/downloads/) (check **Add python.exe to PATH**) and [Node.js 18+](https://nodejs.org/) first.

### 1. Tesseract

Used to read text and word boxes from each page. Detection runs on that OCR output.

```powershell
winget install --id UB-Mannheim.TesseractOCR -e
```

Close and reopen the terminal so `tesseract` is on `PATH`. Confirm with `tesseract --version`.

### 2. Python engine

```bat
python -m venv backend\.venv
backend\.venv\Scripts\activate
pip install -r requirements.txt
python -m spacy download en_core_web_lg
```

`en_core_web_lg` is about 560MB and is required for name/address detection.

`llama-cpp-python` is in `requirements.txt`. After the venv is active, download the optional name filter (Qwen 2.5 1.5B, ~1GB):

```bat
python backend\scripts\download_judge_model.py
```

If that model is present, **Basic PII** can drop detector false positives. Detection still works without it.

### 3. Node packages

```bat
npm install
```

This also installs the Vite/React UI under `frontend/`.

### Daily use

```bat
npm run dev
```

That starts the UI on `http://127.0.0.1:5173` and opens the Electron window. Electron starts uvicorn on `127.0.0.1:8000` if it is not already running.

To run the engine by itself (browser-only, no Electron):

```bat
npm run backend
npm run frontend
```

Then open `http://127.0.0.1:5173`. Saving uses the browser download instead of a native file picker.

</details>

## Workflow

1. Open or drop a PDF. Pages are rasterized locally at 200 DPI. Detect PII uses the PDF text layer when the page has selectable words; scans fall back to Tesseract.
2. Optionally limit which pages to scan (page field or thumbnails). Click **Detect PII**. Boxes appear for emails, phones, names, and addresses. Amounts stay visible unless **Amounts** is on. Dates stay visible unless **Dates** is on. **Basic PII** uses a local Qwen model when you have downloaded it, and reviews every detector hit with surrounding text.
3. **Restore** clicks a false positive off. **Draw region** drags a blackout. **Select text** snaps to words. **Undo** reverses the last add/remove.
4. **Export PDF** writes a new file of images only, so original text is not selectable underneath. The source PDF is never overwritten.

## Layout

- `backend/` — FastAPI: `/open`, `/analyze`, `/words`, `/export`
- `frontend/` — Vite + React review canvas
- `electron/` — window, backend spawn, save dialog

## Notes

- Detection is a first pass. Always eye-check every page before sharing.
- If Tesseract, the spaCy model, or the optional Qwen judge is missing, Detect PII returns an install message instead of a stack trace.
- Optional: copy `.env.example` to `.env` and set `REDACT_JUDGE_MODEL` or `REDACT_JUDGE_MODELS_DIR` if the GGUF is not in `backend/models/`.
- Job files live in a temp folder and are removed on export cleanup or when the app quits.
