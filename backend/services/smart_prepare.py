"""Enrich provisional video clips from subtitles while preserving study progress."""

import asyncio
import re
import sqlite3
import uuid
from collections import defaultdict
from typing import Any, Dict, List, Optional

from backend.infra.job_queue import enqueue_job, update_job_progress
from backend.services.concept_partitioner import extract_deterministic_topic_title, partition_video_async
from backend.services.topic_grouper import cluster_course_topics
from backend.services.transcription import (
    chunk_caption_range,
    extract_youtube_chapters,
    fetch_youtube_captions,
    get_cached_caption_words,
)
from backend.services.user_secrets import get_user_decrypted_secrets

_FIXED_SLICE_RE = re.compile(
    r"(?:\[\d{1,2}:\d{2}(?::\d{2})?\s*[-–—]\s*\d{1,2}:\d{2}(?::\d{2})?\]|(?:[-–—]\s*|\(\s*)Part\s+\d+\)?)\s*$",
    re.IGNORECASE,
)

_PROVISIONAL_MODULE_RE = re.compile(
    r"(?:core syllabus|general|untitled|(?:part|module|unit|section|chapter)\s+\d+)",
    re.IGNORECASE,
)


def _chapter_topics(chapter: str) -> tuple[str, list[str]]:
    """Read an uploader's chapter label and optional topic list."""
    match = re.match(r"^\(([^)]+)\)\s*[-–—:]\s*(.*)$", chapter)
    if not match:
        return chapter, []
    topics = [item.strip() for item in re.split(r"[,;]", match[2]) if item.strip()]
    return match[1].strip(), topics


def is_placeholder_lesson_title(title: str) -> bool:
    return bool(_FIXED_SLICE_RE.search((title or "").strip()))


def _can_apply_semantic_ranges(db, rows, clips, captions) -> bool:
    """Adjust only untouched placeholders with a one-to-one subtitle-backed mapping."""
    if len(rows) != len(clips) or not captions or not all(
        is_placeholder_lesson_title(row["title"]) and row["status"] == "not_started" for row in rows
    ):
        return False
    if any(clip.get("partition_mode") != "semantic" for clip in clips):
        return False
    cue_times = {int(caption[field]) for caption in captions for field in ("start_sec", "end_sec")}
    if any(clip["start_sec"] not in cue_times for clip in clips[1:]):
        return False
    return all(not db.execute(
        """SELECT 1 FROM schedule_allocations WHERE lesson_id = :id
           UNION ALL SELECT 1 FROM chunks WHERE lesson_id = :id
           UNION ALL SELECT 1 FROM notes WHERE lesson_id = :id
           UNION ALL SELECT 1 FROM quizzes WHERE lesson_id = :id
           UNION ALL SELECT 1 FROM flashcards WHERE lesson_id = :id
           UNION ALL SELECT 1 FROM screenshots WHERE lesson_id = :id
           UNION ALL SELECT 1 FROM qa_threads WHERE lesson_id = :id
           LIMIT 1""", {"id": row["id"]},
    ).fetchone() for row in rows)


async def smart_prepare_course(
    db: sqlite3.Connection,
    course_id: str,
    force_repartition: bool = False,
    job_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Assign semantic titles and modules to existing clips and index their subtitles."""
    course = db.execute("SELECT owner_id FROM courses WHERE id = ?;", (course_id,)).fetchone()
    if not course:
        raise ValueError("Course not found")
    owner_id = course["owner_id"]
    secrets = get_user_decrypted_secrets(db, owner_id) if owner_id != "local" else None

    videos: Dict[tuple[str, str], List[sqlite3.Row]] = defaultdict(list)
    for row in db.execute(
        """
        SELECT l.id, l.title, l.chapter_title, l.start_sec, l.end_sec, l.video_id, l.video_url, l.status,
               s.id AS source_id, s.title AS source_title, s.source_type
        FROM lessons l JOIN sources s ON s.id = l.source_id
        WHERE l.course_id = ? AND l.video_id IS NOT NULL AND l.video_id != ''
        ORDER BY l.start_sec, l.order_index, l.id;
        """,
        (course_id,),
    ):
        videos[row["source_id"], row["video_id"]].append(row)

    targets = [
        (source_id, video_id, rows)
        for (source_id, video_id), rows in videos.items()
        if (force_repartition and rows[0]["source_type"] == "youtube_video")
        or (len(rows) > 1 and any(is_placeholder_lesson_title(row["title"]) for row in rows))
    ]
    updated_sources: set[str] = set()
    updated_topics = 0

    for index, (source_id, video_id, rows) in enumerate(targets):
        if job_id:
            progress = db.execute("SELECT status FROM jobs WHERE id = ?;", (job_id,)).fetchone()
            if not progress or progress["status"] == "cancelled":
                break
            update_job_progress(
                db, job_id, "running", 20 + 65 * index // len(targets),
                f"Reading subtitles for video {index + 1} of {len(targets)}…",
            )
        duration = max(row["end_sec"] or 0 for row in rows)
        if duration <= 0:
            continue
        captions = await fetch_youtube_captions(video_id, start_sec=0, end_sec=duration, require_timing=len(rows) > 1)
        caption_words = get_cached_caption_words(video_id) if captions else None
        chapters = [] if captions else (await asyncio.to_thread(extract_youtube_chapters, video_id))[0]
        if not captions and not chapters:
            continue

        clips = await partition_video_async(
            {
                "id": video_id, "source_id": source_id, "title": rows[0]["source_title"] or "Lecture",
                "url": rows[0]["video_url"], "duration": duration, "chapters": chapters,
            },
            transcript_data=captions, db_conn=db, user_secrets=secrets,
        )
        if not clips:
            continue

        job = db.execute("SELECT status FROM jobs WHERE id = ?;", (job_id,)).fetchone() if job_id else None
        if job and job["status"] == "cancelled":
            break
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE;")
        seen = {row["title"].casefold() for row in rows if not is_placeholder_lesson_title(row["title"])}
        chapter_rows: Dict[str, List[sqlite3.Row]] = defaultdict(list)
        for row in rows:
            chapter_rows[row["chapter_title"] or ""].append(row)

        adopt_ranges = _can_apply_semantic_ranges(db, rows, clips, captions)
        for position, row in enumerate(rows):
            start, end = row["start_sec"] or 0, row["end_sec"] or duration
            if adopt_ranges:
                matched = clips[position]
                start, end = matched["start_sec"], matched["end_sec"]
                db.execute(
                    "UPDATE lessons SET start_sec = ?, end_sec = ?, raw_duration_sec = ? WHERE id = ?;",
                    (start, end, end - start, row["id"]),
                )
            else:
                matched = max(clips, key=lambda clip: min(end, clip["end_sec"]) - max(start, clip["start_sec"]))
            local = chunk_caption_range(caption_words, start, end) if caption_words is not None else [
                caption for caption in captions or []
                if start <= int(caption.get("start_sec", 0)) < end
            ]
            chapter = row["chapter_title"] or ""
            chapter_label, source_topics = _chapter_topics(chapter)
            named_chapter = (
                bool(chapter_label)
                and not is_placeholder_lesson_title(chapter_label)
                and not _PROVISIONAL_MODULE_RE.fullmatch(chapter_label)
            )
            if is_placeholder_lesson_title(row["title"]):
                title = matched["title"]
                chapter_clips = chapter_rows[chapter]
                module = chapter_label if named_chapter else matched.get("chapter_title") or chapter_label
                if (
                    local and not named_chapter and row["source_type"] == "youtube_playlist"
                    and matched.get("partition_mode") == "deterministic"
                ):
                    # An unchaptered playlist entry belongs under its lecture title.
                    # A phrase from a wider caption window may describe a different clip.
                    module = _FIXED_SLICE_RE.sub("", row["title"]).strip() or rows[0]["source_title"]
                if matched.get("partition_mode") == "deterministic" and source_topics:
                    position = chapter_clips.index(row)
                    low = position * len(source_topics) // len(chapter_clips)
                    high = max(low + 1, (position + 1) * len(source_topics) // len(chapter_clips))
                    title = " · ".join(source_topics[low:high][:2])[:110].rstrip()
                if title.casefold() in seen and local and not source_topics:
                    title = extract_deterministic_topic_title(local, title, 1, excluded_titles=seen)
                if not is_placeholder_lesson_title(title):
                    unique = title
                    ordinal = 2
                    while unique.casefold() in seen:
                        unique = f"{title} · {ordinal}"
                        ordinal += 1
                    seen.add(unique.casefold())
                    changed = db.execute(
                        "UPDATE lessons SET title = ?, chapter_title = COALESCE(NULLIF(?, ''), chapter_title) "
                        "WHERE id = ? AND title = ?;",
                        (unique, module, row["id"], row["title"]),
                    ).rowcount
                    updated_topics += changed
                    if changed:
                        updated_sources.add(source_id)
            elif named_chapter and chapter_label != chapter:
                # A lesson may already have a title from its generated notes.
                # Keep it in the same uploader chapter as its sibling clips.
                db.execute(
                    "UPDATE lessons SET chapter_title = ? WHERE id = ? AND chapter_title = ?",
                    (chapter_label, row["id"], chapter),
                )
            if local and db.execute("SELECT 1 FROM lessons WHERE id = ?;", (row["id"],)).fetchone():
                existing = db.execute(
                    "SELECT l.transcript_type, COUNT(c.id) FROM lessons l "
                    "LEFT JOIN chunks c ON c.lesson_id = l.id WHERE l.id = ? GROUP BY l.id;",
                    (row["id"],),
                ).fetchone()
                if existing[1] and existing[0] != "structured_metadata":
                    continue
                if existing[0] == "structured_metadata":
                    db.execute("UPDATE chunks SET content = '', token_count = 0 WHERE lesson_id = ?;", (row["id"],))
                db.executemany(
                    """
                    INSERT INTO chunks (id, course_id, source_id, lesson_id, chunk_index, token_count,
                                        start_sec, end_sec, content)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    [
                        (f"chk_{uuid.uuid4().hex[:10]}", course_id, source_id, row["id"], i,
                         caption.get("token_count") or len((caption.get("content") or "").split()),
                         caption["start_sec"], min(end, caption["end_sec"]), caption.get("content") or "")
                        for i, caption in enumerate(local)
                    ],
                )
                db.execute(
                    "UPDATE lessons SET has_transcript = 1, transcript_type = 'captions', transcription_status = 'completed' WHERE id = ?;",
                    (row["id"],),
                )
        db.commit()

    playlist_count = sum(rows[0]["source_type"] == "youtube_playlist" for rows in videos.values())
    cluster_result = cluster_course_topics(db, course_id) if playlist_count > 1 else {}

    existing = db.execute(
        "SELECT id FROM jobs WHERE course_id = ? AND job_type = 'study_bundle_remaining' "
        "AND status IN ('queued', 'running') LIMIT 1;",
        (course_id,),
    ).fetchone()
    bundle_job_id = existing["id"] if existing else enqueue_job(
        db, "study_bundle_remaining", course_id=course_id, payload={"course_id": course_id}, owner_id=owner_id
    )
    return {
        "course_id": course_id,
        "repartitioned_sources": len(updated_sources),
        "new_semantic_clips": updated_topics,
        "topics_clustered": cluster_result.get("topics_created", 0),
        "background_job_id": bundle_job_id,
    }
