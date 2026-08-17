from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Sequence

DEFAULT_MODEL_NAME = "qwen2.5-1.5b-instruct-q4_k_m.gguf"
MAX_PAGE_CHARS = 3500

JUDGE_HELP = (
    "Local PII filter needs Qwen 2.5 1.5B and llama-cpp-python. "
    "From the backend venv run: pip install llama-cpp-python && "
    "python scripts/download_judge_model.py"
)

_JSON_BLOCK = re.compile(r"\{.*\}", re.S)
_YES = re.compile(r"^\s*yes\b", re.I)
_NO = re.compile(r"^\s*no\b", re.I)


def _category_clause(include_money: bool = False, include_dates: bool = False) -> str:
    items = [
        "a person's name",
        "a mailing address",
        "an email",
        "a phone number",
        "a social security number",
    ]
    if include_money:
        items.append("a personal dollar amount")
    if include_dates:
        items.append("a personal date")
    return ", ".join(items[:-1]) + f", or {items[-1]}"


def _system_prompt(include_money: bool = False, include_dates: bool = False) -> str:
    cats = _category_clause(include_money, include_dates)
    return (
        f"Answer yes if the text is any one of: {cats}. "
        "Answer no if it is ordinary words, a title, a label, or not personal. "
        "A full person name such as Jane Q. Public is yes. "
        "Reply with yes or no only."
    )


_SYSTEM = _system_prompt()

_llm = None
_llm_error: str | None = None
_lock = threading.Lock()


class JudgeError(Exception):
    def __init__(self, message: str, code: str = "judge_unavailable"):
        super().__init__(message)
        self.code = code
        self.message = message


def models_dir() -> Path:
    override = os.environ.get("REDACT_JUDGE_MODELS_DIR")
    if override:
        return Path(override)
    return Path(__file__).resolve().parent.parent / "models"


def model_path() -> Path:
    override = os.environ.get("REDACT_JUDGE_MODEL")
    if override:
        return Path(override)
    return models_dir() / DEFAULT_MODEL_NAME


def llama_importable() -> bool:
    try:
        import llama_cpp  # noqa: F401
    except ImportError:
        return False
    return True


def judge_status() -> dict[str, Any]:
    path = model_path()
    llama_ok = llama_importable()
    model_ok = path.is_file()
    if not llama_ok:
        reason = "llama_missing"
    elif not model_ok:
        reason = "model_missing"
    else:
        reason = "ready"
    return {
        "available": llama_ok and model_ok,
        "modelPath": str(path),
        "reason": reason,
        "help": JUDGE_HELP,
    }


def require_judge() -> None:
    status = judge_status()
    if not status["available"]:
        raise JudgeError(status["help"], status["reason"])


def parse_keep_indices(raw: str, count: int) -> set[int] | None:
    """Parse model output into judged-candidate indices to keep."""
    if count <= 0:
        return set()
    text = raw or ""
    match = _JSON_BLOCK.search(text)
    if match:
        try:
            payload = json.loads(match.group(0))
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict):
            parsed = _keep_from_payload(payload, count)
            if parsed is not None:
                return parsed

    stripped = text.strip()
    if count == 1:
        if _YES.match(stripped):
            return {0}
        if _NO.match(stripped):
            return set()
    return None


def _keep_from_payload(payload: dict, count: int) -> set[int] | None:
    for key in ("keep", "yes"):
        if key not in payload:
            continue
        values = payload.get(key)
        if isinstance(values, bool):
            return {0} if values and count >= 1 else set()
        if isinstance(values, str):
            lowered = values.strip().lower()
            if lowered in {"true", "yes"}:
                return {0} if count >= 1 else set()
            if lowered in {"false", "no"}:
                return set()
        if isinstance(values, list):
            return {index for index in _as_indices(values) if 0 <= index < count}

    if "drop" in payload:
        values = payload.get("drop")
        if not isinstance(values, list):
            return None
        dropped = {index for index in _as_indices(values) if 0 <= index < count}
        return set(range(count)) - dropped
    return None


def filter_hits(
    page_text: str,
    hits: Sequence[Any],
    *,
    include_money: bool = False,
    include_dates: bool = False,
) -> list[Any]:
    """Drop hits the local model says are not name/address/email/phone/SSN (plus optional amount/date). Fail open on parse errors."""
    require_judge()
    judged = list(enumerate(hits))
    if not judged:
        return list(hits)

    drop_original: set[int] = set()
    for orig_index, hit in judged:
        entity = hit["entityType"] if isinstance(hit, dict) else getattr(hit, "entity_type", "")
        if entity == "US_SSN":
            continue
        raw = _complete(
            _build_prompt(
                _span_text(page_text, hit),
                include_money=include_money,
                include_dates=include_dates,
            ),
            include_money=include_money,
            include_dates=include_dates,
        )
        keep = parse_keep_indices(raw, 1)
        if keep is None:
            continue
        if 0 not in keep:
            drop_original.add(orig_index)
    return [hit for index, hit in enumerate(hits) if index not in drop_original]


def _as_indices(values: list[Any]) -> list[int]:
    indices: list[int] = []
    for value in values:
        if isinstance(value, bool):
            continue
        if isinstance(value, int):
            indices.append(value)
            continue
        if isinstance(value, str) and value.strip().lstrip("-").isdigit():
            indices.append(int(value.strip()))
    return indices


def _hit_offsets(hit: Any) -> tuple[int, int]:
    start = hit["start"] if isinstance(hit, dict) else getattr(hit, "start", 0)
    end = hit["end"] if isinstance(hit, dict) else getattr(hit, "end", 0)
    return int(start), int(end)


def _window(page_text: str, start: int, end: int, size: int = MAX_PAGE_CHARS) -> str:
    if len(page_text) <= size:
        return page_text
    mid = (int(start) + int(end)) // 2
    lo = max(0, mid - size // 2)
    hi = min(len(page_text), lo + size)
    lo = max(0, hi - size)
    return page_text[lo:hi]


def _cluster_judged(judged: Sequence[tuple[int, Any]]) -> list[list[tuple[int, Any]]]:
    if not judged:
        return []
    ordered = sorted(judged, key=lambda item: _hit_offsets(item[1])[0])
    clusters: list[list[tuple[int, Any]]] = []
    current = [ordered[0]]
    cluster_start, cluster_end = _hit_offsets(ordered[0][1])
    for item in ordered[1:]:
        start, end = _hit_offsets(item[1])
        if max(cluster_end, end) - min(cluster_start, start) <= MAX_PAGE_CHARS:
            current.append(item)
            cluster_start = min(cluster_start, start)
            cluster_end = max(cluster_end, end)
        else:
            clusters.append(current)
            current = [item]
            cluster_start, cluster_end = start, end
    clusters.append(current)
    return clusters


def _span_text(page_text: str, hit: Any) -> str:
    if isinstance(hit, dict) and hit.get("text"):
        return str(hit["text"])
    start, end = _hit_offsets(hit)
    return page_text[start:end]


def _build_prompt(
    phrase: str,
    *,
    include_money: bool = False,
    include_dates: bool = False,
) -> str:
    cats = _category_clause(include_money, include_dates)
    extra = ""
    if include_money:
        extra += "\n$1,234.56 -> yes"
    if include_dates:
        extra += "\n04/18/1987 -> yes"
    return (
        f"Yes if this is any one of: {cats}. No otherwise.\n"
        "Examples:\n"
        "ordinary prose, -> no\n"
        "Jane Q. Public -> yes\n"
        "145 Example Avenue -> yes\n"
        "(212) 555-0100 -> yes\n"
        "000-12-3456 -> yes"
        f"{extra}\n"
        f"Text: {phrase.strip()}\n"
        "Answer:"
    )


def _complete(
    prompt: str, *, include_money: bool = False, include_dates: bool = False
) -> str:
    llm = _get_llm()
    result = llm.create_chat_completion(
        messages=[
            {
                "role": "system",
                "content": _system_prompt(include_money, include_dates),
            },
            {"role": "user", "content": prompt},
        ],
        temperature=0.0,
        max_tokens=16,
    )
    choice = result["choices"][0]
    message = choice.get("message") or {}
    return str(message.get("content") or choice.get("text") or "")


def _get_llm():
    global _llm, _llm_error
    if _llm is not None:
        return _llm
    with _lock:
        if _llm is not None:
            return _llm
        if _llm_error:
            raise JudgeError(_llm_error, "judge_load_failed")
        require_judge()
        try:
            from llama_cpp import Llama
        except ImportError as exc:
            raise JudgeError(JUDGE_HELP, "llama_missing") from exc
        path = model_path()
        try:
            _llm = Llama(
                model_path=str(path),
                n_ctx=4096,
                n_threads=max(2, (os.cpu_count() or 4) // 2),
                verbose=False,
            )
        except Exception as exc:
            _llm_error = f"Could not load local judge model at {path}: {exc}"
            raise JudgeError(_llm_error, "judge_load_failed") from exc
        return _llm
