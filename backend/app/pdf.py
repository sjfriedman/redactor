from __future__ import annotations

import re
from pathlib import Path

import pymupdf as fitz
from PIL import Image

DPI = 200
ZOOM = DPI / 72.0
TEXT_LAYER_MIN_CHARS = 20
_WORD_CHAR = re.compile(r"[A-Za-z0-9]")


def rasterize_pdf(pdf_path: Path, pages_dir: Path) -> list[dict]:
    """Render each PDF page to PNG at 200 DPI. Returns page metadata."""
    pages_dir.mkdir(parents=True, exist_ok=True)
    doc = fitz.open(pdf_path)
    matrix = fitz.Matrix(ZOOM, ZOOM)
    pages: list[dict] = []
    try:
        for index, page in enumerate(doc):
            pix = page.get_pixmap(matrix=matrix, alpha=False)
            out = pages_dir / f"{index}.png"
            pix.save(out.as_posix())
            pages.append(
                {
                    "index": index,
                    "width": pix.width,
                    "height": pix.height,
                }
            )
    finally:
        doc.close()
    return pages


def pdf_text_words(pdf_path: Path, page_index: int, image_width: int, image_height: int) -> list[dict]:
    """Selectable PDF words in the same pixel space as the rasterized page."""
    doc = fitz.open(pdf_path)
    try:
        page = doc[page_index]
        scale_x, scale_y = _page_scales(page, image_width, image_height)
        words: list[dict] = []
        for x0, y0, x1, y1, raw, block_no, line_no, *_rest in page.get_text("words", sort=True):
            text = str(raw).strip()
            if not text:
                continue
            box = _rect_to_box((x0, y0, x1, y1), page, scale_x, scale_y, image_width, image_height)
            if box is None:
                continue
            words.append({**box, "text": text, "block": int(block_no), "line": int(line_no)})
        return words
    finally:
        doc.close()


def text_layer_usable(words: list[dict]) -> bool:
    """True when the page has a real text layer, not a nearly empty scan."""
    chars = 0
    for word in words:
        token = str(word.get("text") or "")
        if _WORD_CHAR.search(token):
            chars += len(token)
            if chars >= TEXT_LAYER_MIN_CHARS:
                return True
    return False


def _page_scales(page, image_width: int, image_height: int) -> tuple[float, float]:
    page_w = float(page.rect.width) or 1.0
    page_h = float(page.rect.height) or 1.0
    return image_width / page_w, image_height / page_h


def _rect_to_box(
    rect, page, scale_x: float, scale_y: float, image_width: int, image_height: int
) -> dict | None:
    box = fitz.Rect(rect)
    if page.rotation:
        box = box * page.rotation_matrix
    x = int(box.x0 * scale_x)
    y = int(box.y0 * scale_y)
    w = max(1, int(box.x1 * scale_x) - x)
    h = max(1, int(box.y1 * scale_y) - y)
    if x + w > image_width:
        w = image_width - x
    if y + h > image_height:
        h = image_height - y
    if w <= 1 or h <= 1:
        return None
    return {"x": max(0, x), "y": max(0, y), "w": w, "h": h}


def _clean_cell(value) -> str:
    return " ".join(str(value or "").split())


def _find_page_tables(page):
    """Line-based tables first; text-aligned grids if there are no ruling lines."""
    try:
        found = page.find_tables(use_layout=False)
        tables = list(found.tables or [])
        if tables:
            return tables
        found = page.find_tables(
            use_layout=False,
            strategy="text",
            horizontal_strategy="text",
            vertical_strategy="text",
        )
        return list(found.tables or [])
    except Exception:
        return []


def pdf_table_cells(
    pdf_path: Path, page_index: int, image_width: int, image_height: int
) -> list[dict]:
    """Header + body cells in raster pixel space. Empty if no table is found."""
    doc = fitz.open(pdf_path)
    try:
        page = doc[page_index]
        scale_x, scale_y = _page_scales(page, image_width, image_height)
        cells: list[dict] = []
        for table in _find_page_tables(page):
            extracted = table.extract()
            names = [_clean_cell(name) for name in (table.header.names or [])]
            start = 0 if table.header.external else 1
            for row_index, row in enumerate(table.rows):
                if row_index < start:
                    continue
                values = extracted[row_index] if row_index < len(extracted) else []
                for col, rect in enumerate(row.cells):
                    if rect is None:
                        continue
                    text = _clean_cell(values[col] if col < len(values) else "")
                    if not text:
                        continue
                    header = names[col] if col < len(names) else ""
                    if header and text.casefold() == header.casefold():
                        continue
                    box = _rect_to_box(rect, page, scale_x, scale_y, image_width, image_height)
                    if box is None:
                        continue
                    cells.append({"header": header, "text": text, **box})
        return cells
    finally:
        doc.close()


def write_pdf_from_images(image_paths: list[Path], output_path: Path) -> None:
    """Build a PDF that contains only raster images (no hidden text layer)."""
    doc = fitz.open()
    try:
        for image_path in image_paths:
            with Image.open(image_path) as im:
                width, height = im.size
            page = doc.new_page(width=width, height=height)
            page.insert_image(page.rect, filename=image_path.as_posix())
        output_path.parent.mkdir(parents=True, exist_ok=True)
        doc.save(output_path.as_posix(), deflate=True)
    finally:
        doc.close()
