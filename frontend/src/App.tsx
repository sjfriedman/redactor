import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import {
  analyzeJob,
  exportPdf,
  fetchPageWords,
  getHealth,
  openPdf,
  type Box,
  type PageInfo,
  type WordBox,
} from "./api";
import { formatPageSpec, isAllPages, parsePageSpec } from "./pages";
import { mergeWordsByLine, wordAtPoint, wordsInRect } from "./words";

type Draft = { page: number; x: number; y: number; w: number; h: number };
type Hover = { page: number; x: number; y: number };
type ViewMode = "review" | "preview" | "split";
type EditTool = "draw" | "highlight" | "erase";
type ScanState = {
  page: number;
  index: number;
  total: number;
  completed: number[];
};

type HistoryAction =
  | { type: "add"; box: Box }
  | { type: "addMany"; boxes: Box[] }
  | { type: "remove"; box: Box };

const ENTITY_LABELS: Record<string, string> = {
  EMAIL_ADDRESS: "Email",
  PHONE_NUMBER: "Phone",
  PERSON: "Name",
  LOCATION: "Address",
  US_SSN: "SSN",
  DATE_TIME: "Date",
  MONEY: "Amount",
  MANUAL: "Drawn region",
};

const ZOOM_MIN = 0.5;
const ZOOM_MAX = 2.5;
const ZOOM_STEP = 0.25;

function clampZoom(value: number): number {
  const stepped = Math.round(value / ZOOM_STEP) * ZOOM_STEP;
  return Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, Number(stepped.toFixed(2))));
}

function newId(prefix: string): string {
  return `${prefix}-${crypto.randomUUID()}`;
}

function toImagePoint(
  event: React.MouseEvent<HTMLDivElement>,
  overlay: HTMLDivElement,
  page: PageInfo,
): { x: number; y: number } {
  const rect = overlay.getBoundingClientRect();
  const x = ((event.clientX - rect.left) / rect.width) * page.width;
  const y = ((event.clientY - rect.top) / rect.height) * page.height;
  return {
    x: Math.min(page.width, Math.max(0, x)),
    y: Math.min(page.height, Math.max(0, y)),
  };
}

function normalizeRect(a: { x: number; y: number }, b: { x: number; y: number }) {
  const x = Math.min(a.x, b.x);
  const y = Math.min(a.y, b.y);
  return { x, y, w: Math.abs(a.x - b.x), h: Math.abs(a.y - b.y) };
}

function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

function formatElapsed(ms: number): string {
  const seconds = Math.max(0, Math.floor(ms / 1000));
  const minutes = Math.floor(seconds / 60);
  const rest = seconds % 60;
  return minutes ? `${minutes}:${String(rest).padStart(2, "0")}` : `${seconds}s`;
}

function wordsPreview(
  pageIndex: number,
  words: WordBox[],
  editTool: EditTool,
  draft: Draft | null,
  hover: Hover | null,
  dragStart: { x: number; y: number } | null,
): WordBox[] {
  if (editTool !== "highlight" || !words.length) return [];
  if (draft?.page === pageIndex) {
    if (draft.w < 4 && draft.h < 4) {
      const word = wordAtPoint(words, dragStart?.x ?? draft.x, dragStart?.y ?? draft.y);
      return word ? [word] : [];
    }
    return wordsInRect(words, draft);
  }
  if (!draft && hover?.page === pageIndex) {
    const word = wordAtPoint(words, hover.x, hover.y);
    return word ? [word] : [];
  }
  return [];
}

function ScanOverlay({ active }: { active: boolean }) {
  if (!active) return null;
  return (
    <div className="scan-overlay" aria-hidden="true">
      <div className="scan-beam" />
    </div>
  );
}

function ScanHud({
  title,
  detail,
  progress,
}: {
  title: string;
  detail: string;
  progress: number;
}) {
  const pct = Math.max(0, Math.min(100, Math.round(progress * 100)));
  return (
    <div className="scan-hud-layer" role="status" aria-live="polite">
      <div className="scan-hud">
        <div className="scan-hud-row">
          <span className="btn-spinner" />
          <strong>{title}</strong>
          <span>{detail}</span>
        </div>
        <div
          className="scan-hud-bar"
          role="progressbar"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={pct}
        >
          <span style={{ width: `${pct}%` }} />
        </div>
      </div>
    </div>
  );
}

function PageSheet({
  page,
  boxes,
  words,
  highlightPreview,
  draft,
  showDraft,
  editTool,
  preview = false,
  scanning,
  onMouseDown,
  onMouseMove,
  onMouseUp,
  onDismiss,
}: {
  page: PageInfo;
  boxes: Box[];
  words: WordBox[];
  highlightPreview: WordBox[];
  draft: Draft | null;
  showDraft: boolean;
  editTool: EditTool;
  preview?: boolean;
  scanning: boolean;
  onMouseDown: (event: React.MouseEvent<HTMLDivElement>, page: PageInfo) => void;
  onMouseMove: (event: React.MouseEvent<HTMLDivElement>, page: PageInfo) => void;
  onMouseUp: (page: PageInfo) => void;
  onDismiss: (id: string) => void;
}) {
  return (
    <div className="page-stage">
      <img
        src={page.imageUrl}
        alt={`Page ${page.index + 1}${preview ? " final" : " markup"}`}
        draggable={false}
      />
      <ScanOverlay active={scanning} />
      <div
        className={preview ? "overlay preview" : `overlay tool-${editTool}`}
        onMouseDown={preview ? undefined : (event) => onMouseDown(event, page)}
        onMouseMove={preview ? undefined : (event) => onMouseMove(event, page)}
        onMouseUp={preview ? undefined : () => onMouseUp(page)}
        onMouseLeave={preview ? undefined : () => onMouseUp(page)}
      >
        {boxes.map((box) =>
          preview ? (
            <div
              key={`preview-${box.id}`}
              className="box burned"
              style={{
                left: `${(box.x / page.width) * 100}%`,
                top: `${(box.y / page.height) * 100}%`,
                width: `${(box.w / page.width) * 100}%`,
                height: `${(box.h / page.height) * 100}%`,
              }}
            />
          ) : (
            <div
              key={box.id}
              data-box-id={box.id}
              className={`box ${box.entityType}${editTool === "erase" ? " is-erasable" : ""}`}
              title={
                editTool === "erase"
                  ? `${ENTITY_LABELS[box.entityType] ?? box.entityType} — click to restore`
                  : ENTITY_LABELS[box.entityType] ?? box.entityType
              }
              style={{
                left: `${(box.x / page.width) * 100}%`,
                top: `${(box.y / page.height) * 100}%`,
                width: `${(box.w / page.width) * 100}%`,
                height: `${(box.h / page.height) * 100}%`,
              }}
              onMouseDown={(event) => event.stopPropagation()}
              onClick={() => {
                if (editTool === "erase") onDismiss(box.id);
              }}
            />
          ),
        )}
        {!preview && editTool === "highlight"
          ? words.map((word, index) => (
              <div
                key={`outline-${index}-${word.x}-${word.y}`}
                className="box word-outline"
                style={{
                  left: `${(word.x / page.width) * 100}%`,
                  top: `${(word.y / page.height) * 100}%`,
                  width: `${(word.w / page.width) * 100}%`,
                  height: `${(word.h / page.height) * 100}%`,
                }}
              />
            ))
          : null}
        {!preview && editTool === "highlight"
          ? highlightPreview.map((word, index) => (
              <div
                key={`hit-${index}-${word.x}-${word.y}`}
                className="box word-hit"
                style={{
                  left: `${(word.x / page.width) * 100}%`,
                  top: `${(word.y / page.height) * 100}%`,
                  width: `${(word.w / page.width) * 100}%`,
                  height: `${(word.h / page.height) * 100}%`,
                }}
              />
            ))
          : null}
        {showDraft && draft ? (
          <div
            className={preview ? "box burned" : "box draft"}
            style={{
              left: `${(draft.x / page.width) * 100}%`,
              top: `${(draft.y / page.height) * 100}%`,
              width: `${(draft.w / page.width) * 100}%`,
              height: `${(draft.h / page.height) * 100}%`,
            }}
          />
        ) : null}
      </div>
    </div>
  );
}

function Icon({ children }: { children: React.ReactNode }) {
  return (
    <svg
      width="16"
      height="16"
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {children}
    </svg>
  );
}

export default function App() {
  const fileInputRef = useRef<HTMLInputElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const thumbsRef = useRef<HTMLElement>(null);
  const dragStart = useRef<{ x: number; y: number } | null>(null);
  const dragPage = useRef<number | null>(null);
  const scrollingTo = useRef<number | null>(null);
  const scrollTick = useRef(0);
  const followScan = useRef(true);

  const [jobId, setJobId] = useState<string | null>(null);
  const [originalName, setOriginalName] = useState("");
  const [pages, setPages] = useState<PageInfo[]>([]);
  const [pageIndex, setPageIndex] = useState(0);
  const [boxes, setBoxes] = useState<Box[]>([]);
  const [history, setHistory] = useState<HistoryAction[]>([]);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [includeMoney, setIncludeMoney] = useState(false);
  const [includeDates, setIncludeDates] = useState(false);
  const [useJudge, setUseJudge] = useState(false);
  const [judgeReady, setJudgeReady] = useState(false);
  const [judgeHelp, setJudgeHelp] = useState("");
  const [pageSpec, setPageSpec] = useState("");
  const [busy, setBusy] = useState<"open" | "analyze" | "save" | "words" | null>(null);
  const [hover, setHover] = useState<Hover | null>(null);
  const [status, setStatus] = useState("Engine idle.");
  const [error, setError] = useState<string | null>(null);
  const [dragOver, setDragOver] = useState(false);
  const [viewMode, setViewMode] = useState<ViewMode>("split");
  const [editTool, setEditTool] = useState<EditTool>("erase");
  const [wordsByPage, setWordsByPage] = useState<Record<number, WordBox[]>>({});
  const [scan, setScan] = useState<ScanState | null>(null);
  const [elapsedMs, setElapsedMs] = useState(0);
  const [zoom, setZoom] = useState(1);
  const [pagesOpen, setPagesOpen] = useState(true);

  const selectedPages = useMemo(() => {
    if (!pages.length) return [];
    try {
      return parsePageSpec(pageSpec, pages.length);
    } catch {
      return [];
    }
  }, [pageSpec, pages.length]);
  const selectedSet = useMemo(() => new Set(selectedPages), [selectedPages]);
  const pageSpecError = useMemo(() => {
    if (!pages.length || !pageSpec.trim()) return null;
    try {
      parsePageSpec(pageSpec, pages.length);
      return null;
    } catch (err) {
      return err instanceof Error ? err.message : "Invalid page list.";
    }
  }, [pageSpec, pages.length]);
  const selectingAll = isAllPages(pageSpec, pages.length);
  const boxesByPage = useMemo(() => {
    const grouped: Record<number, Box[]> = {};
    for (const box of boxes) {
      (grouped[box.page] ??= []).push(box);
    }
    return grouped;
  }, [boxes]);

  const goToPage = useCallback((index: number, behavior: ScrollBehavior = "smooth") => {
    setPageIndex(index);
    scrollingTo.current = index;
    const el = scrollRef.current?.querySelector(`[data-doc-page="${index}"]`);
    el?.scrollIntoView({ behavior, block: "start" });
    window.setTimeout(
      () => {
        if (scrollingTo.current === index) scrollingTo.current = null;
      },
      behavior === "smooth" ? 500 : 0,
    );
  }, []);

  useEffect(() => {
    const root = scrollRef.current;
    if (!root || !pages.length) return;

    const pageInView = () => {
      const rows = root.querySelectorAll<HTMLElement>("[data-doc-page]");
      if (!rows.length) return null;
      const marker = root.getBoundingClientRect().top + Math.min(160, root.clientHeight * 0.3);
      let current = Number(rows[0].dataset.docPage ?? 0);
      for (const row of rows) {
        if (row.getBoundingClientRect().top <= marker + 1) {
          current = Number(row.dataset.docPage ?? current);
        }
      }
      return current;
    };

    const sync = () => {
      if (scrollingTo.current != null) return;
      if (scrollTick.current) return;
      scrollTick.current = window.requestAnimationFrame(() => {
        scrollTick.current = 0;
        const next = pageInView();
        if (next == null) return;
        setPageIndex((current) => (current === next ? current : next));
      });
    };

    const observer = new IntersectionObserver(sync, {
      root,
      threshold: [0, 0.15, 0.3, 0.45, 0.6, 0.75, 0.9, 1],
    });
    root.querySelectorAll("[data-doc-page]").forEach((row) => observer.observe(row));
    root.addEventListener("scroll", sync, { passive: true });
    sync();
    return () => {
      observer.disconnect();
      root.removeEventListener("scroll", sync);
      if (scrollTick.current) window.cancelAnimationFrame(scrollTick.current);
      scrollTick.current = 0;
    };
  }, [pages.length, viewMode]);

  useEffect(() => {
    const thumb = thumbsRef.current?.querySelector<HTMLElement>(`[data-page-index="${pageIndex}"]`);
    if (!thumb || !thumbsRef.current || !pagesOpen) return;
    const side = thumbsRef.current.getBoundingClientRect();
    const card = thumb.getBoundingClientRect();
    if (card.top < side.top + 12 || card.bottom > side.bottom - 12) {
      thumb.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
  }, [pageIndex, pagesOpen]);

  useEffect(() => {
    if (busy !== "analyze") {
      setElapsedMs(0);
      return;
    }
    const started = Date.now();
    const id = window.setInterval(() => setElapsedMs(Date.now() - started), 250);
    return () => window.clearInterval(id);
  }, [busy]);

  useEffect(() => {
    if (busy !== "analyze" || scan == null || !followScan.current) return;
    const thumb = thumbsRef.current?.querySelector<HTMLElement>(`[data-page-index="${scan.page}"]`);
    thumb?.scrollIntoView({ block: "nearest" });
  }, [busy, scan]);

  useEffect(() => {
    if (busy !== "analyze") return;
    const roots = [scrollRef.current, thumbsRef.current].filter(
      (el): el is HTMLElement => el != null,
    );

    const breakFollow = () => {
      followScan.current = false;
    };

    const onPointerDown = (event: PointerEvent) => {
      const root = event.currentTarget as HTMLElement;
      const rect = root.getBoundingClientRect();
      const onVBar = event.clientX - rect.left > root.clientWidth;
      const onHBar = event.clientY - rect.top > root.clientHeight;
      if (onVBar || onHBar) breakFollow();
    };

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey) return;
      const target = event.target as HTMLElement | null;
      if (target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.isContentEditable)) {
        return;
      }
      if (
        event.key === "ArrowUp" ||
        event.key === "ArrowDown" ||
        event.key === "PageUp" ||
        event.key === "PageDown" ||
        event.key === "Home" ||
        event.key === "End" ||
        event.key === " "
      ) {
        breakFollow();
      }
    };

    for (const root of roots) {
      root.addEventListener("wheel", breakFollow, { passive: true });
      root.addEventListener("touchmove", breakFollow, { passive: true });
      root.addEventListener("pointerdown", onPointerDown);
    }
    window.addEventListener("keydown", onKeyDown);
    return () => {
      for (const root of roots) {
        root.removeEventListener("wheel", breakFollow);
        root.removeEventListener("touchmove", breakFollow);
        root.removeEventListener("pointerdown", onPointerDown);
      }
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [busy]);

  useEffect(() => {
    getHealth()
      .then((health) => {
        const ready = Boolean(health.judge?.available);
        setJudgeReady(ready);
        setUseJudge(ready);
        setJudgeHelp(health.judge?.help ?? "");
        if (!health.tesseract) {
          setStatus("Engine is up, but Tesseract is missing. Install it before detecting PII.");
        } else if (ready) {
          setStatus("Local engine ready. Basic PII is available.");
        } else {
          setStatus("Local engine ready. Nothing leaves this machine.");
        }
      })
      .catch(() => {
        setError("Cannot reach the local engine at 127.0.0.1:8000.");
      });
  }, []);

  const loadFile = useCallback(async (file: File) => {
    setError(null);
    setBusy("open");
    setStatus("Rasterizing PDF…");
    try {
      const opened = await openPdf(file);
      setJobId(opened.jobId);
      setOriginalName(opened.originalName);
      setPages(opened.pages);
      setPageIndex(0);
      setBoxes([]);
      setHistory([]);
      setWordsByPage({});
      setPageSpec("");
      setScan(null);
      setViewMode("split");
      setEditTool("erase");
      setZoom(1);
      setStatus(`${opened.pages.length} page${opened.pages.length === 1 ? "" : "s"} ready.`);
      requestAnimationFrame(() => {
        if (scrollRef.current) scrollRef.current.scrollTop = 0;
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not open PDF");
    } finally {
      setBusy(null);
    }
  }, []);

  const onDetect = async () => {
    if (!jobId) return;
    let selected: number[];
    try {
      selected = parsePageSpec(pageSpec, pages.length);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Invalid page list.");
      return;
    }
    const returnTo = pageIndex;
    followScan.current = true;
    setError(null);
    setBusy("analyze");
    setHistory([]);
    setBoxes((current) => current.filter((box) => box.source === "manual"));
    setScan({
      page: selected[0] ?? 0,
      index: 0,
      total: selected.length,
      completed: [],
    });
    if (selected[0] !== undefined) goToPage(selected[0]);
    setStatus("Starting the local model…");
    try {
      const result = await analyzeJob(
        jobId,
        includeMoney,
        includeDates,
        pageSpec,
        useJudge,
        (event) => {
          if (event.type === "page-start") {
            if (followScan.current) goToPage(event.page);
            setScan((current) => ({
              page: event.page,
              index: event.index,
              total: event.total,
              completed: current?.completed ?? [],
            }));
            setStatus(`Scanning page ${event.index + 1} of ${event.total} with the local model…`);
            return;
          }
          if (event.type !== "page") return;
          setBoxes((current) => [...current, ...event.detections]);
          setWordsByPage((current) => ({ ...current, [event.page]: event.words }));
          setScan((current) => ({
            page: event.page,
            index: event.index,
            total: event.total,
            completed: [...(current?.completed ?? []), event.page],
          }));
        },
      );
      setEditTool(result.detections.length ? "erase" : "highlight");
      if (followScan.current) goToPage(returnTo);
      setStatus(
        result.detections.length
          ? `${result.detections.length} region${result.detections.length === 1 ? "" : "s"} found. Use Restore to click a mark off, or Draw region to add one.`
          : "No PII found. Use Draw region, then drag on the page to black out anything missed.",
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Detection failed");
      if (followScan.current) goToPage(returnTo);
    } finally {
      setBusy(null);
      setScan(null);
    }
  };

  const dismissBox = (id: string) => {
    const box = boxes.find((item) => item.id === id);
    if (!box) return;
    setBoxes((current) => current.filter((item) => item.id !== id));
    setHistory((current) => [...current, { type: "remove", box }]);
  };

  const undo = () => {
    const action = history[history.length - 1];
    if (!action) return;
    setHistory((current) => current.slice(0, -1));
    if (action.type === "add") {
      setBoxes((current) => current.filter((item) => item.id !== action.box.id));
    } else if (action.type === "addMany") {
      const ids = new Set(action.boxes.map((box) => box.id));
      setBoxes((current) => current.filter((item) => !ids.has(item.id)));
    } else {
      setBoxes((current) => [...current, action.box]);
    }
  };

  const togglePage = (index: number) => {
    if (!pages.length) return;
    const current = selectingAll
      ? pages.map((item) => item.index)
      : selectedPages;
    const next = current.includes(index)
      ? current.filter((item) => item !== index)
      : [...current, index];
    if (!next.length || next.length === pages.length) {
      setPageSpec("");
      return;
    }
    setPageSpec(formatPageSpec(next));
  };

  const visiblePage = pages[pageIndex];

  const ensurePageWords = useCallback(
    async (index: number) => {
      if (!jobId || wordsByPage[index]) return;
      setBusy("words");
      setStatus("Reading words…");
      try {
        const entries = await fetchPageWords(jobId, String(index + 1));
        setWordsByPage((current) => {
          const next = { ...current };
          for (const entry of entries) {
            next[entry.page] = entry.words;
          }
          if (!next[index]) next[index] = [];
          return next;
        });
        setStatus("Select text: drag across words to black them out.");
      } catch (err) {
        setError(err instanceof Error ? err.message : "Could not read page words");
      } finally {
        setBusy(null);
      }
    },
    [jobId, wordsByPage],
  );

  const setTool = (tool: EditTool) => {
    dragStart.current = null;
    dragPage.current = null;
    setDraft(null);
    setHover(null);
    setEditTool(tool);
    if (tool === "draw") {
      setStatus("Draw region: drag to black out an area.");
    } else if (tool === "highlight") {
      setStatus("Select text: drag across words to black them out.");
      if (visiblePage && wordsByPage[visiblePage.index] === undefined) {
        void ensurePageWords(visiblePage.index);
      }
    } else {
      setStatus("Restore: click a mark to show it again.");
    }
  };

  useEffect(() => {
    if (editTool !== "highlight" || !visiblePage || wordsByPage[visiblePage.index] !== undefined) return;
    void ensurePageWords(visiblePage.index);
  }, [editTool, ensurePageWords, visiblePage, wordsByPage]);

  const onOverlayMouseDown = (event: React.MouseEvent<HTMLDivElement>, targetPage: PageInfo) => {
    if (busy !== null) return;
    if (event.button !== 0) return;
    if (editTool !== "draw" && editTool !== "highlight") return;
    const pageWords = wordsByPage[targetPage.index] ?? [];
    if (editTool === "highlight") {
      if (wordsByPage[targetPage.index] === undefined) {
        void ensurePageWords(targetPage.index);
        return;
      }
      if (!pageWords.length) return;
    }
    const target = event.target as HTMLElement;
    if (target.dataset.boxId) return;
    const point = toImagePoint(event, event.currentTarget, targetPage);
    dragStart.current = point;
    dragPage.current = targetPage.index;
    setDraft({ page: targetPage.index, x: point.x, y: point.y, w: 0, h: 0 });
  };

  const onOverlayMouseMove = (event: React.MouseEvent<HTMLDivElement>, targetPage: PageInfo) => {
    const point = toImagePoint(event, event.currentTarget, targetPage);
    if (dragStart.current && dragPage.current === targetPage.index) {
      const rect = normalizeRect(dragStart.current, point);
      setDraft({ page: targetPage.index, ...rect });
      return;
    }
    if (editTool === "highlight") setHover({ page: targetPage.index, ...point });
  };

  const onOverlayMouseUp = (targetPage: PageInfo) => {
    if (!dragStart.current || !draft || dragPage.current !== targetPage.index) {
      if (dragPage.current == null) {
        setHover((current) => (current?.page === targetPage.index ? null : current));
      }
      return;
    }
    const pageWords = wordsByPage[targetPage.index] ?? [];
    if (editTool === "highlight") {
      const selected =
        draft.w < 4 && draft.h < 4
          ? (() => {
              const word = wordAtPoint(pageWords, dragStart.current.x, dragStart.current.y);
              return word ? [word] : [];
            })()
          : wordsInRect(pageWords, draft);
      const rects = mergeWordsByLine(selected);
      if (rects.length) {
        const added: Box[] = rects.map((rect) => ({
          id: newId("manual"),
          page: targetPage.index,
          x: rect.x,
          y: rect.y,
          w: rect.w,
          h: rect.h,
          entityType: "MANUAL",
          source: "manual",
        }));
        setBoxes((current) => [...current, ...added]);
        setHistory((current) => [...current, { type: "addMany", boxes: added }]);
      }
    } else if (draft.w >= 4 && draft.h >= 4) {
      const box: Box = {
        id: newId("manual"),
        page: targetPage.index,
        x: draft.x,
        y: draft.y,
        w: draft.w,
        h: draft.h,
        entityType: "MANUAL",
        source: "manual",
      };
      setBoxes((current) => [...current, box]);
      setHistory((current) => [...current, { type: "add", box }]);
    }
    dragStart.current = null;
    dragPage.current = null;
    setDraft(null);
    setHover(null);
  };

  const onSave = async () => {
    if (!jobId) return;
    setError(null);
    setBusy("save");
    setStatus("Writing flattened PDF…");
    try {
      const blob = await exportPdf(jobId, boxes);
      const filename = `${originalName.replace(/\.pdf$/i, "") || "document"}_redacted.pdf`;
      const buffer = new Uint8Array(await blob.arrayBuffer());
      if (window.redact?.savePdf) {
        const result = await window.redact.savePdf(filename, buffer);
        setStatus(result.saved ? `Exported ${result.filePath}` : "Export canceled.");
      } else {
        downloadBlob(blob, filename);
        setStatus("PDF downloaded.");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Export failed");
    } finally {
      setBusy(null);
    }
  };

  const bumpZoom = (delta: number) => setZoom((current) => clampZoom(current + delta));

  useEffect(() => {
    const root = scrollRef.current;
    if (!root || !pages.length) return;
    const onWheel = (event: WheelEvent) => {
      if (!event.ctrlKey && !event.metaKey) return;
      event.preventDefault();
      bumpZoom(event.deltaY > 0 ? -ZOOM_STEP : ZOOM_STEP);
    };
    root.addEventListener("wheel", onWheel, { passive: false });
    return () => root.removeEventListener("wheel", onWheel);
  }, [pages.length]);

  useEffect(() => {
    if (!pages.length) return;
    const onKey = (event: KeyboardEvent) => {
      if (!event.ctrlKey && !event.metaKey) return;
      if (event.key === "=" || event.key === "+") {
        event.preventDefault();
        bumpZoom(ZOOM_STEP);
      } else if (event.key === "-" || event.key === "_") {
        event.preventDefault();
        bumpZoom(-ZOOM_STEP);
      } else if (event.key === "0") {
        event.preventDefault();
        setZoom(1);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [pages.length]);

  const toolsEnabled = Boolean(jobId) && busy === null && viewMode !== "preview";
  const scanning = busy === "analyze";
  const scanTitle =
    scan != null
      ? `${scan.index + 1} / ${scan.total}`
      : "Starting";
  const scanDetail = formatElapsed(elapsedMs);
  const scanProgress =
    scan == null || scan.total < 1
      ? 0
      : (scan.completed.length + (scan.completed.includes(scan.page) ? 0 : 0.4)) /
        scan.total;

  return (
    <div className="app">
      <header className="chrome">
        <div className="toolbar">
          <div className="brand">
            <strong>Local PDF Redactor</strong>
            <span>Presidio</span>
          </div>
          <div className="toolbar-actions">
            <div className="file-group">
              <button className="btn" onClick={() => fileInputRef.current?.click()} disabled={busy !== null}>
                <Icon>
                  <path d="M2.5 13.5V4.5h4l1.2 1.5H13.5v7.5H2.5z" />
                  <path d="M2.5 6.5h11" />
                </Icon>
                Open PDF
              </button>
              <input
                ref={fileInputRef}
                type="file"
                accept="application/pdf,.pdf"
                hidden
                onChange={(event) => {
                  const file = event.target.files?.[0];
                  if (file) void loadFile(file);
                  event.target.value = "";
                }}
              />
              {originalName ? (
                <span className="file-name" title={originalName}>
                  {originalName}
                </span>
              ) : (
                <span className="file-name is-empty">No file selected</span>
              )}
            </div>
            <div className="detect-cluster">
              <div className="include-box" role="group" aria-label="What to include">
                <span className="include-label">Also include</span>
                <label className="option-chip">
                  <input
                    type="checkbox"
                    checked={includeMoney}
                    onChange={(event) => setIncludeMoney(event.target.checked)}
                  />
                  Amounts
                </label>
                <label className="option-chip">
                  <input
                    type="checkbox"
                    checked={includeDates}
                    onChange={(event) => setIncludeDates(event.target.checked)}
                  />
                  Dates
                </label>
                <span className="include-rule" aria-hidden="true" />
                <label
                  className={judgeReady ? "option-chip" : "option-chip is-disabled"}
                  title={
                    judgeReady
                      ? "Drop false-positive boxes with a local model. Every detector hit is reviewed with nearby text."
                      : judgeHelp
                  }
                >
                  <input
                    type="checkbox"
                    checked={useJudge}
                    disabled={!judgeReady}
                    onChange={(event) => setUseJudge(event.target.checked)}
                  />
                  Basic PII
                </label>
              </div>
              <button
                className={`btn btn-primary btn-detect${busy === "analyze" ? " is-working" : ""}`}
                onClick={() => void onDetect()}
                disabled={!jobId || busy !== null || Boolean(pageSpecError)}
                aria-busy={busy === "analyze"}
              >
                {busy === "analyze" ? (
                  <span className="btn-spinner" aria-hidden="true" />
                ) : (
                  <Icon>
                    <circle cx="7" cy="7" r="3.75" />
                    <path d="M10 10.25 13.5 13.75" />
                  </Icon>
                )}
                {busy === "analyze" ? "Scanning…" : "Detect PII"}
              </button>
            </div>
            <span className="spacer" />
            <button className="btn" onClick={() => void onSave()} disabled={!jobId || busy !== null}>
              <Icon>
                <path d="M8 3.5v7" />
                <path d="M5.25 8.25 8 11l2.75-2.75" />
                <path d="M3.5 13.5h9" />
              </Icon>
              {busy === "save" ? "Exporting…" : "Export PDF"}
            </button>
          </div>
        </div>
        <div
          className={`status${error ? " error" : ""}${busy === "analyze" ? " is-busy" : ""}`}
          role="status"
          aria-live="polite"
        >
          {error ?? (
            <>
              {busy === "analyze" ? <span className="status-dot" aria-hidden="true" /> : null}
              {busy === "analyze" && elapsedMs > 0
                ? `${status} ${formatElapsed(elapsedMs)}`
                : status}
            </>
          )}
        </div>
      </header>

      <div className={`workspace${pagesOpen ? "" : " pages-collapsed"}`}>
        <aside className="thumbs" aria-hidden={!pagesOpen} inert={!pagesOpen ? true : undefined}>
          <div className="thumbs-panel" ref={thumbsRef}>
          <div className="thumbs-head">
            <h2>Pages</h2>
            <button
              type="button"
              className="thumbs-toggle"
              aria-label="Hide pages"
              onClick={() => setPagesOpen(false)}
            >
              <Icon>
                <path d="M10 4 6 8l4 4" />
              </Icon>
            </button>
          </div>
          {pages.length > 1 ? (
            <div className="page-picker">
              <input
                type="text"
                value={pageSpec}
                placeholder="All pages"
                aria-label="Pages to include"
                disabled={busy !== null}
                onChange={(event) => setPageSpec(event.target.value)}
              />
              <p className={pageSpecError ? "page-picker-hint error" : "page-picker-hint"}>
                {pageSpecError
                  ? pageSpecError
                  : selectingAll
                    ? "Empty = whole PDF. Example: 10-20, 2, 23"
                    : `${selectedPages.length} of ${pages.length} pages`}
              </p>
            </div>
          ) : null}
          {pages.map((item) => {
            const included = selectingAll || selectedSet.has(item.index);
            const scanning = busy === "analyze" && scan?.page === item.index;
            const scanned = Boolean(scan?.completed.includes(item.index)) && !scanning;
            return (
              <div
                key={item.index}
                data-page-index={item.index}
                className={`thumb${item.index === pageIndex ? " active" : ""}${included ? "" : " skipped"}${scanning ? " scanning" : ""}${scanned ? " scanned" : ""}`}
                aria-current={item.index === pageIndex ? "page" : undefined}
              >
                <button
                  type="button"
                  className="thumb-select"
                  aria-pressed={included}
                  aria-label={included ? `Skip page ${item.index + 1}` : `Include page ${item.index + 1}`}
                  disabled={busy !== null}
                  onClick={() => togglePage(item.index)}
                >
                  {included ? "✓" : ""}
                </button>
                <button
                  type="button"
                  className="thumb-open"
                  onClick={() => {
                    followScan.current = false;
                    goToPage(item.index);
                  }}
                >
                  <img src={item.imageUrl} alt={`Page ${item.index + 1}`} />
                  <span>Page {item.index + 1}</span>
                </button>
              </div>
            );
          })}
          </div>
        </aside>

        <main
          className="stage-wrap"
          onDragOver={(event) => {
            event.preventDefault();
            setDragOver(true);
          }}
          onDragLeave={() => setDragOver(false)}
          onDrop={(event) => {
            event.preventDefault();
            setDragOver(false);
            const file = event.dataTransfer.files[0];
            if (file) void loadFile(file);
          }}
        >
          {pagesOpen ? null : (
            <button
              type="button"
              className="thumbs-reveal"
              aria-label="Show pages"
              onClick={() => setPagesOpen(true)}
            >
              <Icon>
                <path d="M6 4l4 4-4 4" />
              </Icon>
            </button>
          )}
          {!pages.length ? (
            <div className={`dropzone${dragOver ? " drag" : ""}`}>
              <h1>Open a PDF</h1>
              <p>
                Pages stay on this computer. Detect PII, restore false hits, then draw or select
                anything missed before you export.
              </p>
              <button className="btn btn-primary" onClick={() => fileInputRef.current?.click()}>
                <Icon>
                  <path d="M2.5 13.5V4.5h4l1.2 1.5H13.5v7.5H2.5z" />
                  <path d="M2.5 6.5h11" />
                </Icon>
                Open PDF
              </button>
            </div>
          ) : (
            <div className="stage">
              <div className="canvas-chrome">
                <div className="view-tabs" role="tablist" aria-label="Page view">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={viewMode === "review"}
                    className={viewMode === "review" ? "active" : ""}
                    onClick={() => setViewMode("review")}
                  >
                    Markup
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={viewMode === "preview"}
                    className={viewMode === "preview" ? "active" : ""}
                    onClick={() => setViewMode("preview")}
                  >
                    Final
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={viewMode === "split"}
                    className={viewMode === "split" ? "active" : ""}
                    onClick={() => setViewMode("split")}
                  >
                    Side by side
                  </button>
                </div>
                {viewMode !== "preview" ? (
                  <div className="tool-group">
                    <div className="tool-pills" role="tablist" aria-label="Edit tool">
                      <button
                        type="button"
                        role="tab"
                        aria-selected={editTool === "draw"}
                        className={editTool === "draw" ? "active" : ""}
                        onClick={() => setTool("draw")}
                        disabled={!toolsEnabled}
                      >
                        <Icon>
                          <rect x="3" y="3.5" width="10" height="9" rx="1" />
                        </Icon>
                        Draw region
                      </button>
                      <button
                        type="button"
                        role="tab"
                        aria-selected={editTool === "highlight"}
                        className={editTool === "highlight" ? "active" : ""}
                        onClick={() => setTool("highlight")}
                        disabled={!toolsEnabled}
                        title="Select words like a highlighter"
                      >
                        <Icon>
                          <path d="M3.5 12.5 5.5 11.5 12 5l1.5 1.5-6.5 6.5-2 1z" />
                          <path d="M10.75 6.25 12.25 7.75" />
                        </Icon>
                        Select text
                      </button>
                      <button
                        type="button"
                        role="tab"
                        aria-selected={editTool === "erase"}
                        className={editTool === "erase" ? "active" : ""}
                        onClick={() => setTool("erase")}
                        disabled={!toolsEnabled}
                      >
                        <Icon>
                          <path d="M3.5 8.5 7.5 4.5h3L13 7v3H9.5L3.5 8.5z" />
                          <path d="M3.5 13.5h9" />
                        </Icon>
                        Restore
                      </button>
                    </div>
                    <button
                      className="btn btn-quiet"
                      onClick={undo}
                      disabled={!history.length || !toolsEnabled}
                    >
                      <Icon>
                        <path d="M4.5 7h6.25a3 3 0 1 1 0 6H8" />
                        <path d="M4.5 7 7 4.5M4.5 7 7 9.5" />
                      </Icon>
                      Undo
                    </button>
                  </div>
                ) : null}
                <div className="zoom-group" role="group" aria-label="Document zoom">
                  <button
                    type="button"
                    className="btn btn-quiet"
                    aria-label="Zoom out"
                    title="Zoom out"
                    disabled={zoom <= ZOOM_MIN}
                    onClick={() => bumpZoom(-ZOOM_STEP)}
                  >
                    <Icon>
                      <circle cx="7" cy="7" r="4" />
                      <path d="M5 7h4" />
                      <path d="M10.25 10.25 13.5 13.5" />
                    </Icon>
                  </button>
                  <button
                    type="button"
                    className="zoom-level"
                    title="Reset to 100%"
                    onClick={() => setZoom(1)}
                  >
                    {Math.round(zoom * 100)}%
                  </button>
                  <button
                    type="button"
                    className="btn btn-quiet"
                    aria-label="Zoom in"
                    title="Zoom in"
                    disabled={zoom >= ZOOM_MAX}
                    onClick={() => bumpZoom(ZOOM_STEP)}
                  >
                    <Icon>
                      <circle cx="7" cy="7" r="4" />
                      <path d="M5 7h4M7 5v4" />
                      <path d="M10.25 10.25 13.5 13.5" />
                    </Icon>
                  </button>
                </div>
              </div>
              <div className="doc-frame">
              <div
                ref={scrollRef}
                className={`doc-scroll${viewMode === "split" ? " split" : ""}`}
                style={{ "--doc-zoom": zoom } as CSSProperties}
              >
                {pages.map((item) => {
                  const pageWords = wordsByPage[item.index] ?? [];
                  const pageBoxes = boxesByPage[item.index] ?? [];
                  const previewHits = wordsPreview(
                    item.index,
                    pageWords,
                    editTool,
                    draft,
                    hover,
                    dragStart.current,
                  );
                  const showDraft = draft?.page === item.index;
                  const pageScanning = scanning && scan?.page === item.index;
                  return (
                    <section
                      key={item.index}
                      data-doc-page={item.index}
                      className={`doc-page${item.index === pageIndex ? " is-current" : ""}`}
                    >
                      <div className="doc-row">
                        {viewMode !== "preview" ? (
                          <figure className="pane">
                            <PageSheet
                              page={item}
                              boxes={pageBoxes}
                              words={pageWords}
                              highlightPreview={previewHits}
                              draft={draft}
                              showDraft={showDraft && editTool === "draw"}
                              editTool={editTool}
                              scanning={pageScanning}
                              onMouseDown={onOverlayMouseDown}
                              onMouseMove={onOverlayMouseMove}
                              onMouseUp={onOverlayMouseUp}
                              onDismiss={dismissBox}
                            />
                          </figure>
                        ) : null}
                        {viewMode !== "review" ? (
                          <figure className="pane">
                            <PageSheet
                              page={item}
                              boxes={pageBoxes}
                              words={[]}
                              highlightPreview={[]}
                              draft={draft}
                              showDraft={showDraft}
                              editTool={editTool}
                              preview
                              scanning={pageScanning}
                              onMouseDown={onOverlayMouseDown}
                              onMouseMove={onOverlayMouseMove}
                              onMouseUp={onOverlayMouseUp}
                              onDismiss={dismissBox}
                            />
                          </figure>
                        ) : null}
                      </div>
                      <p className="doc-page-label">Page {item.index + 1}</p>
                    </section>
                  );
                })}
              </div>
              {scanning ? (
                <ScanHud title={scanTitle} detail={scanDetail} progress={scanProgress} />
              ) : null}
              </div>
            </div>
          )}
        </main>
      </div>
    </div>
  );
}
