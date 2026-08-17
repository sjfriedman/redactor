export const API_BASE = "http://127.0.0.1:8000";

export type PageInfo = {
  index: number;
  width: number;
  height: number;
  imageUrl: string;
};

export type OpenResponse = {
  jobId: string;
  originalName: string;
  pages: PageInfo[];
};

export type Box = {
  id: string;
  page: number;
  x: number;
  y: number;
  w: number;
  h: number;
  entityType: string;
  score?: number;
  source: "ai" | "manual";
};

export type WordBox = {
  x: number;
  y: number;
  w: number;
  h: number;
  text: string;
};

export type PageWords = {
  page: number;
  words: WordBox[];
};

export type AnalyzeResponse = {
  jobId: string;
  detections: Box[];
  words?: PageWords[];
};

export type JudgeStatus = {
  available: boolean;
  modelPath?: string;
  reason?: string;
  help?: string;
};

export type HealthResponse = {
  ok: boolean;
  tesseract: boolean;
  judge?: JudgeStatus;
};

function detailMessage(payload: unknown, fallback: string): string {
  if (payload && typeof payload === "object" && "detail" in payload) {
    const detail = (payload as { detail: unknown }).detail;
    if (typeof detail === "string") return detail;
    if (detail && typeof detail === "object" && "message" in detail) {
      return String((detail as { message: unknown }).message);
    }
  }
  return fallback;
}

async function parseError(res: Response, fallback: string): Promise<string> {
  try {
    const payload = await res.json();
    return detailMessage(payload, fallback);
  } catch {
    return fallback;
  }
}

export async function getHealth(): Promise<HealthResponse> {
  const res = await fetch(`${API_BASE}/health`);
  if (!res.ok) throw new Error("Engine is not running on 127.0.0.1:8000");
  return res.json();
}

export async function openPdf(file: File): Promise<OpenResponse> {
  const body = new FormData();
  body.append("file", file);
  const res = await fetch(`${API_BASE}/open`, { method: "POST", body });
  if (!res.ok) throw new Error(await parseError(res, "Could not open PDF"));
  const data: OpenResponse = await res.json();
  return {
    ...data,
    pages: data.pages.map((page) => ({
      ...page,
      imageUrl: `${API_BASE}${page.imageUrl}`,
    })),
  };
}

export type AnalyzeStartEvent = {
  type: "start";
  total: number;
  useJudge: boolean;
};

export type AnalyzePageStartEvent = {
  type: "page-start";
  page: number;
  index: number;
  total: number;
};

export type AnalyzePageEvent = {
  type: "page";
  page: number;
  index: number;
  total: number;
  detections: Box[];
  words: WordBox[];
};

export type AnalyzeDoneEvent = {
  type: "done";
  jobId: string;
};

export type AnalyzeErrorEvent = {
  type: "error";
  message: string;
  code?: string;
};

export type AnalyzeEvent =
  | AnalyzeStartEvent
  | AnalyzePageStartEvent
  | AnalyzePageEvent
  | AnalyzeDoneEvent
  | AnalyzeErrorEvent;

export async function analyzeJob(
  jobId: string,
  includeMoney: boolean,
  includeDates = false,
  pages = "",
  useJudge = false,
  onEvent?: (event: AnalyzeEvent) => void,
): Promise<AnalyzeResponse> {
  const res = await fetch(`${API_BASE}/analyze`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      jobId,
      includeMoney,
      includeDates,
      useJudge,
      pages: pages.trim() || null,
    }),
  });
  if (!res.ok) throw new Error(await parseError(res, "Detection failed"));
  if (!res.body) throw new Error("Detection stream failed");

  const detections: Box[] = [];
  const words: PageWords[] = [];
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  const handleLine = (line: string) => {
    const trimmed = line.trim();
    if (!trimmed) return;
    const parsed = JSON.parse(trimmed) as AnalyzeEvent | AnalyzeResponse;
    if ("detections" in parsed && !("type" in parsed)) {
      detections.push(...(parsed.detections ?? []));
      words.push(...(parsed.words ?? []));
      return;
    }
    const event = parsed as AnalyzeEvent;
    if (event.type === "error") {
      throw new Error(event.message || "Detection failed");
    }
    if (event.type === "page") {
      detections.push(...event.detections);
      words.push({ page: event.page, words: event.words });
    }
    onEvent?.(event);
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split("\n");
    buffer = lines.pop() ?? "";
    for (const line of lines) handleLine(line);
  }
  if (buffer.trim()) handleLine(buffer);

  return { jobId, detections, words };
}

export async function fetchPageWords(
  jobId: string,
  pages = "",
): Promise<PageWords[]> {
  const res = await fetch(`${API_BASE}/words`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      jobId,
      pages: pages.trim() || null,
    }),
  });
  if (!res.ok) throw new Error(await parseError(res, "Could not read page words"));
  const data: { words?: PageWords[] } = await res.json();
  return data.words ?? [];
}

export async function exportPdf(jobId: string, boxes: Box[]): Promise<Blob> {
  const res = await fetch(`${API_BASE}/export`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      jobId,
      boxes: boxes.map((box) => ({
        page: box.page,
        x: box.x,
        y: box.y,
        w: box.w,
        h: box.h,
        entityType: box.entityType,
      })),
    }),
  });
  if (!res.ok) throw new Error(await parseError(res, "Export failed"));
  return res.blob();
}