#!/usr/bin/env python3
"""Download the Qwen 2.5 1.5B GGUF used as the local PII filter."""

from __future__ import annotations

import shutil
import ssl
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.judge import DEFAULT_MODEL_NAME, model_path, models_dir

MODEL_URL = (
    "https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/"
    f"{DEFAULT_MODEL_NAME}"
)


def _ssl_context() -> ssl.SSLContext:
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def _download_urllib(dest: Path) -> None:
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=_ssl_context()))
    with opener.open(MODEL_URL) as response, dest.open("wb") as handle:
        shutil.copyfileobj(response, handle)


def _download_curl(dest: Path) -> None:
    curl = shutil.which("curl")
    if not curl:
        raise RuntimeError("curl is not on PATH")
    subprocess.run(
        [curl, "-L", "--fail", "--retry", "3", "-o", str(dest), MODEL_URL],
        check=True,
    )


def main() -> int:
    dest = model_path()
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and dest.stat().st_size > 1_000_000:
        print(f"Already present: {dest}")
        return 0

    print(f"Downloading {DEFAULT_MODEL_NAME} (~1GB) to {dest}")
    tmp = dest.with_suffix(dest.suffix + ".part")
    if tmp.exists():
        tmp.unlink()
    try:
        try:
            _download_urllib(tmp)
        except Exception as exc:
            print(f"Python download failed ({exc}). Trying curl…")
            _download_curl(tmp)
        tmp.replace(dest)
    except Exception as exc:
        if tmp.exists():
            tmp.unlink()
        print(f"Download failed: {exc}", file=sys.stderr)
        print(f"Manual URL: {MODEL_URL}", file=sys.stderr)
        print(f"Save it as: {dest}", file=sys.stderr)
        return 1

    print(f"Saved {dest} ({dest.stat().st_size} bytes)")
    print(f"Models directory: {models_dir()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
