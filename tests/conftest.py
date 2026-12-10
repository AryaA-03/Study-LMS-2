"""Global pytest isolation fixtures.

Guarantees that NO test can read or mutate data-dev/, data/, or data-dev/backups/.
"""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest


# Test modules import the application during collection, before fixtures can run.
_collection_data = TemporaryDirectory(prefix="study-lms-pytest-", dir="/tmp")
os.environ["DATA_DIR"] = _collection_data.name
os.environ["APP_ENV"] = "test"
os.environ["AUTH_MODE"] = "local"
os.environ["STUDY_LMS_SKIP_ENV_FILE"] = "1"


@pytest.fixture(autouse=True)
def isolate_runtime_paths(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Redirect DATA_DIR, DB_PATH, and BACKUPS_DIR to an isolated tmp_path per test."""
    test_data_dir = tmp_path / "data"
    test_backups_dir = test_data_dir / "backups"
    test_data_dir.mkdir(parents=True, exist_ok=True)
    test_backups_dir.mkdir(parents=True, exist_ok=True)
    test_db_path = test_data_dir / "app.db"

    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DATA_DIR", str(test_data_dir))
    # Prevent non-live tests from burning the developer's real .env API keys
    if not request.node.get_closest_marker("live"):
        for _k in ("GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY", "OLLAMA_BASE_URL"):
            monkeypatch.delenv(_k, raising=False)

    import backend.config as cfg
    import backend.database as db_mod
    import backend.migrations.runner as runner_mod

    if not request.node.get_closest_marker("live"):
        monkeypatch.setattr(cfg, "ENV_VARS", {}, raising=False)
    monkeypatch.setattr(cfg, "BASE_DIR", test_data_dir)
    monkeypatch.setattr(cfg, "DATA_DIR", test_data_dir, raising=False)
    monkeypatch.setattr(cfg, "DB_PATH", test_db_path, raising=False)
    monkeypatch.setattr(cfg, "BACKUPS_DIR", test_backups_dir, raising=False)
    monkeypatch.setattr(db_mod, "DB_PATH", test_db_path, raising=False)
    monkeypatch.setattr(runner_mod, "DB_PATH", test_db_path, raising=False)
    monkeypatch.setattr(runner_mod, "BACKUPS_DIR", test_backups_dir, raising=False)

    yield {
        "data_dir": test_data_dir,
        "db_path": test_db_path,
        "backups_dir": test_backups_dir,
    }


@pytest.fixture(scope="session")
def react_app():
    # Import the static asset configuration before the per-test settings overrides.
    from backend.main import app
    return app


@pytest.fixture
def react_server(react_app, isolate_runtime_paths):
    """Run the actual SPA and API on a test-owned socket and database."""
    from contextlib import closing
    import socket
    from threading import Thread
    from time import monotonic, sleep

    import uvicorn

    from backend.migrations.runner import apply_migrations

    apply_migrations(isolate_runtime_paths["db_path"])
    with closing(socket.socket()) as listener:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(react_app, log_level="error"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = monotonic() + 10
            while not server.started and thread.is_alive() and monotonic() < deadline:
                sleep(0.02)
            assert server.started
            yield f"http://127.0.0.1:{listener.getsockname()[1]}"
        finally:
            server.should_exit = True
            thread.join(timeout=6)
            assert not thread.is_alive()


@pytest.fixture
def react_page(react_server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(base_url=react_server, viewport={"width": 1440, "height": 900})
        page.set_default_timeout(6000)
        page.route("https://www.youtube.com/**", lambda route: route.abort())
        page.add_init_script("""
          window.videoActions = [];
          class Player {
            constructor(element, options) {
              this.video = options.videoId;
              const frame = document.createElement('iframe');
              frame.title = 'Test video player';
              frame.style.cssText = 'width:100%;height:100%';
              element.replaceWith(frame);
              this.frame = frame;
              setTimeout(() => options.events.onReady({target: this}), 0);
            }
            cueVideoById(options) { this.video = options.videoId; }
            setPlaybackRate(rate) { videoActions.push({rate}); }
            seekTo(sec) { videoActions.push({sec, video: this.video}); }
            playVideo() {}
            getPlayerState() { return 1; }
            getCurrentTime() { return videoActions.filter(action => action.sec != null).at(-1)?.sec || 0; }
            destroy() { this.frame.remove(); }
          }
          window.YT = {Player};
        """)
        try:
            yield page
        finally:
            browser.close()


@pytest.fixture
def react_course(react_page, isolate_runtime_paths):
    from contextlib import closing
    from datetime import timedelta

    from backend.database import init_connection
    from backend.routers.schedule import generate_course_schedule
    from backend.scheduler.engine import default_clock

    topics = [
        ("Deterministic Finite Automata", "Automata", "A deterministic finite automaton is a five-tuple containing states, an alphabet, a transition function, a start state, and accepting states."),
        ("DFA Worked Example", "Automata", "A worked transition trace shows that the input string 01 reaches an accepting state after consuming both symbols."),
        ("Context-Free Grammars", "Grammars", "A context-free grammar defines a language using terminals, variables, production rules, and a start symbol."),
        ("Pumping Lemma Exercise", "Languages", "The pumping lemma establishes that sufficiently long strings in regular languages can be split into three parts."),
        ("Turing Machines", "Computability", "A Turing machine is an abstract machine with a tape, a read-write head, a state, and a deterministic transition table."),
    ]
    exam = (default_clock() + timedelta(days=7)).isoformat()
    with closing(init_connection(isolate_runtime_paths["db_path"])) as db:
        db.execute(
            "INSERT INTO courses (id,title,goal_query,target_date,schedule_strategy,rest_days,revision_buffer_days) "
            "VALUES ('desk','Theory of Computation','Automata revision',?,'fixed','[]',0)", (exam,),
        )
        for sid, name, kind in (
            ("video", "Theory Lectures", "youtube_video"),
            ("pdf", "Automata Syllabus.pdf", "pdf"),
            ("web", "GeeksforGeeks", "web"),
        ):
            db.execute(
                "INSERT INTO sources (id,course_id,title,source_type,is_approved) VALUES (?,'desk',?,?,1)",
                (sid, name, kind),
            )
        for index, (title, chapter, text) in enumerate(topics):
            lesson_id = f"lesson-{index}"
            start = index * 600
            db.execute(
                "INSERT INTO lessons (id,course_id,source_id,title,chapter_title,video_id,video_url,start_sec,end_sec,"
                "raw_duration_sec,order_index) VALUES (?,'desk','video',?,?,'ZA-tUyM_y7s',"
                "'https://youtu.be/ZA-tUyM_y7s',?,?,600,?)", (lesson_id, title, chapter, start, start + 600, index),
            )
            db.execute(
                "INSERT INTO chunks (id,course_id,source_id,lesson_id,chunk_index,start_sec,end_sec,content) "
                "VALUES (?,'desk','video',?,0,?,?,?)", (f"evidence-{index}", lesson_id, start + 30, start + 45, text),
            )
            timestamp = f"{(start + 30) // 60:02d}:30"
            db.execute(
                "INSERT INTO notes (id,course_id,lesson_id,content_markdown,personal_notes,is_generated,generation_mode) "
                "VALUES (?,'desk',?,?,?,1,'llm')",
                (f"note-{index}", lesson_id, f"# {title}\n\n## Core idea\n\n- {text} [{timestamp}]",
                 "Review the five tuples." if index == 0 else ""),
            )
        generate_course_schedule("desk", db)
        db.commit()

    react_page.goto("/")
    from playwright.sync_api import expect
    expect(react_page.get_by_role("heading", name=topics[0][0], exact=True)).to_be_visible()
    return react_page
