from __future__ import annotations

import math
import os
import re
import shutil
from pathlib import Path

os.environ.setdefault("MPLBACKEND", "Agg")

import matplotlib

matplotlib.use("Agg")

from PIL import Image
from presidio_analyzer import AnalyzerEngine, Pattern, PatternRecognizer
from presidio_analyzer.context_aware_enhancers import LemmaContextAwareEnhancer
from presidio_image_redactor import ImageAnalyzerEngine

from app.layout import analysis_groups, box_for_hit, join_words, words_for_span
from app.pdf import pdf_table_cells, pdf_text_words, text_layer_usable

DEFAULT_ENTITIES = [
    "EMAIL_ADDRESS",
    "PHONE_NUMBER",
    "PERSON",
    "LOCATION",
    "US_SSN",
]

MONEY_ENTITY = "MONEY"
DATE_ENTITY = "DATE_TIME"
SCORE_THRESHOLD = 0.5
OCR_CONFIG = "--psm 6 --oem 3"
OCR_MIN_CONF = 45
OCR_MAX_SKEW = 15.0

TESSERACT_HELP = (
    "Tesseract OCR is not installed or not on PATH. "
    "macOS: brew install tesseract. "
    "Windows: winget install UB-Mannheim.TesseractOCR"
)

SPACY_HELP = (
    "spaCy model en_core_web_lg is missing. From the backend venv run: "
    "python -m spacy download en_core_web_lg"
)

_GREEDY_RECOGNIZERS = (
    "UsBankRecognizer",
    "UsSsnRecognizer",
    "UsItinRecognizer",
    "CreditCardRecognizer",
    "PhoneRecognizer",
    "EmailRecognizer",
)

_MONTH = (
    r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?"
)
_STREET_SUFFIX = (
    r"Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Lane|Ln|"
    r"Drive|Dr|Court|Ct|Place|Pl|Way|Circle|Cir|Highway|Hwy|"
    r"Parkway|Pkwy|Terrace|Ter|Trail|Trl|Square|Sq|Loop|Pike|"
    r"Alley|Aly"
)
_STREET = (
    rf"\d{{1,6}}[A-Za-z]?"
    rf"(?:\s+(?:[NS][EW]?|[EW])\.?)?"
    rf"(?:\s+[A-Za-z0-9.'-]+){{1,6}}"
    rf"\s+(?:{_STREET_SUFFIX})\.?"
)
_UNIT = r"(?:Apt|Apartment|Ste|Suite|Unit|Fl|Floor|#)\.?\s*[A-Za-z0-9-]+"
_CITY_ST_ZIP = r"[A-Za-z][A-Za-z.' -]{1,40},\s*[A-Za-z]{2}\s+\d{5}(?:-\d{4})?"
_PO_BOX = r"P\.?\s*O\.?\s*Box\s+\d+"
_US_STATE_NAMES = (
    "Alabama",
    "Alaska",
    "Arizona",
    "Arkansas",
    "California",
    "Colorado",
    "Connecticut",
    "Delaware",
    "Florida",
    "Georgia",
    "Hawaii",
    "Idaho",
    "Illinois",
    "Indiana",
    "Iowa",
    "Kansas",
    "Kentucky",
    "Louisiana",
    "Maine",
    "Maryland",
    "Massachusetts",
    "Michigan",
    "Minnesota",
    "Mississippi",
    "Missouri",
    "Montana",
    "Nebraska",
    "Nevada",
    "New Hampshire",
    "New Jersey",
    "New Mexico",
    "New York",
    "North Carolina",
    "North Dakota",
    "Ohio",
    "Oklahoma",
    "Oregon",
    "Pennsylvania",
    "Rhode Island",
    "South Carolina",
    "South Dakota",
    "Tennessee",
    "Texas",
    "Utah",
    "Vermont",
    "Virginia",
    "Washington",
    "West Virginia",
    "Wisconsin",
    "Wyoming",
)
_US_STATE_ABBRS = (
    "AL",
    "AK",
    "AZ",
    "AR",
    "CA",
    "CO",
    "CT",
    "DE",
    "FL",
    "GA",
    "HI",
    "ID",
    "IL",
    "IN",
    "IA",
    "KS",
    "KY",
    "LA",
    "ME",
    "MD",
    "MA",
    "MI",
    "MN",
    "MS",
    "MO",
    "MT",
    "NE",
    "NV",
    "NH",
    "NJ",
    "NM",
    "NY",
    "NC",
    "ND",
    "OH",
    "OK",
    "OR",
    "PA",
    "RI",
    "SC",
    "SD",
    "TN",
    "TX",
    "UT",
    "VT",
    "VA",
    "WA",
    "WV",
    "WI",
    "WY",
    "DC",
)
_STATE_NAME_ALT = "|".join(
    re.escape(name) for name in sorted(_US_STATE_NAMES, key=len, reverse=True)
)
_STATE_ABBR_ALT = "|".join(_US_STATE_ABBRS)
_NEAR_PUNCT = r"[\s,.;:!?()\[\]{}\"'`/\\-]*"
_ZIP5 = r"\d{5}(?:-\d{4})?"
_STATE_ZIP = (
    rf"(?i)(?:(?<!\d){_ZIP5}(?!\d){_NEAR_PUNCT})?"
    rf"\b(?:{_STATE_NAME_ALT})\b"
    rf"(?:{_NEAR_PUNCT}(?<!\d){_ZIP5}(?!\d))?"
)
_ABBR_ZIP = (
    rf"(?-i:\b(?:{_STATE_ABBR_ALT})\b)(?:[^\w\s]*)\s+(?:[^\w\s]*)(?<!\d){_ZIP5}(?!\d)"
)
_STATE_ABBR_SET = frozenset(_US_STATE_ABBRS)
_ZIP_CORE = re.compile(rf"^{_ZIP5}$")
_EDGE_PUNCT = re.compile(r"^[^\w]+|[^\w]+$", re.U)
_STATE_PARTS = tuple(
    sorted(
        ((tuple(name.casefold().split()), name) for name in _US_STATE_NAMES),
        key=lambda item: len(item[0]),
        reverse=True,
    )
)
_YEAR_ONLY = re.compile(r"^(?:19|20)\d{2}$")
_MONEY_LIKE = re.compile(
    r"""^\$\s*\d{1,3}(?:,\d{3})*(?:\.\d{2})?$"""
    r"""|^\d{1,3}(?:,\d{3})+\.\d{2}$"""
    r"""|^\d+\.\d{2}$"""
)
_QUANTITY_LIKE = re.compile(r"^[-+±]?\d+\.\d+%?$|^[-+±]\d+%?$|^\d+%$")
_EMAIL_SHAPE = re.compile(
    r"[A-Za-z0-9._%+\-]+\s*@\s*[A-Za-z0-9.\-]+\s*\.\s*[A-Za-z]{2,}",
    re.I,
)
_PHONE_TOKEN = re.compile(r"^[\d()+.\-–—]+$")
_DOTTED_US_PHONE = re.compile(
    r"^(?:\+?1[\s.\-–—]*)?(?:\(?\d{3}\)?[\s.\-–—]*)?\d{3}[\s.\-–—]*\d{4}$"
)
_AT_TOKENS = frozenset({"@", "(at)", "[at]"})
_EMAIL_LABELS = frozenset({"email", "e-mail", "e-mail:", "mail", "contact"})
_EMAIL_PATTERN = r"\b[A-Za-z0-9._%+\-]+\s*@\s*[A-Za-z0-9.\-]+\s*\.\s*[A-Za-z]{2,}\b"
_PHONE_PATTERN = (
    r"(?<!\d)(?:\+?1[\s.\-–—]*)?\(?\s*\d{3}\s*\)?[\s.\-–—]*\d{3}[\s.\-–—]*\d{4}(?!\d)"
)
_SSN_PATTERN = r"(?<!\d)\d{3}[-.\s–—]+\d{2}[-.\s–—]+\d{4}(?!\d)"
_SSN_SHAPE = re.compile(r"^\d{3}[-.\s–—]+\d{2}[-.\s–—]+\d{4}$")
_MDY_DATE = re.compile(r"(?<!\d)(\d{1,2})([./-])(\d{1,2})\2(\d{2}|\d{4})(?!\d)")
_ISO_DATE = re.compile(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)")
_MONTH_DATE = re.compile(
    rf"(?:{_MONTH})\s+\d{{1,2}}(?:st|nd|rd|th)?(?:\s*,\s*\d{{2,4}})?"
    rf"|\d{{1,2}}(?:st|nd|rd|th)?\s+(?:{_MONTH})"
    rf"|(?:{_MONTH})\s+(?:19|20)\d{{2}}",
    re.I,
)

_analyzer: AnalyzerEngine | None = None
_engine: ImageAnalyzerEngine | None = None


class EngineError(Exception):
    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.code = code
        self.message = message


def tesseract_available() -> bool:
    return shutil.which("tesseract") is not None


class _PhoneRecognizer(PatternRecognizer):
    def __init__(self) -> None:
        super().__init__(
            supported_entity="PHONE_NUMBER",
            name="StrictUsPhoneRecognizer",
            patterns=[
                Pattern("us_phone", _PHONE_PATTERN, 0.8),
            ],
            context=["phone", "telephone", "cell", "mobile", "fax", "call"],
        )


class _SsnRecognizer(PatternRecognizer):
    def __init__(self) -> None:
        super().__init__(
            supported_entity="US_SSN",
            name="StrictUsSsnRecognizer",
            patterns=[
                Pattern("us_ssn", _SSN_PATTERN, 0.85),
            ],
            context=["ssn", "social", "security"],
        )


class _EmailRecognizer(PatternRecognizer):
    def __init__(self) -> None:
        super().__init__(
            supported_entity="EMAIL_ADDRESS",
            name="OcrEmailRecognizer",
            patterns=[
                Pattern("ocr_email", _EMAIL_PATTERN, 0.85),
            ],
            context=["email", "e-mail", "mail"],
        )


def _money_recognizer() -> PatternRecognizer:
    pattern = Pattern(
        name="usd_amount",
        regex=r"\$\s?\d{1,3}(?:,\d{3})*(?:\.\d{2})?|\b\d{1,3}(?:,\d{3})+\.\d{2}\b",
        score=0.6,
    )
    return PatternRecognizer(
        supported_entity="MONEY",
        patterns=[pattern],
        name="UsdMoneyRecognizer",
        context=["amount", "total", "wages", "tax", "payment", "compensation"],
    )


def _address_recognizer() -> PatternRecognizer:
    """Catch US street lines that spaCy LOCATION often misses."""
    patterns = [
        Pattern(
            name="us_street_address",
            regex=rf"(?i)\b{_STREET}(?:,?\s+{_UNIT})?(?:,?\s+{_CITY_ST_ZIP})?\b",
            score=0.85,
        ),
        Pattern(
            name="us_po_box",
            regex=rf"(?i)\b{_PO_BOX}(?:,?\s+{_CITY_ST_ZIP})?\b",
            score=0.8,
        ),
        Pattern(
            name="us_city_state_zip",
            regex=rf"\b{_CITY_ST_ZIP}\b",
            score=0.8,
        ),
        Pattern(
            name="us_state_name_zip",
            regex=_STATE_ZIP,
            score=0.8,
        ),
        Pattern(
            name="us_state_abbr_zip",
            regex=_ABBR_ZIP,
            score=0.8,
        ),
    ]
    return PatternRecognizer(
        supported_entity="LOCATION",
        patterns=patterns,
        name="UsAddressRecognizer",
        context=["address", "street", "avenue", "zip", "mailing", "city", "state"],
    )


def _configure_analyzer(analyzer: AnalyzerEngine) -> AnalyzerEngine:
    for name in _GREEDY_RECOGNIZERS:
        analyzer.registry.remove_recognizer(name)
    analyzer.registry.add_recognizer(_PhoneRecognizer())
    analyzer.registry.add_recognizer(_EmailRecognizer())
    analyzer.registry.add_recognizer(_SsnRecognizer())
    analyzer.registry.add_recognizer(_money_recognizer())
    analyzer.registry.add_recognizer(_address_recognizer())
    return analyzer


def keep_span(span: str, entity_type: str) -> bool:
    """Drop numeric false positives that Presidio still labels as PII."""
    text = span.strip()
    if not text:
        return False

    if entity_type == DATE_ENTITY:
        return _looks_like_full_date(text)

    if _YEAR_ONLY.fullmatch(text):
        return False

    if entity_type != MONEY_ENTITY and _MONEY_LIKE.fullmatch(text):
        return False

    if _QUANTITY_LIKE.fullmatch(text):
        return False

    digits = re.sub(r"\D", "", text)
    if entity_type == "EMAIL_ADDRESS":
        return bool(_EMAIL_SHAPE.search(text))
    if entity_type == "PHONE_NUMBER":
        return _looks_like_phone(text)
    if entity_type == "US_SSN":
        return _looks_like_ssn(text)
    if len(digits) <= 3 and not re.search(r"[A-Za-z]", text):
        return False
    return True


def _looks_like_ssn(text: str) -> bool:
    stripped = re.sub(r"\s+", " ", text.strip())
    if not _SSN_SHAPE.fullmatch(stripped):
        return False
    return len(re.sub(r"\D", "", stripped)) == 9


def _looks_like_phone(text: str) -> bool:
    stripped = text.strip()
    if not stripped or "," in stripped or "$" in stripped:
        return False
    if _QUANTITY_LIKE.fullmatch(stripped):
        return False
    tokens = stripped.split()
    if len(tokens) >= 2 and all(_QUANTITY_LIKE.fullmatch(token) for token in tokens):
        return False
    compact = re.sub(r"\s+", "", stripped)
    if compact.count(".") >= 2 and not _DOTTED_US_PHONE.fullmatch(compact):
        return False
    digits = re.sub(r"\D", "", stripped)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return len(digits) == 10


def _valid_month_day(left: int, right: int) -> bool:
    return (1 <= left <= 12 and 1 <= right <= 31) or (1 <= right <= 12 and 1 <= left <= 31)


def _looks_like_full_date(text: str) -> bool:
    stripped = text.strip()
    if _YEAR_ONLY.fullmatch(stripped):
        return False
    if re.fullmatch(_MONTH, stripped, re.I):
        return False
    for match in _MDY_DATE.finditer(stripped):
        month_or_day, sep, day_or_month, year = match.groups()
        if sep == "." and len(year) != 4:
            continue
        if _valid_month_day(int(month_or_day), int(day_or_month)):
            return True
    for match in _ISO_DATE.finditer(stripped):
        _year, month, day = match.groups()
        if 1 <= int(month) <= 12 and 1 <= int(day) <= 31:
            return True
    return bool(_MONTH_DATE.search(stripped))


def get_analyzer() -> AnalyzerEngine:
    global _analyzer
    if _analyzer is not None:
        return _analyzer
    try:
        _analyzer = _configure_analyzer(
            AnalyzerEngine(
                default_score_threshold=SCORE_THRESHOLD,
                context_aware_enhancer=LemmaContextAwareEnhancer(
                    context_similarity_factor=0.35,
                    min_score_with_context_similarity=0.6,
                    context_prefix_count=5,
                    context_suffix_count=1,
                    context_matching_mode="whole_word",
                ),
            )
        )
    except OSError as exc:
        raise EngineError(f"{SPACY_HELP} ({exc})", "spacy_missing") from exc
    except Exception as exc:
        message = str(exc).lower()
        if "en_core_web" in message or "can't find model" in message:
            raise EngineError(SPACY_HELP, "spacy_missing") from exc
        raise
    return _analyzer


def get_engine() -> ImageAnalyzerEngine:
    global _engine
    if _engine is not None:
        return _engine
    if not tesseract_available():
        raise EngineError(TESSERACT_HELP, "tesseract_missing")
    _engine = ImageAnalyzerEngine(analyzer_engine=get_analyzer())
    return _engine


def _maybe_judge(
    text: str,
    hits: list,
    use_judge: bool,
    include_money: bool = False,
    include_dates: bool = False,
) -> list:
    if not use_judge:
        return hits
    from app.judge import JudgeError, filter_hits

    try:
        return filter_hits(
            text, hits, include_money=include_money, include_dates=include_dates
        )
    except JudgeError as exc:
        raise EngineError(exc.message, exc.code) from exc


def analyze_text(
    text: str,
    include_money: bool = False,
    include_dates: bool = False,
    score_threshold: float = SCORE_THRESHOLD,
    use_judge: bool = False,
) -> list[dict]:
    analyzer = get_analyzer()
    entities = list(DEFAULT_ENTITIES)
    if include_money:
        entities.append(MONEY_ENTITY)
    if include_dates:
        entities.append(DATE_ENTITY)
    hits = analyzer.analyze(
        text=text,
        language="en",
        entities=entities,
        score_threshold=score_threshold,
    )
    detections: list[dict] = []
    for hit in hits:
        span = text[hit.start : hit.end]
        if not keep_span(span, hit.entity_type):
            continue
        detections.append(
            {
                "entityType": hit.entity_type,
                "score": float(hit.score),
                "start": hit.start,
                "end": hit.end,
                "text": span,
            }
        )
    return _maybe_judge(
        text,
        detections,
        use_judge,
        include_money=include_money,
        include_dates=include_dates,
    )


def table_hits_from_pdf(
    pdf_path: Path,
    page_index: int,
    image_width: int,
    image_height: int,
    include_money: bool = False,
    include_dates: bool = False,
    score_threshold: float = SCORE_THRESHOLD,
    use_judge: bool = False,
) -> list[dict]:
    """Presidio hits for table cells, using the column header as context."""
    hits: list[dict] = []
    for cell in pdf_table_cells(pdf_path, page_index, image_width, image_height):
        header = str(cell.get("header") or "").strip()
        value = str(cell.get("text") or "").strip()
        if not value:
            continue
        snippet = f"{header} {value}".strip() if header else value
        prefix_end = len(header) + 1 if header else 0
        for hit in analyze_text(
            snippet,
            include_money=include_money,
            include_dates=include_dates,
            score_threshold=score_threshold,
            use_judge=use_judge,
        ):
            if int(hit.get("end") or 0) <= prefix_end:
                continue
            hits.append(
                {
                    "entityType": hit["entityType"],
                    "score": float(hit["score"]),
                    "text": value,
                    "x": int(cell["x"]),
                    "y": int(cell["y"]),
                    "w": int(cell["w"]),
                    "h": int(cell["h"]),
                }
            )
    return hits


def words_from_ocr(
    ocr_result: dict, width: int, height: int, padding: int = 1, min_conf: float = OCR_MIN_CONF
) -> list[dict]:
    texts = ocr_result.get("text") or []
    confs = ocr_result.get("conf") or []
    words: list[dict] = []
    for index, raw in enumerate(texts):
        text = str(raw).strip()
        if not text:
            continue
        if index < len(confs):
            try:
                confidence = float(confs[index])
            except (TypeError, ValueError):
                confidence = 100.0
            if 0 <= confidence < min_conf:
                continue
        x = max(0, int(ocr_result["left"][index]) - padding)
        y = max(0, int(ocr_result["top"][index]) - padding)
        w = int(ocr_result["width"][index]) + padding * 2
        h = int(ocr_result["height"][index]) + padding * 2
        if x + w > width:
            w = width - x
        if y + h > height:
            h = height - y
        if w <= 1 or h <= 1:
            continue
        words.append({"x": x, "y": y, "w": w, "h": h, "text": text})
    return words


def _union_word_box(span_words: list[dict]) -> dict:
    x = min(word["x"] for word in span_words)
    y = min(word["y"] for word in span_words)
    right = max(word["x"] + word["w"] for word in span_words)
    bottom = max(word["y"] + word["h"] for word in span_words)
    return {"x": x, "y": y, "w": right - x, "h": bottom - y}


def _is_at_token(text: str) -> bool:
    return text.strip().lower() in _AT_TOKENS


def _looks_local_part(text: str) -> bool:
    stripped = text.strip().rstrip("@")
    return bool(re.fullmatch(r"[A-Za-z0-9._%+\-]+", stripped, re.I))


def _looks_domain_piece(text: str) -> bool:
    stripped = text.strip().lstrip("@")
    if stripped in {".", "-"}:
        return True
    return bool(re.fullmatch(r"[A-Za-z0-9.\-]+", stripped, re.I))


def _same_line_words(left: dict, right: dict) -> bool:
    left_cy = int(left["y"]) + int(left["h"]) / 2
    right_cy = int(right["y"]) + int(right["h"]) / 2
    threshold = max(int(left["h"]), int(right["h"]), 8) * 0.8
    return abs(left_cy - right_cy) <= threshold


def _normalized_email_span(words: list[dict], start: int, end: int) -> str:
    parts = []
    for word in words[start:end]:
        token = word["text"].strip()
        parts.append("@" if _is_at_token(token) else token)
    return " ".join(parts)


def _is_email_label(text: str) -> bool:
    return text.strip().rstrip(":").lower() in _EMAIL_LABELS


def _email_window(words: list[dict], at_index: int) -> tuple[int, int] | None:
    start = at_index
    end = at_index + 1
    if not keep_span(_normalized_email_span(words, start, end), "EMAIL_ADDRESS"):
        index = at_index - 1
        while index >= 0 and at_index - index <= 4:
            if not _same_line_words(words[index], words[at_index]):
                break
            piece = words[index]["text"]
            if _is_email_label(piece) or not _looks_local_part(piece):
                break
            start = index
            index -= 1
    if not keep_span(_normalized_email_span(words, start, end), "EMAIL_ADDRESS"):
        index = at_index + 1
        while index < len(words) and index - at_index <= 5:
            if not _same_line_words(words[at_index], words[index]):
                break
            if not _looks_domain_piece(words[index]["text"]):
                break
            end = index + 1
            index += 1
            if keep_span(_normalized_email_span(words, start, end), "EMAIL_ADDRESS"):
                break
    if not keep_span(_normalized_email_span(words, start, end), "EMAIL_ADDRESS"):
        return None
    while start < at_index and _is_email_label(words[start]["text"]):
        if not keep_span(_normalized_email_span(words, start + 1, end), "EMAIL_ADDRESS"):
            break
        start += 1
    return start, end


def _token_core(text: str) -> str:
    return _EDGE_PUNCT.sub("", (text or "").strip())


def _is_punct_token(text: str) -> bool:
    return not _token_core(text)


def _is_zip_token(text: str) -> bool:
    return bool(_ZIP_CORE.fullmatch(_token_core(text)))


def _is_state_abbr_token(text: str) -> bool:
    core = _token_core(text)
    return len(core) == 2 and core.isalpha() and core.isupper() and core in _STATE_ABBR_SET


def _following_zip_end(words: list[dict], start: int, used: set[int]) -> int | None:
    after = start
    while after < len(words) and after not in used and _is_punct_token(words[after]["text"]):
        after += 1
    if after < len(words) and after not in used and _is_zip_token(words[after]["text"]):
        return after + 1
    return None


def _state_end_for_parts(words: list[dict], start: int, parts: tuple[str, ...]) -> int | None:
    last = start + len(parts) - 1
    if last >= len(words):
        return None
    for offset, part in enumerate(parts):
        core = _token_core(words[start + offset]["text"]).casefold()
        if offset < len(parts) - 1:
            if core != part:
                return None
            continue
        if core == part:
            return last + 1
        glued = re.fullmatch(re.escape(part) + rf"[\W_]*{_ZIP5}", core)
        if glued:
            return last + 1
        return None
    return last + 1


def _adjacent_zip_span(
    words: list[dict], start: int, end: int, used: set[int]
) -> tuple[int, int]:
    lo, hi = start, end
    before = start - 1
    while before >= 0 and before not in used and _is_punct_token(words[before]["text"]):
        before -= 1
    if before >= 0 and before not in used and _is_zip_token(words[before]["text"]):
        lo = before
    after = end
    while after < len(words) and after not in used and _is_punct_token(words[after]["text"]):
        after += 1
    if after < len(words) and after not in used and _is_zip_token(words[after]["text"]):
        hi = after + 1
    return lo, hi


def _state_hits_from_words(
    words: list[dict], used: set[int], score: float
) -> list[dict]:
    hits: list[dict] = []
    index = 0
    while index < len(words):
        if index in used:
            index += 1
            continue
        matched = None
        for parts, _name in _STATE_PARTS:
            end = _state_end_for_parts(words, index, parts)
            if end is None:
                continue
            if any(pos in used for pos in range(index, end)):
                continue
            matched = (index, end)
            break
        if matched is None:
            if _is_state_abbr_token(words[index]["text"]):
                zip_end = _following_zip_end(words, index + 1, used)
                if zip_end is not None:
                    span_words = words[index:zip_end]
                    box = _union_word_box(span_words)
                    hits.append(
                        {
                            "entityType": "LOCATION",
                            "score": score,
                            "text": " ".join(item["text"] for item in span_words),
                            **box,
                        }
                    )
                    used.update(range(index, zip_end))
                    index = zip_end
                    continue
            index += 1
            continue
        start, end = matched
        lo, hi = _adjacent_zip_span(words, start, end, used)
        span_words = words[lo:hi]
        box = _union_word_box(span_words)
        hits.append(
            {
                "entityType": "LOCATION",
                "score": score,
                "text": " ".join(item["text"] for item in span_words),
                **box,
            }
        )
        used.update(range(lo, hi))
        index = hi
    return hits


def contact_hits_from_words(words: list[dict], score: float = 0.8) -> list[dict]:
    """Email/phone/state boxes from neighboring OCR tokens. Used when regex mapping misses."""
    hits: list[dict] = []
    used: set[int] = set()

    for index, word in enumerate(words):
        if index in used:
            continue
        token = word["text"].strip()
        if not (_is_at_token(token) or "@" in token):
            continue
        window = _email_window(words, index)
        if window is None:
            continue
        start, end = window
        span_words = words[start:end]
        box = _union_word_box(span_words)
        hits.append(
            {
                "entityType": "EMAIL_ADDRESS",
                "score": score,
                "text": " ".join(item["text"] for item in span_words),
                **box,
            }
        )
        used.update(range(start, end))

    index = 0
    while index < len(words):
        if index in used or not _PHONE_TOKEN.fullmatch(words[index]["text"].strip()):
            index += 1
            continue
        found = False
        end = index + 1
        while end <= len(words) and end - index <= 6:
            if any(pos in used for pos in range(index, end)):
                break
            if not _PHONE_TOKEN.fullmatch(words[end - 1]["text"].strip()):
                break
            if end - 1 > index and not _same_line_words(words[index], words[end - 1]):
                break
            span_words = words[index:end]
            span = " ".join(item["text"] for item in span_words)
            if keep_span(span, "PHONE_NUMBER"):
                box = _union_word_box(span_words)
                hits.append(
                    {
                        "entityType": "PHONE_NUMBER",
                        "score": score,
                        "text": span,
                        **box,
                    }
                )
                used.update(range(index, end))
                index = end
                found = True
                break
            end += 1
        if not found:
            index += 1
    hits.extend(_state_hits_from_words(words, used, score))
    return hits


def _boxes_heavily_overlap(left: dict, right: dict) -> bool:
    ix = max(0, min(left["x"] + left["w"], right["x"] + right["w"]) - max(left["x"], right["x"]))
    iy = max(0, min(left["y"] + left["h"], right["y"] + right["h"]) - max(left["y"], right["y"]))
    inter = ix * iy
    if inter <= 0:
        return False
    smaller = min(left["w"] * left["h"], right["w"] * right["h"])
    return smaller > 0 and inter / smaller >= 0.5


def _clip_padded_box(
    x: float, y: float, w: float, h: float, width: int, height: int, padding: int
) -> dict | None:
    x = max(0, int(x) - padding)
    y = max(0, int(y) - padding)
    w = int(w) + padding * 2
    h = int(h) + padding * 2
    if x + w > width:
        w = width - x
    if y + h > height:
        h = height - y
    if w <= 1 or h <= 1:
        return None
    return {"x": x, "y": y, "w": w, "h": h}


def _estimate_skew_angle(image: Image.Image) -> float:
    """Small deskew angle in degrees (PIL CCW). 0 if the page looks upright."""
    try:
        import cv2
        import numpy as np
    except ImportError:
        return 0.0
    pixels = np.asarray(image.convert("L"))
    if pixels.size < 400:
        return 0.0
    _ok, binary = cv2.threshold(pixels, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    coords = np.column_stack(np.where(binary > 0))
    if len(coords) < 80:
        return 0.0
    _center, _size, raw = cv2.minAreaRect(coords)
    angle = raw
    if angle < -45:
        angle = -(90 + angle)
    else:
        angle = -angle
    if abs(angle) < 0.4 or abs(angle) > OCR_MAX_SKEW:
        return 0.0
    return float(angle)


def _rotate_point(x: float, y: float, angle_deg: float, cx: float, cy: float) -> tuple[float, float]:
    rad = math.radians(angle_deg)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    dx = x - cx
    dy = y - cy
    return cx + dx * cos_a - dy * sin_a, cy + dx * sin_a + dy * cos_a


def _unrotate_ocr_boxes(ocr_result: dict, angle: float, width: int, height: int) -> dict:
    """Map boxes from a same-size deskewed image back onto the original page."""
    if not angle:
        return ocr_result
    cx = width / 2
    cy = height / 2
    lefts: list[int] = []
    tops: list[int] = []
    widths: list[int] = []
    heights: list[int] = []
    for x, y, w, h in zip(
        ocr_result["left"], ocr_result["top"], ocr_result["width"], ocr_result["height"], strict=False
    ):
        x0, y0 = float(x), float(y)
        x1, y1 = x0 + float(w), y0 + float(h)
        corners = [
            _rotate_point(x0, y0, -angle, cx, cy),
            _rotate_point(x1, y0, -angle, cx, cy),
            _rotate_point(x0, y1, -angle, cx, cy),
            _rotate_point(x1, y1, -angle, cx, cy),
        ]
        xs = [point[0] for point in corners]
        ys = [point[1] for point in corners]
        rx0 = max(0, int(min(xs)))
        ry0 = max(0, int(min(ys)))
        rx1 = min(width, int(max(xs)))
        ry1 = min(height, int(max(ys)))
        lefts.append(rx0)
        tops.append(ry0)
        widths.append(max(1, rx1 - rx0))
        heights.append(max(1, ry1 - ry0))
    mapped = dict(ocr_result)
    mapped["left"] = lefts
    mapped["top"] = tops
    mapped["width"] = widths
    mapped["height"] = heights
    return mapped


def _ocr_from_image(image) -> list[dict]:
    engine = get_engine()
    width, height = image.size
    processed, metadata = engine.image_preprocessor.preprocess_image(image)
    angle = _estimate_skew_angle(processed)
    ocr_source = processed
    if angle:
        fill = 255 if ocr_source.mode in {"L", "1"} else (255, 255, 255)
        ocr_source = ocr_source.rotate(angle, resample=Image.Resampling.BICUBIC, fillcolor=fill)
    ocr_result = engine.ocr.perform_ocr(ocr_source, config=OCR_CONFIG)
    ocr_result = ImageAnalyzerEngine.remove_space_boxes(ocr_result)
    ocr_result = ImageAnalyzerEngine.threshold_ocr_result(ocr_result, OCR_MIN_CONF)
    if metadata and "scale_factor" in metadata:
        ocr_result = ImageAnalyzerEngine._scale_bbox_results(
            ocr_result, metadata["scale_factor"]
        )
    if angle:
        ocr_result = _unrotate_ocr_boxes(ocr_result, angle, width, height)
    return words_from_ocr(ocr_result, width, height)


def _tokens_from_page(
    image: Image.Image, pdf_path: Path | None, page_index: int
) -> list[dict]:
    width, height = image.size
    if pdf_path is not None:
        layer_words = pdf_text_words(pdf_path, page_index, width, height)
        if text_layer_usable(layer_words):
            return layer_words
    return _ocr_from_image(image)


def ocr_page_words(
    image_path: Path, pdf_path: Path | None = None, page_index: int = 0
) -> list[dict]:
    """Word boxes from the PDF text layer, or Tesseract on scans."""
    try:
        with Image.open(image_path) as im:
            image = im.convert("RGB")
            return _tokens_from_page(image, pdf_path, page_index)
    except EngineError:
        raise
    except Exception as exc:
        message = str(exc).lower()
        if "tesseract" in message:
            raise EngineError(TESSERACT_HELP, "tesseract_missing") from exc
        raise


def detections_from_words(
    words: list[dict],
    width: int,
    height: int,
    include_money: bool = False,
    include_dates: bool = False,
    score_threshold: float = SCORE_THRESHOLD,
    padding: int = 3,
    use_judge: bool = False,
) -> list[dict]:
    """Presidio hits mapped to word boxes via recorded offsets, not a global cursor."""
    detections: list[dict] = []
    for group in analysis_groups(words):
        text, spans = join_words(group)
        if not text.strip():
            continue
        for hit in analyze_text(
            text,
            include_money=include_money,
            include_dates=include_dates,
            score_threshold=score_threshold,
            use_judge=use_judge,
        ):
            span_words = words_for_span(group, spans, int(hit["start"]), int(hit["end"]))
            raw_box = box_for_hit(span_words, str(hit.get("text") or ""))
            if raw_box is None:
                continue
            box = _clip_padded_box(
                raw_box["x"], raw_box["y"], raw_box["w"], raw_box["h"], width, height, padding
            )
            if box is None:
                continue
            candidate = {
                "entityType": hit["entityType"],
                "score": float(hit["score"]),
                **box,
            }
            if any(
                existing["entityType"] == candidate["entityType"]
                and _boxes_heavily_overlap(existing, candidate)
                for existing in detections
            ):
                continue
            detections.append(candidate)
    return detections


def analyze_page(
    image_path: Path,
    include_money: bool = False,
    include_dates: bool = False,
    score_threshold: float = SCORE_THRESHOLD,
    padding: int = 3,
    use_judge: bool = False,
    pdf_path: Path | None = None,
    page_index: int = 0,
) -> tuple[list[dict], list[dict]]:
    words: list[dict] = []
    with Image.open(image_path) as im:
        image = im.convert("RGB")
        width, height = image.size
        try:
            words = _tokens_from_page(image, pdf_path, page_index)
        except EngineError:
            raise
        except Exception as exc:
            message = str(exc).lower()
            if "tesseract" in message:
                raise EngineError(TESSERACT_HELP, "tesseract_missing") from exc
            raise

    detections = detections_from_words(
        words,
        width,
        height,
        include_money=include_money,
        include_dates=include_dates,
        score_threshold=score_threshold,
        padding=padding,
        use_judge=use_judge,
    )
    for hit in contact_hits_from_words(words):
        box = _clip_padded_box(hit["x"], hit["y"], hit["w"], hit["h"], width, height, padding)
        if box is None:
            continue
        candidate = {
            "entityType": hit["entityType"],
            "score": float(hit["score"]),
            **box,
        }
        if any(
            existing["entityType"] == candidate["entityType"]
            and _boxes_heavily_overlap(existing, candidate)
            for existing in detections
        ):
            continue
        detections.append(candidate)
    if pdf_path is not None:
        for hit in table_hits_from_pdf(
            pdf_path,
            page_index,
            width,
            height,
            include_money=include_money,
            include_dates=include_dates,
            score_threshold=score_threshold,
            use_judge=use_judge,
        ):
            box = _clip_padded_box(hit["x"], hit["y"], hit["w"], hit["h"], width, height, padding)
            if box is None:
                continue
            candidate = {
                "entityType": hit["entityType"],
                "score": float(hit["score"]),
                **box,
            }
            if any(
                existing["entityType"] == candidate["entityType"]
                and _boxes_heavily_overlap(existing, candidate)
                for existing in detections
            ):
                continue
            detections.append(candidate)
    return detections, words
