"""Multi-Source Management API Router (PDF & Web Ingestion)."""

import re
from html import escape
from typing import Optional
from urllib.parse import quote, urlsplit
from backend.deps import get_current_user, require_course_owner
from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile, File, Form
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field
import sqlite3

from backend.database import get_db
from backend.models.schemas import WebSourceImportRequest
from backend.services.pdf_ingest import MAX_PDF_UPLOAD_BYTES, ingest_pdf_source, stored_pdf_path
from backend.services.study_evidence import READING_SOURCE_TYPES, suggest_reading_sources
from backend.services.web_ingest import ingest_web_page

router = APIRouter(prefix="/api/courses", tags=["sources"], dependencies=[Depends(get_current_user)])


class SupportingSourcesUpdate(BaseModel):
    source_ids: list[str] = Field(max_length=12)



@router.get("/{course_id}/lessons/{lesson_id}/supporting-sources", dependencies=[Depends(require_course_owner)])
def get_supporting_sources(course_id: str, lesson_id: str, db: sqlite3.Connection = Depends(get_db)):
    lesson = db.execute(
        "SELECT title, source_id, is_excluded, source_removed FROM lessons WHERE id = ? AND course_id = ?", (lesson_id, course_id),
    ).fetchone()
    if not lesson:
        raise HTTPException(status_code=404, detail="Lesson not found.")
    return {"source_ids": _linked_reading_ids(db, course_id, lesson_id),
            "suggestions": suggest_reading_sources(db, course_id, lesson)}



def _linked_reading_ids(db: sqlite3.Connection, course_id: str, lesson_id: str) -> list[str]:
    return [row[0] for row in db.execute(
        """SELECT link.source_id FROM lesson_supporting_sources link JOIN sources s ON s.id = link.source_id
           WHERE link.lesson_id = ? AND s.course_id = ? ORDER BY link.source_id""", (lesson_id, course_id),
    )]



@router.put("/{course_id}/lessons/{lesson_id}/supporting-sources", dependencies=[Depends(require_course_owner)])
def update_supporting_sources(
    course_id: str, lesson_id: str, update: SupportingSourcesUpdate, db: sqlite3.Connection = Depends(get_db),
):
    requested = set(update.source_ids)
    with db:
        db.execute("BEGIN IMMEDIATE")
        lesson = db.execute(
            "SELECT source_id, title FROM lessons WHERE id = ? AND course_id = ? AND source_removed = 0",
            (lesson_id, course_id),
        ).fetchone()
        if not lesson:
            raise HTTPException(status_code=404, detail="Lesson not found.")
        allowed = {row[0] for row in db.execute(
            "SELECT id, source_type FROM sources WHERE course_id = ? AND is_approved = 1", (course_id,),
        ) if row[1] in READING_SOURCE_TYPES and row[0] != lesson[0]}
        if requested - allowed:
            raise HTTPException(status_code=400, detail="Choose approved reading sources from this course.")
        before = set(_linked_reading_ids(db, course_id, lesson_id))
        db.executemany("DELETE FROM lesson_supporting_sources WHERE lesson_id = ? AND source_id = ?",
                       [(lesson_id, source_id) for source_id in sorted(before - requested)])
        db.executemany("INSERT INTO lesson_supporting_sources (lesson_id, source_id) VALUES (?, ?)",
                       [(lesson_id, source_id) for source_id in sorted(requested - before)])
    return {"source_ids": sorted(requested)}



@router.get("/{course_id}/source-excerpts/{chunk_id}", dependencies=[Depends(require_course_owner)])
def read_source_excerpt(
    course_id: str, chunk_id: str, request: Request, db: sqlite3.Connection = Depends(get_db),
) -> Response:
    row = db.execute(
        """SELECT s.id, s.title, s.url, s.file_path, s.source_type, c.content
           FROM chunks c JOIN sources s ON s.id = c.source_id
           WHERE c.id = ? AND c.course_id = ? AND s.course_id = c.course_id AND s.is_approved = 1""",
        (chunk_id, course_id),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Source excerpt not found.")
    headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"}
    source_id, title, url, file_path, source_type, excerpt = row
    if "text/html" not in request.headers.get("accept", ""):
        return PlainTextResponse(f"{title}\n\n{excerpt}", headers=headers)

    original = ""
    if source_type == "pdf" and file_path:
        page = re.match(r"^\[Pages? ([1-9]\d*)(?:-\d+)?\]", excerpt)
        fragment = f"#page={page[1]}" if page else ""
        original = f"/api/courses/{quote(course_id, safe='')}/sources/{quote(source_id, safe='')}/original-pdf{fragment}"
    elif source_type in {"web", "web_page", "url", "presentation"} and url:
        try:
            parsed = urlsplit(url)
            if parsed.scheme in {"https", "http"} and parsed.hostname and not (parsed.username or parsed.password):
                original = url
        except ValueError:
            pass
    link = f'<p><a href="{escape(original, quote=True)}">Open original source</a></p>' if original else ""
    return HTMLResponse(
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<style>body{font:1rem/1.65 system-ui,sans-serif;max-width:75ch;margin:2rem auto;padding:0 1rem}'
        'pre{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit}</style>'
        f"<title>{escape(title)}</title><main><h1>{escape(title)}</h1>{link}<pre>{escape(excerpt)}</pre></main></html>",
        headers={**headers, "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'"},
    )



@router.get("/{course_id}/sources/{source_id}/original-pdf", dependencies=[Depends(require_course_owner)])
def read_original_pdf(course_id: str, source_id: str, db: sqlite3.Connection = Depends(get_db)) -> Response:
    row = db.execute(
        """SELECT file_path FROM sources
           WHERE id = ? AND course_id = ? AND source_type = 'pdf' AND is_approved = 1""",
        (source_id, course_id),
    ).fetchone()
    if not row or not row[0]:
        raise HTTPException(status_code=404, detail="Original PDF not found.")
    path = stored_pdf_path(course_id, row[0])
    if path is None:
        raise HTTPException(status_code=404, detail="Original PDF not found.")
    return FileResponse(path, media_type="application/pdf", headers={
        "Content-Disposition": "inline", "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox; default-src 'none'",
    })



@router.post("/{course_id}/sources/pdf", dependencies=[Depends(require_course_owner)])
async def upload_pdf_source(
    course_id: str,
    file: UploadFile = File(...),
    title: Optional[str] = Form(None),
    db: sqlite3.Connection = Depends(get_db)
):
    """Uploads and ingests a local PDF document into course chunks & FTS5."""
    cur = db.cursor()
    cur.execute("SELECT id FROM courses WHERE id = ?;", (course_id,))
    if not cur.fetchone():
        raise HTTPException(status_code=404, detail="Course not found")

    pdf_bytes = await file.read(MAX_PDF_UPLOAD_BYTES + 1)
    if len(pdf_bytes) > MAX_PDF_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Uploaded PDF exceeds 25 MB limit.")
    if pdf_bytes and not pdf_bytes.startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail="Uploaded file is not a valid PDF document.")
    if len(pdf_bytes) == 0:
        raise HTTPException(status_code=400, detail="Uploaded PDF file is empty")

    doc_title = title or file.filename or "Uploaded PDF Document"
    try:
        source_id, chunk_count = await ingest_pdf_source(
            db, course_id=course_id, title=doc_title, pdf_bytes=pdf_bytes,
            original_filename=file.filename or "document.pdf",
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

    return {
        "success": True,
        "source_id": source_id,
        "title": doc_title,
        "source_type": "pdf",
        "chunk_count": chunk_count
    }



@router.post("/{course_id}/sources/web", dependencies=[Depends(require_course_owner)])
async def import_web_source(
    course_id: str,
    payload: WebSourceImportRequest,
    db: sqlite3.Connection = Depends(get_db)
):
    """Imports a public article, PDF, or PowerPoint URL into the course."""
    cur = db.cursor()
    cur.execute("SELECT id FROM courses WHERE id = ?;", (course_id,))
    if not cur.fetchone():
        raise HTTPException(status_code=404, detail="Course not found")

    success, source_id, title, chunk_count = await ingest_web_page(
        db,
        course_id=course_id,
        url=payload.url,
        custom_title=payload.title
    )

    if not success:
        raise HTTPException(status_code=400, detail=title)

    source_type = db.execute(
        "SELECT source_type FROM sources WHERE id = ? AND course_id = ?", (source_id, course_id),
    ).fetchone()[0]
    return {
        "success": True,
        "source_id": source_id,
        "title": title,
        "source_type": source_type,
        "chunk_count": chunk_count
    }
