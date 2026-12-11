"""Check that supporting-reading changes invalidate saved evidence without losing study work."""

import io
from datetime import date, timedelta
from unittest.mock import patch

from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from backend.database import get_db_context
from backend.main import app
from backend.migrations.runner import apply_migrations
from backend.scheduler.engine import generate_schedule


VIDEO = "fixturevid0"
TITLE = "Introduction to Finite Automata"
READING = "Finite Automata Workshop"
PRIVATE = "Revisit the accepting-state example."
FACT = "A finite automaton has a finite set of states. The Zorvan label is the workshop name for a rejecting state."


def reading_pdf():
    writer = PdfWriter()
    page = writer.add_blank_page(width=360, height=160)
    page[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/Font"): DictionaryObject(
                {
                    NameObject("/F1"): DictionaryObject(
                        {
                            NameObject("/Type"): NameObject("/Font"),
                            NameObject("/Subtype"): NameObject("/Type1"),
                            NameObject("/BaseFont"): NameObject("/Helvetica"),
                        }
                    ),
                }
            ),
        }
    )
    stream = DecodedStreamObject()
    stream.set_data(f"BT /F1 12 Tf 10 80 Td ({FACT}) Tj ET".encode("ascii"))
    page[NameObject("/Contents")] = writer._add_object(stream)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def test_supporting_pdf_detach_and_delete_invalidate_study_evidence(isolate_runtime_paths):
    apply_migrations(isolate_runtime_paths["db_path"])
    captions = [
        {
            "start_sec": 0,
            "end_sec": 90,
            "token_count": 22,
            "content": "A deterministic automaton reads one symbol at a time. Each transition uses the current state and symbol.",
        },
        {
            "start_sec": 90,
            "end_sec": 160,
            "token_count": 19,
            "content": "The automaton accepts an input when it finishes reading in an accepting state.",
        },
    ]
    with get_db_context() as db:
        db.execute(
            "INSERT INTO courses(id,title,goal_query,target_date) VALUES('cohort',?,'Revise automata','2027-12-31')",
            (TITLE,),
        )
        db.execute(
            "INSERT INTO courses(id,title,goal_query,target_date) VALUES('other','Second course','Other','2027-12-31')"
        )
        db.execute(
            "INSERT INTO sources(id,course_id,source_type,title,is_approved) VALUES('lecture','cohort','youtube_video',?,1)",
            (TITLE,),
        )
        db.execute(
            "INSERT INTO lessons(id,course_id,source_id,video_id,title,start_sec,end_sec,raw_duration_sec,has_transcript,transcript_type) "
            "VALUES('lecture','cohort','lecture',?,?,0,695,695,1,'captions')",
            (VIDEO, TITLE),
        )
        db.executemany(
            "INSERT INTO chunks(id,course_id,source_id,lesson_id,chunk_index,start_sec,end_sec,token_count,content) VALUES(?,'cohort','lecture','lecture',?,?,?,?,?)",
            [
                (f"caption-{i}", i, row["start_sec"], min(695, row["end_sec"]), row["token_count"], row["content"])
                for i, row in enumerate(captions)
            ],
        )
        db.execute(
            "INSERT INTO notes(id,course_id,lesson_id,content_markdown,personal_notes,is_generated,generation_mode) "
            "VALUES('stable-note','cohort','lecture','Old outline',?,1,'deterministic')",
            (PRIVATE,),
        )
        db.execute(
            "INSERT INTO schedule_allocations(id,course_id,lesson_id,scheduled_date,allocated_start_sec,allocated_end_sec,effective_minutes,is_completed) "
            "VALUES('completed','cohort','lecture','2026-12-09',0,695,11.6,1)"
        )

    app_path = "/api/courses/cohort"
    note_path = "/api/lessons/lecture/notes"
    support = app_path + "/lessons/lecture/supporting-sources"
    qa = app_path + "/qa"
    flash = app_path + "/flashcards"
    cram = app_path + "/cram-sheet"
    flash_generate = flash + "/lessons/lecture/generate"

    with (
        patch("backend.infra.llm_gateway.LLMGateway.generate_text", return_value=(None, None)),
        patch("httpx.AsyncClient.send", side_effect=AssertionError("Unexpected network")),
        patch("yt_dlp.YoutubeDL", side_effect=AssertionError("Unexpected metadata")),
    ):
        client = TestClient(app)
        original = client.get(note_path).raise_for_status().json()
        pdf = reading_pdf()
        upload = (
            client.post(
                app_path + "/sources/pdf",
                files={"file": ("Workshop.pdf", pdf, "application/pdf")},
                data={"title": READING},
            )
            .raise_for_status()
            .json()
        )
        sid = upload["source_id"]
        chunk = next(iter(client.get("/api/lessons/reading_" + sid + "/chunks").raise_for_status().json()))["id"]
        link = app_path + "/source-excerpts/" + chunk
        assert client.get(link).status_code == 200
        assert client.get("/api/courses/other/source-excerpts/" + chunk).status_code == 404
        assert client.put(support, json={"source_ids": [sid]}).status_code == 200
        note = client.get(note_path).raise_for_status().json()
        assert note["id"] == original["id"] and note["personal_notes"] == PRIVATE and link in note["content_markdown"]
        ask = {"lesson_id": "lecture", "query": "Zorvan label"}
        answer = client.post(qa, json=ask).raise_for_status().json()
        assert answer["citations"] and answer["citations"][0]["source_href"] == link
        quiz = (
            client.post(app_path + "/quizzes/generate", json={"lesson_id": "lecture", "question_count": 12})
            .raise_for_status()
            .json()
        )
        assert any(q.get("source_href") == link for q in quiz["questions"])
        quiz_url = app_path + "/quizzes/" + quiz["id"]
        cards = client.post(flash_generate).raise_for_status().json()
        card = next(c for c in cards if c.get("source_href") == link)
        sheet = client.get(cram, params={"source_id": "lecture"}).raise_for_status().json()
        assert link in sheet["content_markdown"]
        assert client.put(support, json={"source_ids": []}).status_code == 200

        assert client.get(link).status_code == 200
        assert client.get(note_path + "/archive").status_code == 409
        refreshed = client.get(note_path).raise_for_status().json()
        assert (
            refreshed["id"] == original["id"]
            and refreshed["personal_notes"] == PRIVATE
            and link not in refreshed["content_markdown"]
        )
        history = next(row for row in client.get(qa).raise_for_status().json() if row["id"] == answer["id"])
        assert not history["citations"] and "sources for this answer changed" in history["answer_markdown"]
        stale = client.get(quiz_url).raise_for_status().json()
        assert stale["needs_refresh"] and not stale["questions"]
        assert client.post(quiz_url + "/submit", json={"answers": {}}).status_code == 409
        retained = next(row for row in client.get(flash).raise_for_status().json() if row["id"] == card["id"])
        assert not retained.get("source_href") and retained["back"] == card["back"]
        assert (
            link not in client.get(cram, params={"source_id": "lecture"}).raise_for_status().json()["content_markdown"]
        )
        assert client.delete(app_path + "/sources/" + sid).status_code == 200
        assert client.get(link).status_code == 404
        assert client.get(app_path + "/sources/" + sid + "/original-pdf").status_code == 404
        after_delete = client.post(qa, json=ask).raise_for_status().json()
        assert not any(c.get("source_href") == link for c in after_delete["citations"])
        assert "Zorvan" not in after_delete["answer_markdown"]
        assert (
            client.post(qa, json={**ask, "query": "Zorvan"}).raise_for_status().json()["generation_mode"]
            == "insufficient_evidence"
        )
    with get_db_context() as db:
        assert db.execute("SELECT is_completed FROM schedule_allocations WHERE id='completed'").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM chunks_fts WHERE lesson_id='lecture'").fetchone()[0] == len(captions)
        assert not db.execute("SELECT id FROM sources WHERE id=?", (sid,)).fetchone()
        assert not db.execute("SELECT id FROM chunks_fts WHERE id=?", (chunk,)).fetchone()


def test_supporting_reading_upgrade_preserves_index_and_existing_study(tmp_path, monkeypatch):
    import shutil

    from backend.migrations import runner

    legacy_migrations = tmp_path / "legacy-migrations"
    legacy_migrations.mkdir()
    current_migrations = runner.VERSIONS_DIR
    for path in sorted(current_migrations.glob("*.sql")):
        if int(path.name.split("_", 1)[0]) <= 15:
            shutil.copyfile(path, legacy_migrations / path.name)

    db_file = tmp_path / "migration-check.db"
    with monkeypatch.context() as legacy:
        legacy.setattr(runner, "VERSIONS_DIR", legacy_migrations)
        assert apply_migrations(db_file) == 15
    with get_db_context(db_file) as db:
        db.execute(
            "INSERT INTO courses(id,title,goal_query,target_date) VALUES('old','Automata','Revise','2027-12-31')"
        )
        db.execute(
            "INSERT INTO sources(id,course_id,source_type,title,is_approved) VALUES('pdf','old','pdf','Legacy PDF',1)"
        )
        db.execute(
            "INSERT INTO lessons(id,course_id,title,start_sec,end_sec,raw_duration_sec) "
            "VALUES('existing','old','Existing lesson',0,60,60)"
        )
        db.execute(
            "INSERT INTO notes(id,course_id,lesson_id,content_markdown,personal_notes) "
            "VALUES('existing-note','old','existing','Legacy outline',?)",
            (PRIVATE,),
        )
        db.execute(
            "INSERT INTO chunks(id,course_id,source_id,chunk_index,content,source_type) "
            "VALUES('old-chunk','old','pdf',0,?,'pdf')",
            (FACT,),
        )
        db.execute(
            "INSERT INTO schedule_allocations(id,course_id,lesson_id,scheduled_date,allocated_start_sec,"
            "allocated_end_sec,effective_minutes,is_completed) VALUES('old-allocation','old','existing','2026-12-09',0,60,1,1)"
        )

    later_versions = {int(path.name.split("_", 1)[0]) for path in current_migrations.glob("*.sql")} - set(range(16))
    assert {16, 17, 18, 19} <= later_versions
    assert apply_migrations(db_file) == len(later_versions)
    assert apply_migrations(db_file) == 0
    with get_db_context(db_file) as db:
        row = db.execute("SELECT lesson_id, content FROM chunks_fts WHERE id='old-chunk'").fetchone()
        assert tuple(row) == ("reading_pdf", FACT)
        assert db.execute("SELECT personal_notes FROM notes WHERE id='existing-note'").fetchone()[0] == PRIVATE
        assert db.execute("SELECT is_completed FROM schedule_allocations WHERE id='old-allocation'").fetchone()[0] == 1
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_reading_time_does_not_use_video_playback_speed():
    start = date(2026, 12, 9)
    result = generate_schedule(
        course_id="course",
        lessons=[
            {"id": "lecture", "title": "Lecture", "start_sec": 0, "end_sec": 120, "raw_duration_sec": 120},
            {
                "id": "reading",
                "title": "PDF",
                "start_sec": 0,
                "end_sec": 120,
                "raw_duration_sec": 120,
                "transcript_type": "document",
            },
        ],
        start_date=start,
        target_date=start + timedelta(days=2),
        minutes_per_day=30,
        playback_speed=2.0,
        rest_days=[],
        revision_buffer_days=0,
        schedule_strategy="fixed",
    )
    assert {row.lesson_id: row.effective_minutes for row in result["allocations"]} == {"lecture": 1.0, "reading": 2.0}
