from __future__ import annotations

import json
import shutil
import tempfile
import uuid
from collections.abc import Iterator
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.pages import PageSpecError, parse_page_spec
from app.pdf import rasterize_pdf, write_pdf_from_images
from app.judge import judge_status
from app.pii import EngineError, analyze_page, ocr_page_words, tesseract_available
from app.redact import apply_boxes

app = FastAPI(title="Local PDF Redactor", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:5174",
        "http://127.0.0.1:5174",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

JOBS_ROOT = Path(tempfile.gettempdir()) / "local-pdf-redactor"
JOBS_ROOT.mkdir(parents=True, exist_ok=True)
jobs: dict[str, dict] = {}


class AnalyzeBody(BaseModel):
    jobId: str
    includeMoney: bool = False
    includeDates: bool = False
    useJudge: bool = False
    pages: str | None = None


class WordsBody(BaseModel):
    jobId: str
    pages: str | None = None


class Box(BaseModel):
    page: int
    x: float
    y: float
    w: float
    h: float
    entityType: str | None = None


class ExportBody(BaseModel):
    jobId: str
    boxes: list[Box] = Field(default_factory=list)


def _job_or_404(job_id: str) -> dict:
    job = jobs.get(job_id)
    if job is None or not Path(job["dir"]).exists():
        raise HTTPException(status_code=404, detail="Job not found. Open the PDF again.")
    return job


@app.get("/health")
def health() -> dict:
    return {
        "ok": True,
        "tesseract": tesseract_available(),
        "judge": judge_status(),
        "bind": "127.0.0.1",
    }


@app.post("/open")
async def open_pdf(file: UploadFile = File(...)) -> dict:
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Please attach a PDF file.")

    job_id = uuid.uuid4().hex
    job_dir = JOBS_ROOT / job_id
    pages_dir = job_dir / "pages"
    job_dir.mkdir(parents=True, exist_ok=True)

    original_name = Path(file.filename).name
    pdf_path = job_dir / "source.pdf"
    contents = await file.read()
    if not contents:
        shutil.rmtree(job_dir, ignore_errors=True)
        raise HTTPException(status_code=400, detail="The PDF was empty.")
    pdf_path.write_bytes(contents)

    try:
        pages = rasterize_pdf(pdf_path, pages_dir)
    except Exception as exc:
        shutil.rmtree(job_dir, ignore_errors=True)
        raise HTTPException(status_code=400, detail=f"Could not read PDF: {exc}") from exc

    jobs[job_id] = {
        "id": job_id,
        "dir": str(job_dir),
        "originalName": original_name,
        "pages": pages,
    }
    return {
        "jobId": job_id,
        "originalName": original_name,
        "pages": [
            {
                **page,
                "imageUrl": f"/jobs/{job_id}/pages/{page['index']}.png",
            }
            for page in pages
        ],
    }


@app.get("/jobs/{job_id}/pages/{page_index}.png")
def page_image(job_id: str, page_index: int) -> FileResponse:
    job = _job_or_404(job_id)
    path = Path(job["dir"]) / "pages" / f"{page_index}.png"
    if not path.exists():
        raise HTTPException(status_code=404, detail="Page not found.")
    return FileResponse(path, media_type="image/png")


def _analyze_events(body: AnalyzeBody, job: dict, selected: list[int]) -> Iterator[str]:
    pages_dir = Path(job["dir"]) / "pages"
    pdf_path = Path(job["dir"]) / "source.pdf"
    total = len(selected)
    yield json.dumps({"type": "start", "total": total, "useJudge": body.useJudge}) + "\n"
    try:
        for index, page_index in enumerate(selected):
            yield json.dumps(
                {
                    "type": "page-start",
                    "page": page_index,
                    "index": index,
                    "total": total,
                }
            ) + "\n"
            image_path = pages_dir / f"{page_index}.png"
            hits, page_words = analyze_page(
                image_path,
                include_money=body.includeMoney,
                include_dates=body.includeDates,
                use_judge=body.useJudge,
                pdf_path=pdf_path,
                page_index=page_index,
            )
            detections = [
                {
                    "id": f"ai-{page_index}-{i}-{uuid.uuid4().hex[:8]}",
                    "page": page_index,
                    "source": "ai",
                    **hit,
                }
                for i, hit in enumerate(hits)
            ]
            yield json.dumps(
                {
                    "type": "page",
                    "page": page_index,
                    "index": index,
                    "total": total,
                    "detections": detections,
                    "words": page_words,
                }
            ) + "\n"
        yield json.dumps({"type": "done", "jobId": body.jobId}) + "\n"
    except EngineError as exc:
        yield json.dumps({"type": "error", "code": exc.code, "message": exc.message}) + "\n"
    except Exception:
        yield json.dumps({"type": "error", "message": "Detection failed"}) + "\n"


@app.post("/analyze")
def analyze(body: AnalyzeBody) -> StreamingResponse:
    job = _job_or_404(body.jobId)
    try:
        selected = parse_page_spec(body.pages, len(job["pages"]))
    except PageSpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return StreamingResponse(
        _analyze_events(body, job, selected),
        media_type="application/x-ndjson",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/words")
def words(body: WordsBody) -> dict:
    job = _job_or_404(body.jobId)
    pages_dir = Path(job["dir"]) / "pages"
    pdf_path = Path(job["dir"]) / "source.pdf"
    try:
        selected = parse_page_spec(body.pages, len(job["pages"]))
    except PageSpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    selected_set = set(selected)
    page_words: list[dict] = []
    try:
        for page in job["pages"]:
            if page["index"] not in selected_set:
                continue
            image_path = pages_dir / f"{page['index']}.png"
            page_words.append(
                {
                    "page": page["index"],
                    "words": ocr_page_words(
                        image_path, pdf_path=pdf_path, page_index=page["index"]
                    ),
                }
            )
    except EngineError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    return {"jobId": body.jobId, "words": page_words}


@app.post("/export")
def export(body: ExportBody) -> FileResponse:
    job = _job_or_404(body.jobId)
    job_dir = Path(job["dir"])
    pages_dir = job_dir / "pages"
    redacted_dir = job_dir / "redacted"
    if redacted_dir.exists():
        shutil.rmtree(redacted_dir)
    redacted_dir.mkdir(parents=True)

    by_page: dict[int, list[dict]] = {}
    for box in body.boxes:
        by_page.setdefault(box.page, []).append(box.model_dump())

    image_paths: list[Path] = []
    for page in job["pages"]:
        source = pages_dir / f"{page['index']}.png"
        dest = redacted_dir / f"{page['index']}.png"
        apply_boxes(source, dest, by_page.get(page["index"], []))
        image_paths.append(dest)

    stem = Path(job["originalName"]).stem or "document"
    output_name = f"{stem}_redacted.pdf"
    output_path = job_dir / output_name
    write_pdf_from_images(image_paths, output_path)
    return FileResponse(
        output_path,
        media_type="application/pdf",
        filename=output_name,
    )


@app.post("/cleanup")
def cleanup() -> dict:
    for job_id, job in list(jobs.items()):
        shutil.rmtree(job["dir"], ignore_errors=True)
        jobs.pop(job_id, None)
    return {"ok": True}


@app.delete("/jobs/{job_id}")
def delete_job(job_id: str) -> dict:
    job = jobs.pop(job_id, None)
    if job:
        shutil.rmtree(job["dir"], ignore_errors=True)
    return {"ok": True}
