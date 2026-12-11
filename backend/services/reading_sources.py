"""Create study lessons for text indexed from reading sources."""

import math
import sqlite3


def create_reading_lesson(
    db: sqlite3.Connection, course_id: str, source_id: str, title: str, word_count: int,
) -> str:
    # Reading lessons participate in the existing plan, Notes, quizzes, and
    # Cram Sheet paths. The range is an estimated reading time, not a video.
    lesson_id = f"reading_{source_id}"
    seconds = max(60, math.ceil(word_count / 200 * 60))
    db.execute(
        """
        INSERT INTO lessons (
            id, course_id, source_id, title, chapter_title, start_sec, end_sec,
            raw_duration_sec, has_transcript, transcription_status,
            transcript_type, order_index
        )
        VALUES (?, ?, ?, ?, ?, 0, ?, ?, 1, 'completed', 'document',
                (SELECT COALESCE(MAX(order_index) + 1, 0) FROM lessons WHERE course_id = ?))
        """,
        (lesson_id, course_id, source_id, title, title, seconds, seconds, course_id),
    )
    return lesson_id
