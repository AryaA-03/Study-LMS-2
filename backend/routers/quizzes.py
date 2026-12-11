"""Quizzes and Diagnostic Tests router."""

import json
import sqlite3
import logging
from typing import List, Dict, Any, Optional
from backend.deps import get_current_user, require_course_owner
from fastapi import APIRouter, Depends, HTTPException

from backend.database import get_db
from backend.models.schemas import (
    QuizGenerateRequest,
    QuizResponse,
    QuizQuestion,
    QuizSubmitRequest,
    QuizSubmitResponse,
)
from backend.services.quiz_engine import create_and_store_quiz, grade_and_apply_mastery
from backend.services.study_evidence import active_chunk_ids
from backend.routers.schedule import trigger_course_reflow

logger = logging.getLogger("learn_lms.quizzes_router")
router = APIRouter(prefix="/api/courses/{course_id}/quizzes", tags=["quizzes"], dependencies=[Depends(get_current_user), Depends(require_course_owner)])


def _current_questions(db: sqlite3.Connection, course_id: str, quiz: sqlite3.Row) -> list[dict[str, Any]] | None:
    if quiz["lesson_id"]:
        lesson = db.execute(
            "SELECT study_source_revision FROM lessons WHERE id = ? AND course_id = ? AND is_excluded = 0",
            (quiz["lesson_id"], course_id),
        ).fetchone()
        if not lesson or lesson[0] != quiz["study_source_revision"]:
            return None
    questions = json.loads(quiz["questions_json"])
    evidence = {q["chunk_id"] for q in questions
                if not q["chunk_id"].startswith(("syllabus_", "chk_les_", "chk_synthetic_"))}
    return None if evidence - active_chunk_ids(db, course_id, evidence) else questions


@router.post("/generate", response_model=QuizResponse)
def generate_quiz(
    course_id: str,
    req: QuizGenerateRequest,
    db: sqlite3.Connection = Depends(get_db),
):
    course = db.execute("SELECT * FROM courses WHERE id = ?;", (course_id,)).fetchone()
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")
    if req.lesson_id and not db.execute(
        "SELECT 1 FROM lessons WHERE id = ? AND course_id = ? AND is_excluded = 0",
        (req.lesson_id, course_id),
    ).fetchone():
        raise HTTPException(status_code=404, detail="Lesson not found in this course")

    try:
        quiz_data = create_and_store_quiz(
            conn=db,
            course_id=course_id,
            quiz_type=req.quiz_type,
            lesson_id=req.lesson_id,
            question_count=req.question_count,
            custom_title=req.title,
        )
    except Exception as e:
        logger.error(f"Quiz generation failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to generate quiz: {str(e)}")

    saved = db.execute("SELECT * FROM quizzes WHERE id = ? AND course_id = ?", (quiz_data["id"], course_id)).fetchone()
    if saved and _current_questions(db, course_id, saved) is None:
        raise HTTPException(status_code=409, detail="Quiz sources changed. Generate a new quiz.")
    return quiz_data


@router.get("/{quiz_id}", response_model=QuizResponse)
def get_quiz(
    course_id: str,
    quiz_id: str,
    db: sqlite3.Connection = Depends(get_db),
):
    cur = db.execute("SELECT * FROM quizzes WHERE id = ? AND course_id = ?;", (quiz_id, course_id))
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Quiz not found")

    questions = _current_questions(db, course_id, row)
    return {
        "id": row["id"],
        "course_id": row["course_id"],
        "lesson_id": row["lesson_id"],
        "quiz_type": row["quiz_type"],
        "title": row["title"],
        "questions": questions or [],
        "needs_refresh": questions is None,
        "score": row["score"],
        "passed": bool(row["passed"]),
        "time_taken_seconds": row["time_taken_seconds"] if "time_taken_seconds" in row.keys() else None,
        "created_at": row["created_at"],
    }


@router.post("/{quiz_id}/submit", response_model=QuizSubmitResponse)
def submit_quiz(
    course_id: str,
    quiz_id: str,
    req: QuizSubmitRequest,
    db: sqlite3.Connection = Depends(get_db),
):
    course = db.execute("SELECT * FROM courses WHERE id = ?;", (course_id,)).fetchone()
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")
    q_exists = db.execute("SELECT * FROM quizzes WHERE id = ? AND course_id = ?;", (quiz_id, course_id)).fetchone()
    if not q_exists:
        raise HTTPException(status_code=404, detail="Quiz not found in this course")
    def validate_sources() -> None:
        if _current_questions(db, course_id, q_exists) is None:
            raise HTTPException(status_code=409, detail="Quiz sources changed. Generate a new quiz.")

    validate_sources()
    try:
        result = grade_and_apply_mastery(
            conn=db,
            quiz_id=quiz_id,
            user_answers=req.answers,
            short_answers=req.short_answers,
            time_taken_seconds=req.time_taken_seconds,
            validate_sources=validate_sources,
        )

        schedule_updated = False
        diff_summary = None

        # Feature 2: Automated Replanning on Quiz Drops ("Plan updated — Undo" banner)
        # If any lesson was tested out (score >= 80% or diagnostic) OR score dropped < 60% (needs review)
        if result.get("tested_out_lessons") or result.get("mastery_status") == "needs_review":
            try:
                from backend.routers.schedule import replan_course_schedule
                from backend.models.schemas import ReplanRequest
                replan_res = replan_course_schedule(
                    course_id=course_id,
                    req=ReplanRequest(mode="normal"),
                    db=db,
                )
                schedule_updated = True
                diff_summary = replan_res.diff.model_dump() if hasattr(replan_res.diff, "model_dump") else replan_res.diff.dict()
                logger.info(f"[Mastery Reflow] Auto-replanned schedule with snapshot for course {course_id}.")
            except Exception as e:
                logger.warning(f"Failed to auto-replan schedule after quiz trigger: {e}")
                # Fallback to direct reflow if replan fails
                if result.get("tested_out_lessons"):
                    trigger_course_reflow(course_id, db)

        result["schedule_updated"] = schedule_updated
        result["diff_summary"] = diff_summary

        return result
    except HTTPException:
        raise
    except ValueError as ve:
        raise HTTPException(status_code=404, detail=str(ve))
    except Exception as e:
        logger.error(f"Quiz submission failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to grade quiz: {str(e)}")


@router.get("", response_model=List[QuizResponse])
def list_quizzes(
    course_id: str,
    quiz_type: Optional[str] = None,
    lesson_id: Optional[str] = None,
    db: sqlite3.Connection = Depends(get_db),
):
    query = "SELECT * FROM quizzes WHERE course_id = ?"
    params: List[Any] = [course_id]
    if quiz_type:
        query += " AND quiz_type = ?"
        params.append(quiz_type)
    if lesson_id:
        query += " AND lesson_id = ?"
        params.append(lesson_id)
    query += " ORDER BY created_at DESC LIMIT 50;"

    rows = db.execute(query, params).fetchall()
    results = []
    for r in rows:
        questions = _current_questions(db, course_id, r)
        results.append({
            "id": r["id"],
            "course_id": r["course_id"],
            "lesson_id": r["lesson_id"],
            "quiz_type": r["quiz_type"],
            "title": r["title"],
            "questions": questions or [],
            "needs_refresh": questions is None,
            "score": r["score"],
            "passed": bool(r["passed"]),
            "time_taken_seconds": r["time_taken_seconds"] if "time_taken_seconds" in r.keys() else None,
            "created_at": r["created_at"],
        })
    return results
