"""Evidence from reading sources attached to a study topic."""

import json
import re
import sqlite3
from typing import Any
from urllib.parse import quote

from backend.infra.text_utils import fenced_code_spans


YOUTUBE_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_LOCATION = re.compile(r"^\[((?:Pages? |Slide )(\d+)(?:-(\d+))?)\]")
_SQL_OPERATION = re.compile(r"\b(?:SELECT|INSERT|DELETE|UPDATE|REPLACE|CREATE|ALTER|DROP)\b")
READING_SOURCE_TYPES = {"pdf", "web_page", "web", "url", "text", "markdown", "presentation", "image"}


def active_chunk_ids(db: sqlite3.Connection, course_id: str, chunk_ids: set[str], lesson_id: str | None = None) -> set[str]:
    if not chunk_ids:
        return set()
    return {row[0] for row in db.execute(
        """SELECT c.id FROM chunks c
           LEFT JOIN sources s ON s.id = c.source_id AND s.course_id = c.course_id
           LEFT JOIN lessons l ON l.id = c.lesson_id AND l.course_id = c.course_id
           WHERE c.course_id = ? AND c.id IN (SELECT value FROM json_each(?))
             AND (c.source_id IS NULL OR s.is_approved = 1)
             AND (c.lesson_id IS NULL OR l.is_excluded = 0)
             AND (? IS NULL OR EXISTS (
                 SELECT 1 FROM lessons target WHERE target.id = ? AND target.course_id = c.course_id AND target.is_excluded = 0
             ))
             AND (? IS NULL OR c.lesson_id = ? OR EXISTS (
                 SELECT 1 FROM lesson_supporting_sources link WHERE link.lesson_id = ? AND link.source_id = c.source_id
             ))""",
        (course_id, json.dumps(sorted(chunk_ids)), lesson_id, lesson_id, lesson_id, lesson_id, lesson_id),
    )}


def source_excerpt_path(course_id: str, chunk_id: str) -> str:
    return f"/api/courses/{quote(course_id, safe='')}/source-excerpts/{quote(chunk_id, safe='')}"


def without_reading_location(text: str) -> str:
    return _LOCATION.sub("", text, count=1).lstrip()


def reading_location_range(text: str) -> tuple[int, int] | None:
    match = _LOCATION.match(text)
    return (int(match[2]), int(match[3] or match[2])) if match else None


def reading_location_label(text: str) -> str:
    match = _LOCATION.match(text)
    return match[1] if match else ""


def reading_topic_phrase(title: str) -> str:
    focus = title.rsplit(" · ", 1)[-1]
    heading = re.split(r"\s+(?:[-–—]|\|)\s+", focus, maxsplit=1)[0]
    words = re.findall(r"[^\W_]+", heading.casefold())
    return " ".join(words) if len(words) >= 2 else ""


def contains_reading_topic(text: str, phrase: str) -> bool:
    normalized = " ".join(re.findall(r"[^\W_]+", text.casefold()))
    return bool(phrase and f" {phrase} " in f" {normalized} ")


def named_sql_operations(title: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(_SQL_OPERATION.findall(title.rsplit(" · ", 1)[-1])))


def reading_sql_operation(code: str) -> str:
    match = _SQL_OPERATION.match(code.lstrip().upper())
    return match[0] if match else ""


def _operation_example_count(content: str, operation: str) -> int:
    return sum(
        reading_sql_operation("\n".join(content[start:end].splitlines()[1:-1])) == operation
        for start, end in fenced_code_spans(content)
    )


def source_excerpt_link(course_id: str, chunk_id: str, title: str, text: str) -> str:
    location = reading_location_label(text)
    label = re.sub(r"[\[\]\\\n\r]", " ", title).strip() or "Reading source"
    if location:
        label += f" · {location}"
    return f"[{label}]({source_excerpt_path(course_id, chunk_id)})"


def suggest_reading_sources(db: sqlite3.Connection, course_id: str, lesson: sqlite3.Row) -> dict[str, str]:
    """Suggest exact topic matches in approved readings without changing the lesson's sources."""
    topic = reading_topic_phrase(lesson["title"])
    if not topic or lesson["is_excluded"] or lesson["source_removed"]:
        return {}
    sources = {
        row["id"]: row["title"] for row in db.execute(
            """SELECT s.id, s.title, s.source_type FROM sources s
               WHERE s.course_id = ? AND s.is_approved = 1 AND s.id IS NOT ?
                 AND (EXISTS (SELECT 1 FROM lessons l WHERE l.source_id = s.id AND l.course_id = s.course_id
                              AND l.is_excluded = 0 AND l.source_removed = 0)
                      OR NOT EXISTS (SELECT 1 FROM lessons l WHERE l.source_id = s.id AND l.course_id = s.course_id))
               ORDER BY s.title, s.id""", (course_id, lesson["source_id"]),
        ) if row["source_type"] in READING_SOURCE_TYPES
    }
    matches = {source_id: "Title match" for source_id, title in sources.items() if contains_reading_topic(title, topic)}
    if not sources.keys() - matches.keys():
        return matches
    for row in db.execute(
        """SELECT c.source_id, c.content FROM chunks_fts f JOIN chunks c ON c.id = f.id
           WHERE chunks_fts MATCH ? AND c.course_id = ?
             AND c.source_id IN (SELECT value FROM json_each(?))
             AND (c.lesson_id IS NULL OR EXISTS (
                 SELECT 1 FROM lessons l WHERE l.id = c.lesson_id AND l.course_id = c.course_id
                   AND l.is_excluded = 0 AND l.source_removed = 0))
           ORDER BY bm25(chunks_fts), c.chunk_index, c.id LIMIT 120""",
        (f'"{topic}"', course_id, json.dumps(sorted(sources.keys() - matches.keys()))),
    ):
        if contains_reading_topic(row["content"], topic):
            matches.setdefault(row["source_id"], "Text match")
    return matches


def _example_matching_captions(
    db: sqlite3.Connection, course_id: str, source_id: str, spoken_pairs: set[tuple[str, str]],
) -> sqlite3.Row | None:
    """Find a complete example whose opening line uses phrases heard in the lesson."""
    best = None
    shared_count = 1
    for row in db.execute(
        """SELECT * FROM chunks WHERE course_id = ? AND source_id = ? AND (content LIKE '%```%' OR content LIKE '%~~~%')
           ORDER BY chunk_index, id LIMIT 24""", (course_id, source_id),
    ):
        for start, end in fenced_code_spans(row["content"]):
            code = row["content"][start:end].splitlines()[1:-1]
            if not code:
                continue
            tokens = re.findall(r"[^\W_]+", code[0].casefold())
            common = len(set(zip(tokens, tokens[1:])) & spoken_pairs)
            if common > shared_count:
                best = row
                shared_count = common
    return best


def supporting_chunks(db: sqlite3.Connection, course_id: str, lesson_id: str) -> list[dict[str, Any]]:
    """Return a bounded set of excerpts from every attached source in course scope."""
    linked = db.execute(
        """SELECT s.id, s.title, l.title, l.chapter_title, s.source_type FROM lesson_supporting_sources link
           JOIN lessons l ON l.id = link.lesson_id AND l.course_id = ?
           JOIN sources s ON s.id = link.source_id AND s.course_id = l.course_id AND s.is_approved = 1
           WHERE link.lesson_id = ? ORDER BY s.id""", (course_id, lesson_id),
    ).fetchall()
    if not linked:
        return []
    _, _, title, chapter, _ = linked[0]
    stop = {
        "introduction", "lesson", "lecture", "chapter", "part", "topic", "course", "about", "from", "with",
        "an", "and", "for", "in", "of", "on", "or", "the", "to",
    }
    terms = dict.fromkeys(
        word.casefold()
        for word in re.findall(r"[^\W_]{2,}", f"{title} {chapter or ''}")
        if (len(word) >= 4 or (word.isupper() and word.isalpha())) and word.casefold() not in stop
    )
    expression = " OR ".join(f'"{term}"' for term in list(terms)[:8])
    topic = reading_topic_phrase(title)
    topic_query = f'"{topic}"' if topic else ""
    search_queries = tuple(dict.fromkeys(query for query in (topic_query, expression) if query))
    operations = named_sql_operations(title)
    spoken_pairs: set[tuple[str, str]] = set()
    if len(operations) < 2 and any(row[4] in {"web_page", "web", "url"} for row in linked):
        for row in db.execute(
            """SELECT c.content FROM chunks c JOIN lessons l ON l.id = c.lesson_id AND l.course_id = c.course_id
               WHERE c.course_id = ? AND c.lesson_id = ? AND l.video_id IS NOT NULL AND l.transcript_type = 'captions'
               ORDER BY c.chunk_index, c.id LIMIT 24""", (course_id, lesson_id),
        ):
            words = re.findall(r"[^\W_]+", row["content"].casefold())
            spoken_pairs.update(zip(words, words[1:]))
    results: list[dict[str, Any]] = []
    for source_id, evidence_title, _, _, source_type in linked:
        matched: dict[str, sqlite3.Row] = {}
        exact = False
        if len(operations) > 1 and source_type in {"web_page", "web", "url", "markdown"}:
            for operation in operations[:3]:
                rows = db.execute(
                    """SELECT c.* FROM chunks_fts f JOIN chunks c ON c.id = f.id
                       WHERE chunks_fts MATCH ? AND c.course_id = ? AND c.source_id = ?
                       ORDER BY bm25(chunks_fts), c.chunk_index, c.id LIMIT 8""",
                    (f'"{operation}"', course_id, source_id),
                ).fetchall()
                best = max(rows, key=lambda row: _operation_example_count(row["content"], operation), default=None)
                if best is not None and _operation_example_count(best["content"], operation):
                    matched.setdefault(best["id"], best)
        for query in search_queries:
            if len(matched) >= 3:
                break
            rows = db.execute(
                """SELECT c.* FROM chunks_fts f JOIN chunks c ON c.id = f.id
                   WHERE chunks_fts MATCH ? AND c.course_id = ? AND c.source_id = ?
                   ORDER BY bm25(chunks_fts), c.chunk_index, c.id LIMIT 3""", (query, course_id, source_id),
            ).fetchall()
            if query == topic_query and rows:
                exact = True
            for row in rows:
                matched.setdefault(row["id"], row)
            if matched and (len(matched) >= 3 or source_type not in {"web_page", "web", "url"}):
                break
        if not matched:
            rows = db.execute(
                """WITH positioned AS (
                       SELECT c.*, row_number() OVER (ORDER BY chunk_index, id) AS position,
                              count(*) OVER () AS total FROM chunks c
                       WHERE course_id = ? AND source_id = ? AND TRIM(content) != ''
                   )
                   SELECT * FROM positioned WHERE position IN (1, (total + 1) / 2, total) ORDER BY position""",
                (course_id, source_id),
            ).fetchall()
            matched = {row["id"]: row for row in rows}
        if spoken_pairs and not exact and source_type in {"web_page", "web", "url"}:
            example = _example_matching_captions(db, course_id, source_id, spoken_pairs)
            if example is not None and example["id"] not in matched:
                if len(matched) >= 3:
                    matched.pop(next(reversed(matched)))
                matched[example["id"]] = example
        results.extend({**dict(row), "evidence_title": evidence_title} for row in list(matched.values())[:3])
    return results
