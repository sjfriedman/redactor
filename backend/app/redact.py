from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw


def apply_boxes(
    source: Path,
    dest: Path,
    boxes: list[dict],
    padding: int = 2,
) -> None:
    """Paint filled black rectangles onto a page image and save a copy."""
    with Image.open(source) as im:
        rgb = im.convert("RGB")
        draw = ImageDraw.Draw(rgb)
        width, height = rgb.size
        for box in boxes:
            x = int(box["x"])
            y = int(box["y"])
            w = int(box["w"])
            h = int(box["h"])
            x0 = max(0, x - padding)
            y0 = max(0, y - padding)
            x1 = min(width, x + w + padding)
            y1 = min(height, y + h + padding)
            if x1 > x0 and y1 > y0:
                draw.rectangle([x0, y0, x1, y1], fill=(0, 0, 0))
        dest.parent.mkdir(parents=True, exist_ok=True)
        rgb.save(dest, format="PNG")
