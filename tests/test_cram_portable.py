"""Verify scoped Cram watch links through generation, interruption and export."""

import re

import pytest
from fastapi.testclient import TestClient

from backend.database import get_db_context
from backend.infra.llm_gateway import LLMGateway
from backend.main import app
from backend.migrations.runner import apply_migrations
from backend.services import cram_sheet_engine


VIDEO = "ZA-tUyM_y7s"
SENTENCES = [f"Review concept number {index:02d} defines the behavior of a stable measurement." for index in range(19)]


@pytest.mark.parametrize("interrupted", [False, True])
def test_single_video_cram_has_portable_scoped_watch_links_and_preserves_chunks(
    interrupted,
    isolate_runtime_paths,
    monkeypatch,
):
    apply_migrations(isolate_runtime_paths["db_path"])
    with get_db_context() as db:
        db.execute("INSERT INTO courses(id,title,goal_query,target_date) VALUES('cram','Review','Review','2027-12-31')")
        db.executemany(
            "INSERT INTO lessons(id,course_id,title,chapter_title,video_id,start_sec,end_sec,raw_duration_sec) "
            "VALUES(?,'cram',?,'Measurement',?,?,?,60)",
            [("first", "First topic", VIDEO, 0, 60), ("second", "Second topic", VIDEO, 60, 120)],
        )
        db.executemany(
            "INSERT INTO chunks(id,course_id,lesson_id,chunk_index,start_sec,end_sec,content) "
            "VALUES(?,'cram',?,?,?,?,?)",
            [
                (f"chunk-{i}", "first" if i < 10 else "second", i, 2 + i * 6, 5 + i * 6, sentence)
                for i, sentence in enumerate(SENTENCES)
            ],
        )

    calls = []

    async def controlled(_gateway, *, prompt, **_kwargs):
        if prompt.startswith("Order these verified facts"):
            calls.append("order")
            rows = re.findall(r"(?m)^\[F[0-9]+\](?= )", prompt)
            return "\n".join(rows[:1] if interrupted else rows), "controlled"
        calls.append("select")
        rows = re.findall(r"(?m)^- \[[a-f0-9]{12}\] .+$", prompt)
        assert rows
        return "\n".join(rows), "controlled"

    monkeypatch.setattr(cram_sheet_engine, "has_configured_llm", lambda _: True)
    monkeypatch.setattr(LLMGateway, "generate_text", controlled)
    with TestClient(app) as client:
        endpoint = "/api/courses/cram/cram-sheet"
        sheet = client.get(endpoint).raise_for_status().json()
        assert sheet["is_generated_by_llm"] is (not interrupted)
        assert calls == ["select", "order"]

        for i, sentence in enumerate(SENTENCES):
            sec = 2 + i * 6
            lesson = "first" if i < 10 else "second"
            assert f"{sentence} [Watch " in sheet["content_markdown"]
            assert f"#study-jump?lesson={lesson}&t={sec})" in sheet["content_markdown"]
            assert f"https://www.youtube.com/watch?v={VIDEO}&t={sec}s)" in sheet["download_markdown"]
        assert "#study-jump?" not in sheet["download_markdown"]
        archive = client.get(endpoint + "/download").raise_for_status()
        assert archive.text == sheet["download_markdown"]
        assert calls == ["select", "order"]
        if interrupted:
            monkeypatch.setattr(cram_sheet_engine, "has_configured_llm", lambda _: False)
        assert client.get(endpoint).raise_for_status().json()["cached"]
        assert calls == ["select", "order"]

    with get_db_context() as db:
        saved = db.execute("SELECT id,content FROM chunks ORDER BY chunk_index").fetchall()
        indexed = db.execute("SELECT id,content FROM chunks_fts").fetchall()
        assert [entry[1] for entry in saved] == SENTENCES
        assert sorted(map(tuple, saved)) == sorted(map(tuple, indexed))
