# Local judge model

Optional Qwen 2.5 1.5B GGUF used to drop greedy name/address boxes.

From the backend venv:

```bash
pip install llama-cpp-python
python scripts/download_judge_model.py
```

That writes `qwen2.5-1.5b-instruct-q4_k_m.gguf` here (~1GB). Override the path with `REDACT_JUDGE_MODEL`.
