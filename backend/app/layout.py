from __future__ import annotations

import re
from typing import Sequence

_HYPHEN_SPACE = re.compile(r"-\s+")
_SPACES = re.compile(r"\s+")


def join_words(
    words: Sequence[dict], *, merge_hyphens: bool = True
) -> tuple[str, list[tuple[int, int]]]:
    """Join words into one string and record each word's [start, end) offsets."""
    pieces: list[str] = []
    spans: list[tuple[int, int]] = []
    pos = 0
    for index, word in enumerate(words):
        token = str(word.get("text") or "")
        if index > 0:
            prev = str(words[index - 1].get("text") or "")
            skip_space = merge_hyphens and prev.endswith("-") and not same_visual_line(
                words[index - 1], word
            )
            if not skip_space:
                pieces.append(" ")
                pos += 1
        start = pos
        pieces.append(token)
        pos += len(token)
        spans.append((start, pos))
    return "".join(pieces), spans


def same_visual_line(left: dict, right: dict, ratio: float = 0.6) -> bool:
    left_h = max(int(left.get("h") or 0), 1)
    right_h = max(int(right.get("h") or 0), 1)
    threshold = max(left_h, right_h) * ratio
    left_cy = int(left.get("y") or 0) + left_h / 2
    right_cy = int(right.get("y") or 0) + right_h / 2
    return abs(left_cy - right_cy) <= threshold


def group_words_into_lines(words: Sequence[dict]) -> list[list[dict]]:
    """Group words into reading lines. Prefer PDF block/line ids when present."""
    usable = [word for word in words if str(word.get("text") or "").strip()]
    if not usable:
        return []
    if all(_has_pdf_line(word) for word in usable):
        buckets: dict[tuple[int, int], list[dict]] = {}
        order: list[tuple[int, int]] = []
        for word in usable:
            key = (int(word["block"]), int(word["line"]))
            if key not in buckets:
                buckets[key] = []
                order.append(key)
            buckets[key].append(word)
        lines = [sorted(buckets[key], key=lambda item: (item["x"], item["y"])) for key in order]
        lines.sort(key=lambda line: (int(line[0]["block"]), line[0]["y"], line[0]["x"]))
        return lines
    return _visual_lines(usable)


def analysis_groups(words: Sequence[dict]) -> list[list[dict]]:
    """Single lines plus consecutive two-line windows in the same block."""
    lines = group_words_into_lines(words)
    groups: list[list[dict]] = []
    for line in lines:
        groups.append(line)
    for index in range(len(lines) - 1):
        if _same_block(lines[index], lines[index + 1]):
            groups.append([*lines[index], *lines[index + 1]])
    return groups


def words_for_span(
    words: Sequence[dict], spans: Sequence[tuple[int, int]], start: int, end: int
) -> list[dict]:
    chosen: list[dict] = []
    for word, (lo, hi) in zip(words, spans, strict=True):
        if max(start, lo) < min(end, hi):
            chosen.append(word)
    return chosen


def normalize_for_match(text: str) -> str:
    collapsed = _SPACES.sub(" ", (text or "").strip())
    collapsed = _HYPHEN_SPACE.sub("-", collapsed)
    return collapsed.casefold()


def span_matches_words(hit_text: str, span_words: Sequence[dict]) -> bool:
    if not span_words:
        return False
    joined = " ".join(str(word.get("text") or "") for word in span_words)
    left = normalize_for_match(joined)
    right = normalize_for_match(hit_text)
    if not left or not right:
        return False
    return left == right or left in right or right in left


def union_box(span_words: Sequence[dict]) -> dict | None:
    if not span_words:
        return None
    x = min(int(word["x"]) for word in span_words)
    y = min(int(word["y"]) for word in span_words)
    right = max(int(word["x"]) + int(word["w"]) for word in span_words)
    bottom = max(int(word["y"]) + int(word["h"]) for word in span_words)
    w = right - x
    h = bottom - y
    if w <= 1 or h <= 1:
        return None
    return {"x": x, "y": y, "w": w, "h": h}


def box_for_hit(span_words: Sequence[dict], hit_text: str) -> dict | None:
    if not span_matches_words(hit_text, span_words):
        return None
    return union_box(span_words)


def _has_pdf_line(word: dict) -> bool:
    return "block" in word and "line" in word


def _same_block(left: Sequence[dict], right: Sequence[dict]) -> bool:
    if left and right and _has_pdf_line(left[0]) and _has_pdf_line(right[0]):
        return int(left[0]["block"]) == int(right[0]["block"])
    return True


def _visual_lines(words: Sequence[dict]) -> list[list[dict]]:
    ordered = sorted(words, key=lambda item: (item["y"], item["x"]))
    lines: list[list[dict]] = []
    for word in ordered:
        match = next((line for line in lines if same_visual_line(line[0], word)), None)
        if match is not None:
            match.append(word)
        else:
            lines.append([word])
    return [sorted(line, key=lambda item: item["x"]) for line in lines]
