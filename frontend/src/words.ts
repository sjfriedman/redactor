export type WordBox = {
  x: number;
  y: number;
  w: number;
  h: number;
  text: string;
};

export type Rect = { x: number; y: number; w: number; h: number };

export function wordCenter(word: WordBox): { x: number; y: number } {
  return { x: word.x + word.w / 2, y: word.y + word.h / 2 };
}

export function pointInRect(x: number, y: number, rect: Rect): boolean {
  return x >= rect.x && x <= rect.x + rect.w && y >= rect.y && y <= rect.y + rect.h;
}

export function wordAtPoint(words: WordBox[], x: number, y: number): WordBox | undefined {
  return words.find((word) => pointInRect(x, y, word));
}

/** Words whose center lies in the drag rect. A click uses wordAtPoint instead. */
export function wordsInRect(words: WordBox[], rect: Rect): WordBox[] {
  return words.filter((word) => {
    const center = wordCenter(word);
    return pointInRect(center.x, center.y, rect);
  });
}

export function mergeWordsByLine(words: WordBox[], padding = 2): Rect[] {
  if (!words.length) return [];
  const sorted = [...words].sort((a, b) => a.y - b.y || a.x - b.x);
  const lines: WordBox[][] = [];
  for (const word of sorted) {
    const line = lines.find((group) => {
      const sample = group[0];
      const threshold = Math.max(sample.h, word.h) * 0.6;
      return Math.abs(sample.y + sample.h / 2 - (word.y + word.h / 2)) <= threshold;
    });
    if (line) line.push(word);
    else lines.push([word]);
  }
  return lines.map((group) => {
    const left = Math.min(...group.map((item) => item.x)) - padding;
    const top = Math.min(...group.map((item) => item.y)) - padding;
    const right = Math.max(...group.map((item) => item.x + item.w)) + padding;
    const bottom = Math.max(...group.map((item) => item.y + item.h)) + padding;
    return { x: left, y: top, w: right - left, h: bottom - top };
  });
}
