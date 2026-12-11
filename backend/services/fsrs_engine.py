"""FSRS Spaced Repetition Engine.

Wraps the official 'fsrs' library (FSRS v5 algorithm) to manage spaced repetition
flashcards for courses and lessons. Supports dynamic target retention scaling
based on proximity to exam date, due-card retrieval, and interval previews.
"""

import json
import uuid
import re
import datetime
from datetime import timezone, timedelta
from typing import List, Dict, Any, Optional, Tuple

import fsrs
from backend.config import LOCAL_TZ
from backend.scheduler.engine import default_clock
from backend.services.study_evidence import (
    READING_SOURCE_TYPES, active_chunk_ids, source_excerpt_path, supporting_chunks, without_reading_location,
)


def calculate_target_retention(exam_date_str: Optional[str], today: Optional[datetime.date] = None) -> float:
    """Calculates adaptive desired retention scaling higher as the exam nears."""
    if not exam_date_str:
        return 0.90
    try:
        exam_d = datetime.date.fromisoformat(exam_date_str)
        if today is None:
            today = default_clock()
        days_left = (exam_d - today).days
        if days_left <= 3:
            return 0.96
        elif days_left <= 7:
            return 0.94
        elif days_left <= 14:
            return 0.92
        else:
            return 0.90
    except Exception:
        return 0.90


def get_fsrs_scheduler(desired_retention: float = 0.90) -> fsrs.Scheduler:
    """Returns an FSRS Scheduler configured with the desired retention."""
    return fsrs.Scheduler(desired_retention=desired_retention)


def format_interval(delta: timedelta) -> str:
    """Formats a timedelta into compact human-readable interval (e.g. '1m', '10m', '1d', '24d')."""
    total_seconds = max(0, int(delta.total_seconds()))
    if total_seconds < 60:
        return f"{total_seconds}s"
    elif total_seconds < 3600:
        return f"{int(total_seconds / 60)}m"
    elif total_seconds < 86400:
        return f"{int(total_seconds / 3600)}h"
    else:
        days = round(total_seconds / 86400.0)
        return f"{max(1, int(days))}d"


def preview_intervals(
    card: fsrs.Card,
    scheduler: fsrs.Scheduler,
    now: Optional[datetime.datetime] = None
) -> Dict[int, str]:
    """Generates preview intervals for each rating button (1=Again, 2=Hard, 3=Good, 4=Easy)."""
    if now is None:
        now = datetime.datetime.now(timezone.utc)
    res = {}
    for r in [fsrs.Rating.Again, fsrs.Rating.Hard, fsrs.Rating.Good, fsrs.Rating.Easy]:
        c_res, _ = scheduler.review_card(card, r, now)
        delta = c_res.due - now
        res[r.value] = format_interval(delta)
    return res


def card_to_fsrs(card_row: Dict[str, Any]) -> fsrs.Card:
    """Reconstructs an fsrs.Card from SQLite row data or its fsrs_data_json."""
    if card_row.get("fsrs_data_json"):
        try:
            data = json.loads(card_row["fsrs_data_json"])
            return fsrs.Card.from_dict(data)
        except Exception:
            pass

    # Fallback reconstruction
    card = fsrs.Card()
    state_val = card_row.get("state", 1)
    if state_val in (1, 2, 3):
        card.state = fsrs.State(state_val)
    card.stability = card_row.get("stability")
    card.difficulty = card_row.get("difficulty")
    if card_row.get("due_date"):
        try:
            due_dt = datetime.datetime.fromisoformat(card_row["due_date"])
            if due_dt.tzinfo is None:
                due_dt = due_dt.replace(tzinfo=timezone.utc)
            card.due = due_dt
        except Exception:
            pass
    return card


def create_flashcard(
    conn,
    course_id: str,
    front: str,
    back: str,
    lesson_id: Optional[str] = None,
    chunk_id: Optional[str] = None,
    source_quote: Optional[str] = None,
    *,
    commit: bool = True,
) -> Dict[str, Any]:
    """Creates a new FSRS flashcard and stores it in SQLite."""
    card_id = f"fc_{uuid.uuid4().hex[:12]}"
    fsrs_card = fsrs.Card()
    now_utc = datetime.datetime.now(timezone.utc)
    fsrs_card.due = now_utc
    fsrs_json = json.dumps(fsrs_card.to_dict())

    conn.execute(
        """
        INSERT INTO flashcards (
            id, course_id, lesson_id, chunk_id, front, back,
            state, due_date, stability, difficulty,
            elapsed_days, scheduled_days, reps, lapses,
            fsrs_data_json, source_quote, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            card_id,
            course_id,
            lesson_id,
            chunk_id,
            front.strip(),
            back.strip(),
            fsrs_card.state.value,
            now_utc.isoformat(),
            fsrs_card.stability or 0.0,
            fsrs_card.difficulty or 0.0,
            0,
            0,
            0,
            0,
            fsrs_json,
            source_quote,
            now_utc.isoformat(),
        ),
    )
    if commit:
        conn.commit()

    scheduler = get_fsrs_scheduler()
    intervals = preview_intervals(fsrs_card, scheduler, now_utc)

    return {
        "id": card_id,
        "course_id": course_id,
        "lesson_id": lesson_id,
        "chunk_id": chunk_id,
        "front": front.strip(),
        "back": back.strip(),
        "state": fsrs_card.state.value,
        "state_name": fsrs_card.state.name,
        "due_date": now_utc.isoformat(),
        "stability": fsrs_card.stability or 0.0,
        "difficulty": fsrs_card.difficulty or 0.0,
        "reps": 0,
        "source_quote": source_quote,
        "intervals": intervals,
    }



def _safe_elapsed_days(last_review, review_time: datetime.datetime) -> int:
    if not last_review:
        return 0
    try:
        prev = last_review if isinstance(last_review, datetime.datetime) else datetime.datetime.fromisoformat(str(last_review).replace("Z", "+00:00"))
        if prev.tzinfo is None and review_time.tzinfo is not None:
            prev = prev.replace(tzinfo=review_time.tzinfo)
        elif prev.tzinfo is not None and review_time.tzinfo is None:
            prev = prev.replace(tzinfo=None)
        return max(0, (review_time - prev).days)
    except Exception:
        return 0

def review_flashcard(
    conn,
    card_id: str,
    rating: int,
    exam_date: Optional[str] = None,
    review_time: Optional[datetime.datetime] = None,
) -> Tuple[Dict[str, Any], str]:
    """Submits an FSRS rating (1=Again, 2=Hard, 3=Good, 4=Easy) and updates scheduling state."""
    cur = conn.cursor()
    cur.execute("SELECT * FROM flashcards WHERE id = ?;", (card_id,))
    row = cur.fetchone()
    if not row:
        raise ValueError(f"Flashcard {card_id} not found.")

    col_names = [d[0] for d in cur.description]
    card_row = dict(zip(col_names, row))

    if review_time is None:
        review_time = datetime.datetime.now(timezone.utc)
    elif review_time.tzinfo is None:
        review_time = review_time.replace(tzinfo=timezone.utc)

    # Adaptive retention based on exam date
    retention = calculate_target_retention(exam_date)
    scheduler = get_fsrs_scheduler(desired_retention=retention)

    fsrs_card = card_to_fsrs(card_row)
    fsrs_rating = fsrs.Rating(rating)

    card_after, review_log = scheduler.review_card(fsrs_card, fsrs_rating, review_time)

    # Next interval calculation
    delta = card_after.due - review_time
    interval_str = format_interval(delta)

    # Update counts
    reps = (card_row.get("reps") or 0) + 1
    lapses = (card_row.get("lapses") or 0) + (1 if fsrs_rating == fsrs.Rating.Again else 0)
    scheduled_days = max(0, int(delta.total_seconds() / 86400.0))

    updated_json = json.dumps(card_after.to_dict())

    conn.execute(
        """
        UPDATE flashcards
        SET state = ?,
            due_date = ?,
            stability = ?,
            difficulty = ?,
            elapsed_days = ?,
            scheduled_days = ?,
            reps = ?,
            lapses = ?,
            last_review = ?,
            fsrs_data_json = ?
        WHERE id = ?;
        """,
        (
            card_after.state.value,
            card_after.due.isoformat(),
            card_after.stability or 0.0,
            card_after.difficulty or 0.0,
            _safe_elapsed_days(card_row.get("last_review"), review_time),
            scheduled_days,
            reps,
            lapses,
            review_time.isoformat(),
            updated_json,
            card_id,
        ),
    )
    conn.commit()

    # Previews for next ratings
    intervals = preview_intervals(card_after, scheduler, review_time)

    card_data = {
        "id": card_id,
        "course_id": card_row["course_id"],
        "lesson_id": card_row.get("lesson_id"),
        "chunk_id": card_row.get("chunk_id"),
        "front": card_row["front"],
        "back": card_row["back"],
        "state": card_after.state.value,
        "state_name": card_after.state.name,
        "due_date": card_after.due.isoformat(),
        "stability": card_after.stability or 0.0,
        "difficulty": card_after.difficulty or 0.0,
        "reps": reps,
        "source_quote": card_row.get("source_quote"),
        "intervals": intervals,
    }
    return card_data, interval_str


def attach_flashcard_sources(conn, course_id: str, cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    scoped_ids: dict[str | None, set[str]] = {}
    for card in cards:
        if chunk_id := card.get("chunk_id"):
            scoped_ids.setdefault(card.get("lesson_id"), set()).add(chunk_id)
    active_by_lesson = {lesson: active_chunk_ids(conn, course_id, ids, lesson) for lesson, ids in scoped_ids.items()}
    active = set().union(*active_by_lesson.values())
    metadata = {row[0]: (row[1], row[2]) for row in conn.execute(
        "SELECT id, start_sec, source_type FROM chunks WHERE course_id = ? AND id IN (SELECT value FROM json_each(?))",
        (course_id, json.dumps(sorted(active))),
    )} if active else {}
    for card in cards:
        chunk_id = card.get("chunk_id")
        if chunk_id not in active_by_lesson.get(card.get("lesson_id"), set()) or chunk_id not in metadata:
            card["source_quote"] = None
            continue
        seconds, kind = metadata[chunk_id]
        if kind in READING_SOURCE_TYPES:
            card["source_href"] = source_excerpt_path(course_id, chunk_id)
        else:
            card["source_timestamp_sec"] = seconds
    return cards


def get_due_flashcards(
    conn,
    course_id: str,
    lesson_id: Optional[str] = None,
    as_of: Optional[datetime.datetime] = None,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    """Retrieves cards currently due for review, sorted by due date."""
    if as_of is None:
        as_of = datetime.datetime.now(timezone.utc)

    cur = conn.cursor()
    query = """
        SELECT f.* FROM flashcards f
        WHERE f.course_id = ? AND (f.due_date <= ? OR f.reps = 0)
    """
    params: List[Any] = [course_id, as_of.isoformat()]
    if lesson_id:
        query += " AND f.lesson_id = ?"
        params.append(lesson_id)
    query += " ORDER BY due_date ASC LIMIT ?"
    params.append(limit)

    cur.execute(query, params)
    rows = cur.fetchall()
    col_names = [d[0] for d in cur.description]

    scheduler = get_fsrs_scheduler()
    results = []
    for r in rows:
        row_dict = dict(zip(col_names, r))
        fsrs_card = card_to_fsrs(row_dict)
        intervals = preview_intervals(fsrs_card, scheduler, as_of)
        _rs = int(row_dict.get("state") or 0)
        state_enum = fsrs.State(_rs) if _rs in (1, 2, 3) else fsrs.State.Learning
        results.append({
            "id": row_dict["id"],
            "course_id": row_dict["course_id"],
            "lesson_id": row_dict.get("lesson_id"),
            "chunk_id": row_dict.get("chunk_id"),
            "front": row_dict["front"],
            "back": row_dict["back"],
            "state": state_enum.value,
            "state_name": state_enum.name,
            "due_date": row_dict["due_date"],
            "stability": row_dict.get("stability", 0.0),
            "difficulty": row_dict.get("difficulty", 0.0),
            "reps": row_dict.get("reps", 0),
            "source_quote": row_dict.get("source_quote"),
            "intervals": intervals,
        })
    return attach_flashcard_sources(conn, course_id, results)


def get_flashcard_counts(conn, course_id: str) -> Dict[str, int]:
    """Returns counts of total, due, new (reps=0), learning, and review cards."""
    now_iso = datetime.datetime.now(timezone.utc).isoformat()
    cur = conn.cursor()

    cur.execute("SELECT COUNT(*) FROM flashcards WHERE course_id = ?;", (course_id,))
    total = cur.fetchone()[0]

    cur.execute("SELECT COUNT(*) FROM flashcards WHERE course_id = ? AND (due_date <= ? OR reps = 0);", (course_id, now_iso))
    due = cur.fetchone()[0]

    cur.execute("SELECT COUNT(*) FROM flashcards WHERE course_id = ? AND reps = 0;", (course_id,))
    new_cards = cur.fetchone()[0]

    cur.execute("SELECT COUNT(*) FROM flashcards WHERE course_id = ? AND state = 1 AND reps > 0;", (course_id,))
    learning = cur.fetchone()[0]

    cur.execute("SELECT COUNT(*) FROM flashcards WHERE course_id = ? AND state = 2;", (course_id,))
    review = cur.fetchone()[0]

    return {
        "total": total,
        "due": due,
        "new": new_cards,
        "learning": learning,
        "review": review,
    }


def generate_concept_flashcards(
    conn,
    course_id: str,
    lesson_id: str,
    count: int = 5,
) -> List[Dict[str, Any]]:
    """Automatically generates 4-6 concise Q&A / formula flashcards per Concept Clip.
    
    Extracts key principles, definitions, or formulas from the clip's transcript chunks,
    tags each with [MM:SS] timestamp and clip reference, and inserts them into the
    FSRS spaced-repetition queue.
    """
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    cur = conn.cursor()
    cur.execute(
        "SELECT * FROM flashcards WHERE course_id = ? AND lesson_id = ? ORDER BY created_at ASC;",
        (course_id, lesson_id),
    )
    col_names = [d[0] for d in cur.description]
    existing = [dict(zip(col_names, row)) for row in cur.fetchall()]
    readings = supporting_chunks(conn, course_id, lesson_id)
    indexed_readings = {chunk["id"] for chunk in readings}
    active_readings = active_chunk_ids(conn, course_id, indexed_readings, lesson_id)
    represented = {row[0] for row in conn.execute(
        """SELECT DISTINCT c.source_id FROM flashcards f JOIN chunks c ON c.id = f.chunk_id AND c.course_id = f.course_id
           WHERE f.course_id = ? AND f.lesson_id = ?""", (course_id, lesson_id),
    )}
    lesson = conn.execute("SELECT title FROM lessons WHERE id = ? AND course_id = ?", (lesson_id, course_id)).fetchone()
    lesson_title = lesson[0] if lesson else "Concept"
    new_reading_cards = []
    for chunk in readings:
        if chunk["id"] not in active_readings or chunk["source_id"] in represented:
            continue
        sentences = re.split(r"(?<=[.!?])\s+|\n", without_reading_location(chunk["content"]))
        fact = next((line.strip() for line in sentences
                     if 25 <= len(line.strip()) <= 240 and line.rstrip().endswith((".", "!"))), None)
        if not fact:
            continue
        represented.add(chunk["source_id"])
        new_reading_cards.append({"chunk_id": chunk["id"], "front": f"What does {chunk['evidence_title']} explain about {lesson_title}?",
                                  "back": fact, "source_quote": fact})

    if len(existing) >= 4:
        scheduler = get_fsrs_scheduler()
        now_utc = datetime.datetime.now(timezone.utc)
        for card in existing:
            fsrs_card = card_to_fsrs(card)
            card["intervals"] = preview_intervals(fsrs_card, scheduler, now_utc)
            card["state_name"] = fsrs_card.state.name
        cards = existing
    else:
        cards = _generate_transcript_flashcards(conn, course_id, lesson_id, lesson_title, count, existing)

    for item in new_reading_cards:
        cards.append(create_flashcard(conn=conn, course_id=course_id, lesson_id=lesson_id, commit=False, **item))
    conn.commit()
    return attach_flashcard_sources(conn, course_id, cards)


def _generate_transcript_flashcards(conn, course_id: str, lesson_id: str, lesson_title: str, count: int,
                                    existing: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cur = conn.cursor()
    cur.execute(
        """
        SELECT id, chunk_index, start_sec, end_sec, content, source_type
        FROM chunks
        WHERE lesson_id = ? AND course_id = ?
        ORDER BY start_sec ASC;
        """,
        (lesson_id, course_id)
    )
    chunks = [
        {"id": r[0], "chunk_index": r[1], "start_sec": r[2], "end_sec": r[3],
         "content": without_reading_location(r[4] or ""), "reading": r[5] in READING_SOURCE_TYPES}
        for r in cur.fetchall()
    ]

    cards_to_create = []

    if chunks:
        for c in chunks:
            s_sec = int(c["start_sec"] or 0)
            h, rem = divmod(s_sec, 3600)
            m, s = divmod(rem, 60)
            t_str = f"[{h:02d}:{m:02d}:{s:02d}]" if h > 0 else f"[{m:02d}:{s:02d}]"
            content = c["content"].strip()
            sentences = [sent.strip() for sent in content.split(".") if len(sent.strip()) > 15]

            for sent in sentences:
                s_low = sent.lower()
                if any(kw in s_low for kw in ["is defined as", "means", "formula", "syntax", "tuple", "property", "theorem", "rule", "transition", "condition"]):
                    parts = re.split(r"\b(is defined as|means|is given by|refers to|is called|states that)\b", sent, maxsplit=1, flags=re.IGNORECASE)
                    if len(parts) >= 3:
                        term = parts[0].strip()
                        definition = parts[1].strip() + " " + parts[2].strip()
                        front = f"What is the definition or role of '{term}' in {lesson_title}?"
                        back = f"{term} {definition}"
                    else:
                        front = f"State the key rule/formula for {lesson_title}:"
                        back = sent

                    cards_to_create.append({
                        "front": front,
                        "back": back,
                        "chunk_id": c["id"],
                        "source_quote": sent if c["reading"] else f"{t_str} {sent}",
                    })
                    if len(cards_to_create) >= count:
                        break
            if len(cards_to_create) >= count:
                break

    # If fewer than 4 cards found from definitions, synthesize from remaining chunk sentences
    if len(cards_to_create) < 4 and chunks:
        for c in chunks:
            s_sec = int(c["start_sec"] or 0)
            h, rem = divmod(s_sec, 3600)
            m, s = divmod(rem, 60)
            t_str = f"[{h:02d}:{m:02d}:{s:02d}]" if h > 0 else f"[{m:02d}:{s:02d}]"
            sent = c["content"].split(".")[0].strip()
            if sent and len(sent) > 15:
                cards_to_create.append({
                    "front": (f"Explain the core principle in '{lesson_title}':" if c["reading"] else
                              f"Explain the core principle discussed at {t_str} in '{lesson_title}':"),
                    "back": sent,
                    "chunk_id": c["id"],
                    "source_quote": sent if c["reading"] else f"{t_str} {sent}",
                })
            if len(cards_to_create) >= count:
                break

    cards = existing.copy()
    saved_quotes = {(card["chunk_id"], card["source_quote"]) for card in existing}
    for item in cards_to_create:
        if len(cards) >= count:
            break
        evidence = item["chunk_id"], item["source_quote"]
        if evidence in saved_quotes:
            continue
        saved_quotes.add(evidence)
        card = create_flashcard(
            conn=conn,
            course_id=course_id,
            lesson_id=lesson_id,
            chunk_id=item["chunk_id"],
            front=item["front"],
            back=item["back"],
            source_quote=item["source_quote"],
            commit=False,
        )
        cards.append(card)

    return cards
