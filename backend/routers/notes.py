"""Notes API Router."""

import logging
import re
from io import BytesIO
from tempfile import SpooledTemporaryFile
from typing import Dict, Any
from zipfile import ZIP_DEFLATED, ZipFile
from backend.deps import get_current_user, require_course_owner, require_lesson_owner
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response, StreamingResponse
import sqlite3

from backend.database import get_db
from backend.models.schemas import PersonalNotesUpdate, NoteResponse
from backend.services.notes import StudySourcesChanged, generate_no_key_structured_notes, get_or_generate_lesson_notes, save_personal_notes
from backend.services.study_evidence import YOUTUBE_VIDEO_ID, source_excerpt_link, source_excerpt_path, supporting_chunks

logger = logging.getLogger("learn_lms.api.notes")
router = APIRouter(prefix="/api/lessons", tags=["notes"], dependencies=[Depends(get_current_user)])
course_router = APIRouter(prefix="/api/courses", tags=["notes"], dependencies=[Depends(get_current_user)])


@router.get("/{lesson_id}/notes/archive", dependencies=[Depends(require_lesson_owner)])
def download_notes_archive(lesson_id: str, db: sqlite3.Connection = Depends(get_db)) -> Response:
    """Bundle saved notes and local visual evidence for use outside Study Desk."""
    notes = db.execute(
        """SELECT n.course_id, n.content_markdown, n.personal_notes,
                  n.is_generated AND n.study_source_revision != l.study_source_revision AS needs_refresh,
                  l.source_removed, l.video_id
           FROM notes n JOIN lessons l ON l.id = n.lesson_id WHERE n.lesson_id = ?""", (lesson_id,),
    ).fetchone()
    if not notes:
        raise HTTPException(status_code=404, detail="This lesson has no saved notes.")
    if notes["source_removed"]:
        raise HTTPException(status_code=409, detail="This lesson's source was removed.")
    if notes["needs_refresh"]:
        raise HTTPException(status_code=409, detail="Open Notes to refresh the lesson before downloading.")
    archive = BytesIO()
    with ZipFile(archive, "w", compression=ZIP_DEFLATED) as bundle:
        _write_lesson_archive(db, bundle, notes[0], lesson_id, notes[1] or "", notes[2] or "", video_id=notes["video_id"])
    return Response(archive.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="study-notes.zip"'})


def _write_lesson_archive(
    db: sqlite3.Connection, bundle: ZipFile, course_id: str, lesson_id: str, markdown: str, personal: str,
    prefix: str = "", *, video_id: str | None = None,
) -> None:
    linked_chunks = dict.fromkeys(re.findall(r"/source-excerpts/([A-Za-z0-9_-]{1,120})\)", markdown))
    for chunk_id in linked_chunks:
        excerpt = db.execute(
            """SELECT s.title, c.content FROM chunks c JOIN sources s ON s.id = c.source_id
               WHERE c.id = ? AND c.course_id = ? AND s.course_id = c.course_id AND s.is_approved = 1""",
            (chunk_id, course_id),
        ).fetchone()
        if excerpt:
            name = f"sources/{chunk_id}.txt"
            bundle.writestr(prefix + name, f"{excerpt[0]}\n\n{excerpt[1]}\n")
            markdown = markdown.replace(source_excerpt_path(course_id, chunk_id) + ")", name + ")")
    if personal:
        markdown += "\n\n## My Notes\n\n" + personal
    bundle.writestr(prefix + "study-notes.md", markdown)


def _export_source_outline(db: sqlite3.Connection, course_id: str, lesson: sqlite3.Row) -> str:
    chunks = [dict(row) for row in db.execute(
        """SELECT id, start_sec, content FROM chunks WHERE course_id = ? AND lesson_id = ?
           ORDER BY chunk_index, id""",
        (course_id, lesson["id"]),
    )] if lesson["transcript_type"] != "structured_metadata" else []
    if lesson["transcript_type"] == "document":
        for chunk in chunks:
            chunk["evidence_title"] = lesson["source_title"] or lesson["title"]
    chunks.extend(supporting_chunks(db, course_id, lesson["id"]))
    for chunk in chunks:
        if title := chunk.get("evidence_title"):
            chunk["evidence_reference"] = source_excerpt_link(course_id, chunk["id"], title, chunk["content"])
    if not chunks:
        return f"# {lesson['title']}\n\nNo source text was saved for this lesson."
    return generate_no_key_structured_notes(lesson["title"], chunks)


def _archive_index_label(text: str) -> str:
    return " ".join(re.sub(r"[\[\]<>\\`*_]", " ", text).split())


@course_router.get("/{course_id}/notes/archive", dependencies=[Depends(require_course_owner)])
def download_course_notes_archive(course_id: str, db: sqlite3.Connection = Depends(get_db)) -> StreamingResponse:
    """Export active lessons in course order using only saved study material."""
    course = db.execute("SELECT title FROM courses WHERE id = ?", (course_id,)).fetchone()
    if not course:
        raise HTTPException(status_code=404, detail="Course not found.")
    rows = db.execute(
        """SELECT l.id, l.title, l.chapter_title, l.start_sec, l.video_id, l.transcript_type,
                  COALESCE(s.title, '') AS source_title, n.personal_notes,
                  CASE WHEN n.is_generated = 0 OR n.study_source_revision = l.study_source_revision
                       THEN n.content_markdown END AS saved_notes
           FROM lessons l LEFT JOIN sources s ON s.id = l.source_id AND s.course_id = l.course_id
           LEFT JOIN notes n ON n.lesson_id = l.id AND n.course_id = l.course_id
           WHERE l.course_id = ? AND l.is_excluded = 0 AND l.source_removed = 0
             AND (l.source_id IS NULL OR s.is_approved = 1)
           ORDER BY l.order_index, l.id""",
        (course_id,),
    ).fetchall()
    if not rows:
        raise HTTPException(status_code=404, detail="This course has no active lessons.")

    archive = SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+b")
    try:
        index = [f"# {_archive_index_label(course[0])}", "", "Each lesson opens its offline notes and saved evidence.", ""]
        module = None
        with ZipFile(archive, "w", compression=ZIP_DEFLATED) as bundle:
            for number, lesson in enumerate(rows, 1):
                prefix = f"lessons/{number:03d}/"
                chapter = lesson["chapter_title"] or "Course lessons"
                if chapter != module:
                    index.extend((f"## {_archive_index_label(chapter)}", ""))
                    module = chapter
                has_saved = bool((lesson["saved_notes"] or "").strip())
                status = "" if has_saved else " · Source outline"
                index.append(f"- [{_archive_index_label(lesson['title'])}]({prefix}study-notes.md){status}")
                markdown = lesson["saved_notes"] if has_saved else _export_source_outline(db, course_id, lesson)
                if YOUTUBE_VIDEO_ID.fullmatch(lesson["video_id"] or ""):
                    markdown += f"\n\n[Open the video in YouTube](https://www.youtube.com/watch?v={lesson['video_id']}&t={lesson['start_sec']}s)"
                _write_lesson_archive(
                    db, bundle, course_id, lesson["id"], markdown, lesson["personal_notes"] or "", prefix,
                    video_id=lesson["video_id"],
                )
            bundle.writestr("index.md", "\n".join(index) + "\n")
        archive.seek(0)
    except BaseException:
        archive.close()
        raise

    def stream_archive():
        try:
            while block := archive.read(64 * 1024):
                yield block
        finally:
            archive.close()

    return StreamingResponse(stream_archive(), media_type="application/zip",
                             headers={"Content-Disposition": 'attachment; filename="full-course-notes.zip"'})


@router.get("/{lesson_id}/notes", response_model=NoteResponse, dependencies=[Depends(require_lesson_owner)])
async def get_lesson_notes(
    lesson_id: str,
    db: sqlite3.Connection = Depends(get_db)
):
    """Retrieves or automatically synthesizes structured notes for a lesson."""
    cur = db.cursor()
    cur.execute("SELECT course_id FROM lessons WHERE id = ?;", (lesson_id,))
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Lesson not found")

    course_id = row[0]
    try:
        notes = await get_or_generate_lesson_notes(db, course_id, lesson_id, force_regenerate=False)
    except StudySourcesChanged as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return notes


@router.post("/{lesson_id}/notes/regenerate", response_model=NoteResponse, dependencies=[Depends(require_lesson_owner)])
async def regenerate_lesson_notes(
    lesson_id: str,
    db: sqlite3.Connection = Depends(get_db)
):
    """Forces re-synthesis of structured notes for a lesson from its chunks."""
    cur = db.cursor()
    cur.execute("SELECT course_id FROM lessons WHERE id = ?;", (lesson_id,))
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Lesson not found")

    course_id = row[0]
    try:
        notes = await get_or_generate_lesson_notes(db, course_id, lesson_id, force_regenerate=True)
    except StudySourcesChanged as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return notes


@router.put("/{lesson_id}/notes/personal", dependencies=[Depends(require_lesson_owner)])
def update_personal_notes(
    lesson_id: str,
    payload: PersonalNotesUpdate,
    db: sqlite3.Connection = Depends(get_db)
) -> Dict[str, Any]:
    """Saves user personal editable notes for a lesson."""
    cur = db.cursor()
    cur.execute("SELECT course_id FROM lessons WHERE id = ?;", (lesson_id,))
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Lesson not found")

    course_id = row[0]
    saved = save_personal_notes(db, course_id, lesson_id, payload.personal_notes)
    return {"success": saved, "lesson_id": lesson_id}


@router.put("/{lesson_id}/notes", response_model=NoteResponse, dependencies=[Depends(require_lesson_owner)])
def update_full_notes(
    lesson_id: str,
    payload: Dict[str, Any],
    db: sqlite3.Connection = Depends(get_db)
):
    cur = db.cursor()
    cur.execute("SELECT course_id FROM lessons WHERE id = ?;", (lesson_id,))
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Lesson not found")

    course_id = row[0]
    content_md = payload.get("content_markdown")
    personal_md = payload.get("personal_notes")

    cur.execute("SELECT id FROM notes WHERE lesson_id = ? ORDER BY updated_at DESC LIMIT 1;", (lesson_id,))
    existing = cur.fetchone()

    if existing:
        updates: list[str] = []
        params = []
        if content_md is not None:
            updates.extend(("content_markdown = ?", "is_generated = 0"))
            params.append(content_md)
        if personal_md is not None:
            updates.append("personal_notes = ?")
            params.append(personal_md)
        if updates:
            updates.append("updated_at = CURRENT_TIMESTAMP")
            params.append(existing[0])
            cur.execute(f"UPDATE notes SET {', '.join(updates)} WHERE id = ?;", params)
            db.commit()
    else:
        import uuid
        note_id = f"note_{uuid.uuid4().hex[:12]}"
        cur.execute(
            "INSERT INTO notes (id, course_id, lesson_id, content_markdown, personal_notes, is_generated) VALUES (?, ?, ?, ?, ?, 0);",
            (note_id, course_id, lesson_id, content_md or "", personal_md or "")
        )
        db.commit()

    cur.execute("SELECT id, content_markdown, personal_notes, is_generated, updated_at, generation_mode FROM notes WHERE lesson_id = ? ORDER BY updated_at DESC LIMIT 1;", (lesson_id,))
    saved_note = cur.fetchone()
    return {
        "id": saved_note[0],
        "course_id": course_id,
        "lesson_id": lesson_id,
        "content_markdown": saved_note[1] or "",
        "personal_notes": saved_note[2] or "",
        "is_generated": saved_note[3],
        "updated_at": saved_note[4],
        "generation_mode": saved_note[5],
    }
