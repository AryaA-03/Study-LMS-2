"""Unit tests for Milestone 2 Transcription and Deduplication Service."""

import pytest
import sqlite3
from pathlib import Path

from backend.services.transcription import (
    parse_and_deduplicate_json3,
    parse_and_deduplicate_vtt,
    _group_words_into_chunks,
)
from backend.services.notes import (
    format_seconds_to_mm_ss,
    generate_no_key_structured_notes,
    save_personal_notes,
    get_or_generate_lesson_notes,
)
from backend.migrations.runner import apply_migrations
from backend.database import init_connection


def test_format_seconds_to_mm_ss():
    assert format_seconds_to_mm_ss(0) == "[00:00]"
    assert format_seconds_to_mm_ss(75) == "[01:15]"
    assert format_seconds_to_mm_ss(600) == "[10:00]"
    assert format_seconds_to_mm_ss(3665) == "[01:01:05]"


def test_parse_and_deduplicate_json3():
    mock_json3 = {
        "events": [
            {
                "tStartMs": 1000,
                "dDurationMs": 2000,
                "segs": [
                    {"utf8": "Hello", "tOffsetMs": 0},
                    {"utf8": " world", "tOffsetMs": 500},
                    {"utf8": " this", "tOffsetMs": 1000},
                    {"utf8": " is", "tOffsetMs": 1500},
                ]
            },
            {
                "tStartMs": 3000,
                "aAppend": 1,
                "segs": [{"utf8": "\n"}]
            },
            {
                "tStartMs": 3100,
                "dDurationMs": 2000,
                "segs": [
                    {"utf8": "a", "tOffsetMs": 0},
                    {"utf8": " test", "tOffsetMs": 400},
                    {"utf8": " of", "tOffsetMs": 800},
                    {"utf8": " captions", "tOffsetMs": 1200},
                ]
            }
        ]
    }

    chunks = parse_and_deduplicate_json3(mock_json3, start_sec=0, end_sec=10, target_chunk_tokens=10)
    assert len(chunks) > 0
    first_chunk = chunks[0]
    assert "Hello world this is" in first_chunk["content"]
    assert "test of captions" in first_chunk["content"]
    assert first_chunk["start_sec"] == 1
    assert first_chunk["token_count"] > 0


def test_parse_and_deduplicate_vtt_rolling():
    """Tests deduplication of rolling overlapping captions commonly returned by YouTube auto-captions."""
    mock_vtt = """WEBVTT
Kind: captions
Language: en

00:00:01.000 --> 00:00:03.000
Introduction to Theory

00:00:03.000 --> 00:00:05.500
Introduction to Theory
of Computation and Automata

00:00:05.500 --> 00:00:08.000
of Computation and Automata
Finite State Machines
"""

    chunks = parse_and_deduplicate_vtt(mock_vtt, start_sec=0, end_sec=10, target_chunk_tokens=10)
    assert len(chunks) > 0
    content = chunks[0]["content"]
    # The duplicate "Introduction to Theory" and "of Computation and Automata" lines must be deduplicated
    words = content.split()
    assert words.count("Introduction") == 1
    assert words.count("Automata") == 1


def test_generate_no_key_structured_notes():
    chunks = [
        {
            "id": "chk_001",
            "chunk_index": 0,
            "start_sec": 0,
            "end_sec": 120,
            "content": "A deterministic finite automaton consists of five tuples: states, alphabet, transition function, start state, and accept states.",
            "token_count": 25,
        },
        {
            "id": "chk_002",
            "chunk_index": 1,
            "start_sec": 120,
            "end_sec": 240,
            "content": "Transition diagrams represent state machines visually using circles for states and directed arrows for transitions.",
            "token_count": 20,
        }
    ]

    notes = generate_no_key_structured_notes("DFA Fundamentals", chunks)
    assert "# DFA Fundamentals" in notes
    assert "[00:00]" in notes
    assert "[02:00]" in notes
    assert "chk_001" not in notes
    assert "chk_002" not in notes
    assert "Timestamped Lecture Outline" in notes


@pytest.mark.asyncio
async def test_notes_persistence_and_personal_notes(tmp_path):
    db_file = tmp_path / "test_notes.db"
    apply_migrations(db_file)
    conn = init_connection(db_file)

    # Seed course and lesson
    conn.execute("INSERT INTO courses (id, title, goal_query, target_date) VALUES ('c1', 'TOC', 'TOC', '2026-12-31');")
    conn.execute("INSERT INTO lessons (id, course_id, title, raw_duration_sec, start_sec, end_sec) VALUES ('l1', 'c1', 'DFA Lesson', 300, 0, 300);")
    conn.execute(
        """
        INSERT INTO chunks (id, course_id, lesson_id, chunk_index, token_count, start_sec, end_sec, content)
        VALUES ('chk_1', 'c1', 'l1', 0, 30, 0, 150, 'States and alphabets in automata theory.');
        """
    )
    conn.commit()

    # 1. Generate notes
    notes_data = await get_or_generate_lesson_notes(conn, 'c1', 'l1', force_regenerate=False)
    assert notes_data["is_generated"] == 1
    assert "States and alphabets" in notes_data["content_markdown"]

    # 2. Save personal notes
    save_personal_notes(conn, 'c1', 'l1', "Remember: Q is finite set of states.")
    
    # 3. Retrieve notes again
    notes_retrieved = await get_or_generate_lesson_notes(conn, 'c1', 'l1', force_regenerate=False)
    assert notes_retrieved["personal_notes"] == "Remember: Q is finite set of states."

    conn.close()


@pytest.mark.asyncio
async def test_caption_429_waits_without_alternate_requests_then_reuses_full_video(monkeypatch):
    from unittest.mock import AsyncMock

    import asyncio
    import httpx

    from backend.services import transcription as captions

    now = [1000.0]
    calls = []
    native = AsyncMock()
    track = [{"ext": "json3", "url": "https://www.youtube.com/json3"},
             {"ext": "vtt", "url": "https://www.youtube.com/vtt"}]

    class CaptionMetadata:
        def __init__(self, options):
            assert options["retries"] == 0

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def extract_info(self, *_args, **_kwargs):
            return {"automatic_captions": {"en-orig": track}}

    async def request(_client, url):
        calls.append(url)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "120"})
        return httpx.Response(200, json={"events": [
            {"tStartMs": 6000, "dDurationMs": 3000, "segs": [{"utf8": "A finite automaton has states."}]}
        ]})

    monkeypatch.setattr(captions, "time", lambda: now[0])
    monkeypatch.setattr(captions.yt_dlp, "YoutubeDL", CaptionMetadata)
    monkeypatch.setattr(captions.httpx.AsyncClient, "get", request)
    monkeypatch.setattr(captions, "_download_subtitles_via_ytdlp", native)
    monkeypatch.setattr(captions, "_caption_fetch_lock", asyncio.Lock())

    assert captions._rate_limit("Thu, 01 Jan 1970 00:20:00 GMT").retry_at == 1200
    with pytest.raises(captions.CaptionRateLimited) as limited:
        await captions.fetch_youtube_captions("abc12300000", 0, 10)
    assert limited.value.retry_at == 1120
    # A fresh lock models restart. Cooldown is shared across video IDs.
    monkeypatch.setattr(captions, "_caption_fetch_lock", asyncio.Lock())
    now[0] = 1119
    with pytest.raises(captions.CaptionRateLimited, match="rate-limited"):
        await captions.fetch_youtube_captions("abc12300001")
    assert len(calls) == 1

    now[0] = 1120
    first, second = await asyncio.gather(
        captions.fetch_youtube_captions("abc12300000", 0, 10),
        captions.fetch_youtube_captions("abc12300000", 0, 10),
    )
    assert first == second and first[0]["start_sec"] == 6
    assert first[0]["content"] == "A finite automaton has states."
    assert calls == ["https://www.youtube.com/json3"] * 2
    native.assert_not_called()


def test_limited_lesson_is_queued_once_and_resumes_after_restart(
    react_app, isolate_runtime_paths, monkeypatch
):
    import asyncio
    from contextlib import closing
    from time import time
    from unittest.mock import AsyncMock

    from fastapi.testclient import TestClient

    from backend.infra import job_worker
    from backend.infra.job_queue import recover_interrupted_jobs
    from backend.services import transcription as captions

    db_path = isolate_runtime_paths["db_path"]
    apply_migrations(db_path)
    with closing(init_connection(db_path)) as conn:
        conn.execute("INSERT INTO courses (id,title,goal_query,target_date) VALUES ('c','TOC','TOC','2027-01-01')")
        conn.execute(
            "INSERT INTO lessons (id,course_id,title,video_id,raw_duration_sec,start_sec,end_sec) "
            "VALUES ('l','c','States','abc12300000',60,0,60)"
        )
        conn.commit()
    retry_at = int(time()) + 180
    fetch = AsyncMock(side_effect=captions.CaptionRateLimited(retry_at))
    monkeypatch.setattr(captions, "fetch_youtube_captions", fetch)

    client = TestClient(react_app)
    for _ in range(2):
        response = client.post("/api/lessons/l/transcribe")
        assert response.status_code == 200
        assert response.json()["retry_at"] == retry_at
    assert client.get("/api/lessons/l/status").json()["transcription_status"] == "retry_pending"
    jobs = client.get("/api/jobs?course_id=c").json()["jobs"]
    assert len(jobs) == 1 and jobs[0]["status"] == "queued"
    assert "retry scheduled" in jobs[0]["message"]
    assert job_worker._claim_next_queued_job() is None

    with closing(init_connection(db_path)) as conn:
        recover_interrupted_jobs(conn)
    scheduler_time = [retry_at]
    monkeypatch.setattr(job_worker, "time", lambda: scheduler_time[0])
    job = job_worker._claim_next_queued_job()
    assert job and job["id"] == jobs[0]["id"]
    fetch.side_effect = captions.CaptionRateLimited(retry_at + 180)
    asyncio.run(job_worker._execute_job(job))
    assert job_worker._claim_next_queued_job() is None
    deferred = client.get(f"/api/jobs/{job['id']}").json()
    assert deferred["status"] == "queued" and deferred["attempts"] == 0
    assert deferred["cursor"]["retry_at"] == retry_at + 180

    scheduler_time[0] = retry_at + 180
    job = job_worker._claim_next_queued_job()
    assert job
    fetch.side_effect = None
    fetch.return_value = [{"chunk_index": 0, "start_sec": 12, "end_sec": 21, "content": "States are finite.", "token_count": 3}]
    asyncio.run(job_worker._execute_job(job))
    assert client.get(f"/api/jobs/{job['id']}").json()["status"] == "completed"
    assert client.get("/api/lessons/l/status").json()["transcription_status"] == "completed"
    assert client.get("/api/lessons/l/chunks").json()[0]["start_sec"] == 12


@pytest.mark.asyncio
async def test_playlist_bundle_resumes_at_the_limited_lesson(isolate_runtime_paths, monkeypatch):
    from contextlib import closing
    from unittest.mock import AsyncMock

    from backend.infra import job_worker
    from backend.infra.job_queue import enqueue_job, recover_interrupted_jobs
    from backend.services import study_bundle
    from backend.services.transcription import CaptionRateLimited

    db_path = isolate_runtime_paths["db_path"]
    apply_migrations(db_path)
    with closing(init_connection(db_path)) as conn:
        conn.execute("INSERT INTO courses (id,title,goal_query,target_date) VALUES ('c','TOC','TOC','2027-01-01')")
        for idx, lesson_id in enumerate(("first", "limited", "last")):
            conn.execute(
                "INSERT INTO lessons (id,course_id,title,order_index,raw_duration_sec) VALUES (?,'c',?,?,60)",
                (lesson_id, lesson_id, idx),
            )
        job_id = enqueue_job(conn, "study_bundle_remaining", course_id="c")
    clock = [1000]
    monkeypatch.setattr(job_worker, "time", lambda: clock[0])
    bundle = AsyncMock(side_effect=[{}, CaptionRateLimited(1120), {}, {}])
    monkeypatch.setattr(study_bundle, "generate_single_concept_bundle", bundle)

    await job_worker._execute_job(job_worker._claim_next_queued_job())
    assert job_worker._claim_next_queued_job() is None
    with closing(init_connection(db_path)) as conn:
        recover_interrupted_jobs(conn)
    clock[0] = 1120
    await job_worker._execute_job(job_worker._claim_next_queued_job())
    assert [call.args[2] for call in bundle.await_args_list] == ["first", "limited", "limited", "last"]
    with closing(init_connection(db_path)) as conn:
        assert conn.execute("SELECT status FROM jobs WHERE id = ?", (job_id,)).fetchone()[0] == "completed"


@pytest.mark.asyncio
async def test_adjacent_lessons_split_cached_caption_words_before_chunking(monkeypatch):
    from unittest.mock import AsyncMock

    from backend.services import transcription as captions

    track = [
        (8.0, 12.0, "Before"),
        (9.5, 12.0, "boundary"),
        (10.0, 12.0, "New"),
        (11.5, 12.0, "topic"),
    ]
    fetch = AsyncMock(return_value=track)
    monkeypatch.setattr(captions, "_fetch_full_video_captions", fetch)
    # The previous cache shape groups both sides together without word timing.
    cache_path = captions.get_caption_cache_path("abc12300000")
    cache_path.write_text('[{"start_sec":8,"end_sec":12,"content":"Before boundary New topic"}]')

    first = await captions.fetch_youtube_captions("abc12300000", 0, 10)
    second = await captions.fetch_youtube_captions("abc12300000", 10, 15)
    assert first and second
    assert [(c["start_sec"], c["end_sec"], c["content"]) for c in first + second] == [
        (8, 10, "Before boundary"),
        (10, 12, "New topic"),
    ]
    fetch.assert_awaited_once()


def test_large_youtube_import_and_captions_resume_on_app_startup(react_app, monkeypatch, isolate_runtime_paths):
    from collections import Counter
    from contextlib import closing
    from time import monotonic, sleep
    from types import SimpleNamespace

    import httpx
    from fastapi.testclient import TestClient
    from yt_dlp.networking.exceptions import HTTPError
    from yt_dlp.utils import DownloadError

    from backend.infra import job_worker
    from backend.services import transcription, youtube

    clock = [1000.0]
    monkeypatch.setattr(transcription, "time", lambda: clock[0])
    monkeypatch.setattr(job_worker, "time", lambda: clock[0])
    monkeypatch.setattr(job_worker.job_worker, "poll_interval", 0.03)
    monkeypatch.setattr(transcription, "_CAPTION_REQUEST_SPACING", 0)
    playlist = "https://www.youtube.com/playlist?list=PLLargeFixture"
    videos = [f"fixture{i:04d}" for i in range(130)]
    long_video, limited_video = videos[0], videos[118]
    long_duration = 23460  # 6h31m
    imports = []
    caption_requests = Counter()
    caption_metadata = Counter()

    class Extractor:
        def __init__(self, opts):
            self.opts = opts

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def extract_info(self, url, download=False):
            assert not download
            if url == playlist:
                assert self.opts["ignoreerrors"] is False
                assert self.opts["extractor_retries"] == 0
                imports.append(clock[0])
                if clock[0] < 1120:
                    cause = HTTPError(SimpleNamespace(
                        status=429, reason="Too Many Requests", headers={"Retry-After": "120"}
                    ))
                    raise DownloadError("Metadata extraction stopped", exc_info=(type(cause), cause, None))
                return {
                    "id": "PLLargeFixture", "title": "Recovery practice",
                    "entries": [
                        {"id": video, "title": f"Database principle {index}", "duration": long_duration if index == 0 else 60}
                        for index, video in enumerate(videos)
                    ],
                }
            video = url.split("v=")[-1]
            assert video in videos
            caption_metadata[video] += 1
            return {"automatic_captions": {"en": [
                {"ext": "json3", "url": f"https://www.youtube.com/api/timedtext?v={video}"}
            ]}}

    async def timedtext(_client, url):
        video = url.split("v=")[-1]
        caption_requests[video] += 1
        if video == limited_video and clock[0] < 1240:
            return httpx.Response(429, headers={"Retry-After": "120"})
        times = range(0, long_duration, 8) if video == long_video else (0, 20, 40)
        return httpx.Response(200, json={"events": [
            {"tStartMs": sec * 1000, "dDurationMs": 3000, "segs": [
                {"utf8": "A database stores structured information for dependable retrieval and updates."}
            ]} for sec in times
        ]})

    monkeypatch.setattr(youtube.yt_dlp, "YoutubeDL", Extractor)
    monkeypatch.setattr(transcription.httpx.AsyncClient, "get", timedtext)

    def wait_for(client, course, predicate, seconds=35):
        deadline = monotonic() + seconds
        while monotonic() < deadline:
            jobs = client.get(f"/api/jobs?course_id={course}").json()["jobs"]
            match = next((job for job in jobs if predicate(job)), None)
            if match:
                return match
            sleep(0.04)
        raise AssertionError(jobs)

    with TestClient(react_app) as client:
        result = client.post("/api/courses", json={
            "title": "Large playlist recovery", "goal_query": "Database lessons",
            "target_date": "2027-12-31", "schedule_strategy": "fixed",
        })
        course = result.json()["id"]
        route = f"/api/courses/{course}/sources/import"
        request = {"url": playlist}
        paused = client.post(route, json=request)
        assert paused.status_code == 202
        job_id = paused.json()["job_id"]
        assert client.post(route, json=request).json()["job_id"] == job_id
        assert not client.get(f"/api/courses/{course}/lessons").json()
        assert imports == [1000]

    with TestClient(react_app) as client:
        clock[0] = 1119
        sleep(0.12)
        assert imports == [1000]
        assert client.get(f"/api/jobs/{job_id}").json()["status"] == "queued"
        clock[0] = 1120
        wait_for(client, course, lambda job: job["id"] == job_id and job["status"] == "completed")
        lessons = client.get(f"/api/courses/{course}/lessons").json()
        assert len({lesson["video_id"] for lesson in lessons}) == 130
        long_lessons = [lesson for lesson in lessons if lesson["video_id"] == long_video]
        assert len(long_lessons) > 1 and long_lessons[-1]["end_sec"] == long_duration
        assert client.get(f"/api/courses/{course}/schedule").json()["days"]
        duplicate = client.post(route, json=request)
        assert duplicate.status_code == 200 and duplicate.json()["already_imported"]
        assert imports == [1000, 1120]
        bundle = wait_for(client, course, lambda job: job["job_type"] == "study_bundle_remaining"
                          and job["status"] == "queued" and "retry scheduled" in job["message"])
        bundle_id = bundle["id"]
        assert caption_requests[limited_video] == 1
        assert client.get(f"/api/jobs/{bundle_id}").json()["cursor"]["retry_at"] == 1240

    with TestClient(react_app) as client:
        clock[0] = 1239
        sleep(0.12)
        assert caption_requests[limited_video] == 1
        clock[0] = 1240
        wait_for(client, course, lambda job: job["id"] == bundle_id and job["status"] == "completed")
        assert caption_requests[limited_video] == caption_metadata[limited_video] == 2
        assert len(caption_requests) == 130 and sum(caption_requests.values()) == 131
        assert caption_requests[long_video] == 1
        assert [lesson["id"] for lesson in client.get(f"/api/courses/{course}/lessons").json()] == [
            lesson["id"] for lesson in lessons
        ]
        with closing(init_connection(isolate_runtime_paths["db_path"])) as db:
            assert db.execute("SELECT COUNT(*) FROM sources WHERE course_id = ?", (course,)).fetchone()[0] == 1
            indexed, unique, fts = db.execute(
                "SELECT COUNT(*), COUNT(DISTINCT lesson_id), "
                "(SELECT COUNT(*) FROM chunks_fts WHERE course_id = ?) FROM chunks WHERE course_id = ?", (course, course)
            ).fetchone()
            assert indexed == fts and unique == len(lessons)
            assert not db.execute(
                "SELECT 1 FROM chunks WHERE course_id = ? GROUP BY lesson_id, chunk_index HAVING COUNT(*) > 1", (course,)
            ).fetchone()


def test_rate_limited_approval_preserves_candidate_without_a_placeholder(react_app, monkeypatch, isolate_runtime_paths):
    from contextlib import closing
    from unittest.mock import Mock
    from fastapi.testclient import TestClient
    from backend.routers import courses
    from backend.services.transcription import CaptionRateLimited

    path = isolate_runtime_paths["db_path"]
    apply_migrations(path)
    with closing(init_connection(path)) as conn:
        conn.execute("INSERT INTO courses (id,title,goal_query,target_date) VALUES ('c','TOC','TOC','2027-12-31')")
        conn.execute(
            "INSERT INTO sources (id,course_id,source_type,title,url,external_id,is_approved) "
            "VALUES ('candidate','c','youtube_video','Candidate','https://youtu.be/fixture9999','fixture9999',0)"
        )
        conn.commit()
    fetch = Mock(side_effect=CaptionRateLimited(2000000000))
    monkeypatch.setattr(courses, "extract_metadata", fetch)
    client = TestClient(react_app)
    route = "/api/courses/c/sources/approve"
    for _ in range(2):
        assert client.post(route, json={"source_ids_to_approve": ["candidate"]}).json() == []
    assert client.get("/api/courses/c/lessons").json() == []
    jobs = client.get("/api/jobs?course_id=c").json()["jobs"]
    assert len(jobs) == 1 and jobs[0]["job_type"] == "youtube_import"
    fetch.assert_called_once()
    client.post(route, json={"source_ids_to_approve": [], "source_ids_to_reject": ["candidate"]}).raise_for_status()
    assert client.get("/api/jobs/" + jobs[0]["id"]).json()["status"] == "cancelled"
