const TOKEN = /^(?<start>\d+)(?:\s*[-–—]\s*(?<end>\d+))?$/;

export function parsePageSpec(spec: string, pageCount: number): number[] {
  if (pageCount < 1) {
    throw new Error("This PDF has no pages.");
  }
  if (!spec.trim()) {
    return Array.from({ length: pageCount }, (_, index) => index);
  }

  const selected = new Set<number>();
  for (const raw of spec.split(",")) {
    const token = raw.trim();
    if (!token) continue;
    const match = TOKEN.exec(token);
    if (!match?.groups) {
      throw new Error(`Could not read '${token}'. Use pages like 2, 23 or ranges like 10-20.`);
    }
    const start = Number(match.groups.start);
    const end = Number(match.groups.end ?? match.groups.start);
    if (start < 1 || end < 1) {
      throw new Error("Page numbers start at 1.");
    }
    if (start > end) {
      throw new Error(`Range ${start}-${end} is backwards.`);
    }
    if (start > pageCount || end > pageCount) {
      throw new Error(`This PDF only has ${pageCount} page${pageCount === 1 ? "" : "s"}.`);
    }
    for (let page = start; page <= end; page += 1) {
      selected.add(page - 1);
    }
  }
  if (selected.size === 0) {
    return Array.from({ length: pageCount }, (_, index) => index);
  }
  return [...selected].sort((a, b) => a - b);
}

export function formatPageSpec(indexes: number[]): string {
  if (!indexes.length) return "";
  const pages = [...new Set(indexes)].sort((a, b) => a - b).map((index) => index + 1);
  const parts: string[] = [];
  let start = pages[0];
  let prev = pages[0];
  for (let i = 1; i < pages.length; i += 1) {
    const current = pages[i];
    if (current === prev + 1) {
      prev = current;
      continue;
    }
    parts.push(start === prev ? `${start}` : `${start}-${prev}`);
    start = current;
    prev = current;
  }
  parts.push(start === prev ? `${start}` : `${start}-${prev}`);
  return parts.join(", ");
}

export function isAllPages(spec: string, pageCount: number): boolean {
  if (!spec.trim()) return true;
  try {
    return parsePageSpec(spec, pageCount).length === pageCount;
  } catch {
    return false;
  }
}
