"""Transcripts and Captions API Router."""

import logging
from typing import Dict, Any, List
from backend.deps import CurrentUser, get_current_user, require_lesson_owner
from fastapi import APIRouter, Depends, HTTPException
import sqlite3

from backend.database import get_db
from backend.infra.job_queue import enqueue_job
from backend.services.transcription import CaptionRateLimited, ingest_video_lesson

logger = logging.getLogger("learn_lms.api.transcripts")
router = APIRouter(prefix="/api/lessons", tags=["transcripts"], dependencies=[Depends(get_current_user)])


@router.post("/{lesson_id}/transcribe", dependencies=[Depends(require_lesson_owner)])
async def transcribe_lesson(
    lesson_id: str,
    db: sqlite3.Connection = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> Dict[str, Any]:
    """Ingest captions, or queue this lesson if YouTube asked us to wait."""
    row = db.execute("SELECT course_id FROM lessons WHERE id = ?", (lesson_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Lesson not found")
    course_id = row["course_id"]
    try:
        success, transcript_type, chunk_count = await ingest_video_lesson(db, lesson_id, course_id)
    except CaptionRateLimited as exc:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            """
            SELECT id FROM jobs
            WHERE owner_id = ? AND course_id = ? AND job_type = 'caption_lesson'
              AND status IN ('queued', 'running') AND json_extract(payload_json, '$.lesson_id') = ?
            """,
            (user.id, course_id, lesson_id),
        ).fetchone()
        if existing:
            db.commit()
        else:
            enqueue_job(db, "caption_lesson", course_id, {"lesson_id": lesson_id}, user.id, retry_at=exc.retry_at)
        return {
            "success": False, "lesson_id": lesson_id, "transcript_type": "none",
            "chunk_count": 0, "retry_at": exc.retry_at,
        }
    return {
        "success": success,
        "lesson_id": lesson_id,
        "transcript_type": transcript_type,
        "chunk_count": chunk_count,
    }


@router.get("/{lesson_id}/chunks", dependencies=[Depends(require_lesson_owner)])
def get_lesson_chunks(
    lesson_id: str,
    db: sqlite3.Connection = Depends(get_db)
) -> List[Dict[str, Any]]:
    """Retrieves all indexed transcript chunks for a lesson."""
    cur = db.cursor()
    cur.execute(
        """
        SELECT id, chunk_index, token_count, start_sec, end_sec, content
        FROM chunks
        WHERE lesson_id = ?
        ORDER BY start_sec ASC, chunk_index ASC;
        """,
        (lesson_id,)
    )
    rows = cur.fetchall()
    return [
        {
            "id": r[0],
            "chunk_index": r[1],
            "token_count": r[2],
            "start_sec": r[3],
            "end_sec": r[4],
            "content": r[5]
        }
        for r in rows
    ]


@router.get("/{lesson_id}/status", dependencies=[Depends(require_lesson_owner)])
def get_lesson_transcript_status(
    lesson_id: str,
    db: sqlite3.Connection = Depends(get_db)
) -> Dict[str, Any]:
    """Returns the current transcription and caption status for a lesson."""
    cur = db.cursor()
    cur.execute(
        """
        SELECT has_transcript, transcript_type, transcription_status
        FROM lessons
        WHERE id = ?;
        """,
        (lesson_id,)
    )
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Lesson not found")

    return {
        "lesson_id": lesson_id,
        "has_transcript": bool(row[0]),
        "transcript_type": row[1] or "",
        "transcription_status": row[2] or "pending"
    }
