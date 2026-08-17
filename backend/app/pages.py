from __future__ import annotations

import re

TOKEN = re.compile(r"^(?P<start>\d+)(?:\s*[-–—]\s*(?P<end>\d+))?$")


class PageSpecError(ValueError):
    pass


def parse_page_spec(spec: str | None, page_count: int) -> list[int]:
    """Parse a 1-based spec like '10-20, 2, 23, 40' into sorted 0-based indexes.

    Blank or whitespace-only input means every page.
    """
    if page_count < 1:
        raise PageSpecError("This PDF has no pages.")
    if spec is None or not spec.strip():
        return list(range(page_count))

    selected: set[int] = set()
    for raw in spec.split(","):
        token = raw.strip()
        if not token:
            continue
        match = TOKEN.fullmatch(token)
        if not match:
            raise PageSpecError(
                f"Could not read '{token}'. Use pages like 2, 23 or ranges like 10-20."
            )
        start = int(match.group("start"))
        end = int(match.group("end") or start)
        if start < 1 or end < 1:
            raise PageSpecError("Page numbers start at 1.")
        if start > end:
            raise PageSpecError(f"Range {start}-{end} is backwards.")
        if start > page_count or end > page_count:
            raise PageSpecError(f"This PDF only has {page_count} page{'s' if page_count != 1 else ''}.")
        selected.update(range(start - 1, end))

    if not selected:
        return list(range(page_count))
    return sorted(selected)
