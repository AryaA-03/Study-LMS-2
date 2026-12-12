"""Exercise the React study desk against a real, isolated FastAPI server."""

from contextlib import closing
from datetime import timedelta
import json
import socket
from threading import Thread
from time import monotonic, sleep

import pytest
import uvicorn

from backend.database import init_connection
from backend.main import app
from backend.migrations.runner import apply_migrations
from backend.routers.schedule import generate_course_schedule
from backend.scheduler.engine import default_clock

playwright = pytest.importorskip("playwright.sync_api")
pytestmark = pytest.mark.e2e


@pytest.fixture
def study_desk_server(isolate_runtime_paths):
    path = isolate_runtime_paths["db_path"]
    apply_migrations(path)
    with closing(init_connection(path)) as conn:
        conn.execute(
            "INSERT INTO courses (id, title, goal_query, target_date, rest_days, schedule_strategy) "
            "VALUES ('desk', 'Computer Science', 'End-term revision', ?, '[]', 'fixed');",
            ((default_clock() + timedelta(days=10)).isoformat(),),
        )
        conn.execute(
            "INSERT INTO sources (id, course_id, source_type, title, is_approved) "
            "VALUES ('lectures', 'desk', 'youtube_playlist', 'Systems lectures', 1);"
        )
        for index, (title, module, explanation) in enumerate((
            ("Binary Search", "Algorithms", "Binary search halves a sorted interval at each comparison."),
            ("Virtual Memory", "Operating Systems", "A page table maps virtual pages to physical frames."),
        )):
            lesson_id = f"desk-{index}"
            conn.execute(
                "INSERT INTO lessons (id, course_id, source_id, title, chapter_title, video_id, "
                "start_sec, end_sec, raw_duration_sec, order_index) "
                "VALUES (?, 'desk', 'lectures', ?, ?, ?, 0, 600, 600, ?);",
                (lesson_id, title, module, f"deskvid000{index}", index),
            )
            conn.execute(
                "INSERT INTO notes (id, course_id, lesson_id, content_markdown, is_generated, generation_mode) "
                "VALUES (?, 'desk', ?, ?, 1, 'llm');",
                (f"note-{index}", lesson_id, f"# {title}\n\n## Core idea\n\n{explanation} [00:12]",),
            )
            conn.execute(
                "INSERT INTO chunks (id, course_id, source_id, lesson_id, chunk_index, token_count, start_sec, end_sec, content) "
                "VALUES (?, 'desk', 'lectures', ?, 0, 12, 12, 30, ?);",
                (f"desk-chunk-{index}", lesson_id, explanation),
            )
        generate_course_schedule("desk", conn)
        conn.commit()

    with closing(socket.socket()) as listener:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        timeout = monotonic() + 5
        while not server.started and thread.is_alive() and monotonic() < timeout:
            sleep(0.02)
        assert server.started
        try:
            yield f"http://127.0.0.1:{listener.getsockname()[1]}"
        finally:
            server.should_exit = True
            thread.join(timeout=5)


@pytest.mark.parametrize(("width", "height", "theme"), [
    (1280, 800, "light"), (1280, 800, "dark"),
    (1440, 900, "light"), (1440, 900, "dark"),
])
def test_study_desk_readability_and_layout(study_desk_server, width, height, theme):
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": width, "height": height})
        page.add_init_script(f"localStorage.setItem('study-lms-theme', '{theme}')")
        page.route("https://www.youtube.com/**", lambda route: route.abort())
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(study_desk_server)
        playwright.expect(page.get_by_role("heading", name="Binary Search")).to_be_visible()
        playwright.expect(page.get_by_text("Binary search halves", exact=False)).to_be_visible()
        assert page.locator("main .prose-study").evaluate("node => getComputedStyle(node).fontSize") == "16px"
        assert page.locator("header").bounding_box()["height"] == 56
        assert page.evaluate("document.documentElement.scrollWidth === innerWidth")

        contrasts = page.evaluate("""() => {
            const styles = getComputedStyle(document.documentElement);
            const luminance = (token) => {
                const hex = styles.getPropertyValue(token).trim().slice(1);
                const components = hex.match(/.{2}/g).map(pair => parseInt(pair, 16) / 255);
                const [r, g, b] = components.map(n => n < 0.04045 ? n / 12.92 : ((n + 0.055) / 1.055) ** 2.4);
                return 0.2126 * r + 0.7152 * g + 0.0722 * b;
            };
            return ['--bg-card', '--bg-sidebar', '--bg-canvas', '--bg-elevated'].flatMap(bg =>
                ['--fg-primary', '--fg-secondary', '--fg-muted', '--accent-text'].map(fg =>
                    (Math.max(luminance(bg), luminance(fg)) + .05) /
                    (Math.min(luminance(bg), luminance(fg)) + .05)));
        }""")
        assert min(contrasts) >= 4.5

        horizontal = page.get_by_role("separator", name="Resize video and notes")
        horizontal.focus()
        horizontal.press("ArrowDown")
        playwright.expect(horizontal).to_have_attribute("aria-valuenow", "42")
        vertical = page.get_by_role("separator", name="Resize Studio")
        before = page.locator("#pane-right-studio").bounding_box()["width"]
        box = vertical.bounding_box()
        page.mouse.move(box["x"] + 4, box["y"] + 25)
        page.mouse.down()
        page.mouse.move(box["x"] - 36, box["y"] + 25, steps=5)
        page.mouse.up()
        assert page.locator("#pane-right-studio").bounding_box()["width"] > before

        page.reload()
        playwright.expect(horizontal).to_have_attribute("aria-valuenow", "42")
        assert page.locator("#pane-right-studio").bounding_box()["width"] > before
        vertical.dblclick()
        playwright.expect(vertical).to_have_attribute("aria-valuenow", "370")

        page.locator("h1").click()
        page.keyboard.press("f")
        playwright.expect(page.locator("#pane-right-studio")).to_have_count(0)
        playwright.expect(horizontal).to_have_count(0)
        page.keyboard.press("Escape")
        playwright.expect(horizontal).to_be_visible()
        assert not errors
        browser.close()


def test_study_desk_completion_and_scoped_cram(study_desk_server, isolate_runtime_paths):
    with closing(init_connection(isolate_runtime_paths["db_path"])) as conn:
        conn.executemany(
            "INSERT INTO pyq_questions (id, course_id, question_text, marks, matched_lesson_id) VALUES (?, 'desk', ?, ?, ?)",
            [("binary", "Explain binary search.", 10, "desk-0"),
             ("memory", "Explain page tables.", 2, "desk-1")],
        )
        conn.commit()
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.route("https://www.youtube.com/**", lambda route: route.abort())
        page.goto(study_desk_server)
        page.get_by_role("button", name="Mark Complete & Continue").click()
        playwright.expect(page.get_by_role("heading", name="Virtual Memory")).to_be_visible()
        schedule = page.request.get(f"{study_desk_server}/api/courses/desk/schedule").json()
        assert any(
            allocation["lesson_id"] == "desk-0" and allocation["is_completed"]
            for day in schedule["days"] for allocation in day["allocations"]
        )
        page.get_by_role("button", name="Notes", exact=True).click()
        page.get_by_role("dialog", name="Notes", exact=True).get_by_role("button", name="Exam Cram Sheet").click()
        dialog = page.get_by_role("dialog", name="Last-Night Exam Cram Sheet")
        dialog.get_by_label("Scope").select_option("module")
        dialog.get_by_label("Module").select_option("Operating Systems")
        playwright.expect(dialog.get_by_text("A page table maps", exact=False)).to_be_visible()
        playwright.expect(dialog.get_by_text("Source-based revision sheet", exact=True)).to_be_visible()
        playwright.expect(dialog.get_by_text("Explain page tables.", exact=True)).to_be_visible()
        playwright.expect(dialog.get_by_text("Explain binary search.", exact=True)).to_have_count(0)
        assert "Binary search halves" not in dialog.inner_text()
        browser.close()


def test_study_desk_notebook_citation_and_personal_notes(study_desk_server):
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.route("https://www.youtube.com/**", lambda route: route.abort())
        page.goto(study_desk_server)
        page.get_by_role("button", name="Notebook", exact=True).click()
        page.get_by_placeholder("Ask a question...").fill("How does a page table use frames?")
        page.get_by_role("button", name="Ask", exact=True).click()
        studio = page.locator("#pane-right-studio")
        playwright.expect(studio.locator(".studio-answer").get_by_text("A page table maps", exact=False)).to_be_visible()
        studio.get_by_role("button", name="Jump to Virtual Memory at 00:12").click()
        playwright.expect(page.get_by_role("heading", name="Virtual Memory")).to_be_visible()
        page.get_by_placeholder("Ask a question...").fill("Zygomorphic pollinator antennae?")
        page.get_by_role("button", name="Ask", exact=True).click()
        playwright.expect(studio.get_by_text("Insufficient source evidence", exact=True)).to_be_visible()
        page.get_by_role("button", name="My Notes", exact=True).click()
        page.get_by_role("textbox", name="Personal notes").fill("Review translation before the exam.")
        page.get_by_role("button", name="Save", exact=True).click()
        playwright.expect(page.get_by_text("Saved personal notes")).to_be_visible()
        assert page.request.get(f"{study_desk_server}/api/lessons/desk-1/notes").json()["personal_notes"] == (
            "Review translation before the exam."
        )
        browser.close()


def test_study_desk_generated_flashcard_jumps_to_its_own_lesson(study_desk_server):
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.route("https://www.youtube.com/**", lambda route: route.abort())
        page.add_init_script("""
            window.flashcardSeeks = [];
            window.YT = {Player: class {
              constructor(el, options) {
                this.video = options.videoId;
                setTimeout(() => options.events.onReady({target: this}), 0);
              }
              getPlayerState() { return 2; }
              setPlaybackRate() {}
              seekTo(seconds) { flashcardSeeks.push([this.video, seconds]); }
              playVideo() {}
              destroy() {}
            }};
        """)
        page.goto(study_desk_server)
        rail = page.locator("aside")
        rail.get_by_role("button", name="Topics", exact=True).click()
        rail.get_by_text("Virtual Memory", exact=True).first.click()
        page.get_by_role("button", name="Flashcards", exact=True).click()
        studio = page.locator("#pane-right-studio")
        studio.get_by_role("button", name="Auto-Gen", exact=True).click()
        studio.get_by_role("button", name="Show Answer", exact=True).click()
        playwright.expect(studio.get_by_text("A page table maps virtual pages to physical frames", exact=False)).to_be_visible()

        rail.get_by_text("Binary Search", exact=True).first.click()
        playwright.expect(page.get_by_role("heading", name="Binary Search", exact=True)).to_be_visible()
        studio.get_by_role("button", name="Due Now", exact=True).click()
        studio.get_by_role("button", name="Source ▶ 00:12", exact=True).click()
        playwright.expect(page.get_by_role("heading", name="Virtual Memory", exact=True)).to_be_visible()
        page.wait_for_function("() => flashcardSeeks.some(([id, seconds]) => id === 'deskvid0001' && seconds === 12)")
        browser.close()


def test_study_desk_cram_background_events(study_desk_server):
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.route("https://www.youtube.com/**", lambda route: route.abort())
        page.goto(study_desk_server)
        page.get_by_role("button", name="Notes", exact=True).click()
        page.get_by_role("dialog", name="Notes", exact=True).get_by_role("button", name="Exam Cram Sheet").click()
        dialog = page.get_by_role("dialog", name="Last-Night Exam Cram Sheet")
        with page.expect_response(lambda response: "/events" in response.url and response.status == 200):
            dialog.get_by_role("button", name="Synthesize Full Syllabus").click()
        playwright.expect(page.get_by_text("Full-syllabus Cram Sheet ready!", exact=True)).to_be_visible()
        playwright.expect(dialog.get_by_text("Rapid Recall Sheet", exact=False)).to_be_visible()
        browser.close()


def test_collapsed_days_and_explicit_topic_boundary(study_desk_server, isolate_runtime_paths):
    with closing(init_connection(isolate_runtime_paths["db_path"])) as conn:
        conn.execute(
            "UPDATE lessons SET video_id = 'deskvid0000', start_sec = 600, end_sec = 1200 WHERE id = 'desk-1'"
        )
        conn.execute(
            "UPDATE schedule_allocations SET allocated_start_sec = 600, allocated_end_sec = 1200 "
            "WHERE lesson_id = 'desk-1'"
        )
        conn.commit()

    with playwright.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.route("https://www.youtube.com/**", lambda route: route.abort())
        page.add_init_script("""
            window.playerEvents = [];
            window.playerState = 2;
            window.playerTime = 0;
            window.YT = {Player: class {
              constructor(el, options) {
                this.id = options.videoId;
                playerEvents.push({created: this.id, start: options.playerVars.start});
                setTimeout(() => options.events.onReady({target: this}), 0);
              }
              getPlayerState() { return playerState; }
              getCurrentTime() { return playerTime; }
              setPlaybackRate() {}
              seekTo(time) { playerTime = time; playerEvents.push({seek: time, video: this.id}); }
              playVideo() { playerState = 1; playerEvents.push({play: this.id}); }
              pauseVideo() { playerState = 2; playerEvents.push({pause: this.id}); }
              destroy() {}
            }};
        """)
        def wait_for_event(event, video, seconds=None):
            deadline = monotonic() + 5
            while monotonic() < deadline:
                events = page.evaluate("window.playerEvents")
                if any(
                    row.get(event) == video if seconds is None
                    else row.get(event) == seconds and row.get("video") == video
                    for row in events
                ):
                    return
                page.wait_for_timeout(40)
            raise AssertionError(events)

        page.goto(study_desk_server)
        playwright.expect(page.get_by_role("heading", name="Binary Search")).to_be_visible()
        expanded = page.locator(".study-day").count()
        schedule = page.request.get(f"{study_desk_server}/api/courses/desk/schedule").json()
        assert len(schedule["days"]) > expanded == 1
        day = schedule["days"][0]
        label = day.get("day_label") or "Day 1"
        minutes = round(sum(item["effective_minutes"] for item in day["allocations"]))
        playwright.expect(page.locator(".study-day").first.get_by_role("button").first).to_contain_text(f"{minutes}m")
        page.get_by_title("Toggle Lesson Syllabus Rail").click()
        playwright.expect(page.get_by_role("button", name="D1", exact=True)).to_have_attribute(
            "title", f"{label} ({minutes}m)"
        )
        assert not page.get_by_role("button", name="D2", exact=True).count()
        page.get_by_title("Expand Syllabus Rail").click()
        assert not page.evaluate("playerEvents.some(event => event.play)")
        page.get_by_role("button", name="Topics", exact=True).click()
        page.locator("aside").get_by_text("Binary Search", exact=True).click()
        wait_for_event("play", "deskvid0000")
        page.evaluate("playerTime = 600")
        next_topic = page.get_by_role("button", name="Next topic", exact=True)
        playwright.expect(next_topic).to_be_visible()
        assert page.evaluate("playerEvents.some(event => event.pause === 'deskvid0000')")
        assert not page.evaluate("playerEvents.some(event => event.seek === 600)")
        next_topic.click()
        playwright.expect(page.get_by_role("heading", name="Virtual Memory")).to_be_visible()
        wait_for_event("seek", "deskvid0000", seconds=600)
        events = page.evaluate("window.playerEvents")
        assert {"created": "deskvid0000", "start": 600} in events
        assert events[-1] == {"play": "deskvid0000"}
        browser.close()


def test_notes_destination_keeps_topic_sources_and_plan_in_rail(study_desk_server, isolate_runtime_paths):
    with closing(init_connection(isolate_runtime_paths["db_path"])) as conn:
        conn.execute("UPDATE lessons SET chapter_title='Algorithms' WHERE id='desk-1'")
        conn.execute(
            "UPDATE notes SET content_markdown=?, personal_notes='Private reminder' WHERE lesson_id='desk-1'",
            ("# Page Table Definition\n\nA page table translates a virtual page to a physical frame. [00:12]",),
        )
        conn.execute(
            "INSERT INTO lessons (id,course_id,source_id,title,chapter_title,video_id,raw_duration_sec,order_index) "
            "VALUES ('desk-missing','desk','lectures','Cache Practice','Review','deskvid0002',600,2)"
        )
        conn.execute(
            "INSERT INTO chunks (id,course_id,lesson_id,chunk_index,start_sec,end_sec,content) "
            "VALUES ('desk-evidence','desk','desk-missing',0,24,35,'A cache keeps frequently used pages nearby.')"
        )
        conn.commit()

    with playwright.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.route("https://www.youtube.com/**", lambda route: route.abort())
        page.goto(study_desk_server)
        playwright.expect(page.get_by_role("heading", name="Binary Search")).to_be_visible()
        page.locator("aside").get_by_role("button", name="Plan", exact=True).click()
        playwright.expect(page.get_by_role("button", name="Edit Course & Timings")).to_be_visible()
        page.keyboard.press("Escape")
        page.get_by_title("Toggle Lesson Syllabus Rail").click()
        page.locator("aside").get_by_role("button", name="Plan", exact=True).click()
        playwright.expect(page.get_by_role("button", name="Edit Course & Timings")).to_be_visible()
        page.keyboard.press("Escape")
        page.get_by_title("Expand Syllabus Rail").click()

        entry = page.get_by_role("button", name="Notes", exact=True)
        entry.click()
        view = page.get_by_role("dialog", name="Notes", exact=True)
        playwright.expect(view.get_by_role("heading", name="Algorithms", exact=True)).to_have_count(1)
        playwright.expect(view.get_by_role("heading", name="Core idea", exact=True)).to_be_visible()
        playwright.expect(view.get_by_text("Binary search halves", exact=False)).to_be_visible()
        playwright.expect(view.get_by_role("heading", name="Page Table Definition")).to_be_visible()
        playwright.expect(view.get_by_text("A page table translates", exact=False)).to_be_visible()
        playwright.expect(view.get_by_text("Private reminder", exact=False)).to_have_count(0)
        playwright.expect(view.get_by_text("Source excerpts", exact=True)).to_have_count(0)

        view.get_by_role("button", name="Full Notes", exact=True).click()
        playwright.expect(view.get_by_role("heading", name="Algorithms", exact=True)).to_have_count(1)
        playwright.expect(view.get_by_role("heading", name="Page Table Definition")).to_be_visible()
        playwright.expect(view.get_by_text("No saved Study Notes yet.", exact=True)).to_be_visible()
        playwright.expect(view.get_by_text("Source excerpts", exact=True)).to_be_visible()
        playwright.expect(view.get_by_text("A cache keeps frequently used pages nearby.")).to_be_visible()
        playwright.expect(view.get_by_role("button", name="Jump to Cache Practice at 00:24")).to_be_visible()
        table_note = view.locator("article").filter(has_text="A page table translates")
        table_note.get_by_role("button", name="▶ 00:12", exact=True).click()
        playwright.expect(view).to_be_hidden()
        playwright.expect(page.get_by_role("heading", name="Virtual Memory")).to_be_visible()

        entry.click()
        playwright.expect(view.get_by_label("Topic")).to_have_value("desk-0")
        view.get_by_role("button", name="Exam Cram Sheet").click()
        playwright.expect(page.get_by_role("dialog", name="Last-Night Exam Cram Sheet")).to_be_visible()
        with closing(init_connection(isolate_runtime_paths["db_path"])) as conn:
            assert conn.execute("SELECT COUNT(*) FROM notes WHERE lesson_id='desk-missing'").fetchone()[0] == 0
        browser.close()


def test_stalled_youtube_seek_offers_exact_timestamp_and_fresh_manual_retry(study_desk_server):
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.clock.install()
        page.add_init_script("""
            window.playerStarts = [];
            window.YT = {Player: class {
              constructor(el, options) {
                playerStarts.push(options.playerVars.start);
                setTimeout(() => options.events.onReady({target: this}), 0);
              }
              getPlayerState() { return 3; }
              setPlaybackRate() {}
              seekTo() {}
              playVideo() {}
              pauseVideo() {}
              destroy() {}
            }};
        """)
        page.goto(study_desk_server)
        page.locator("main .prose-study").get_by_role("button", name="▶ 00:12", exact=True).first.click()
        page.clock.fast_forward(12500)
        status = page.get_by_text("YouTube playback did not start here", exact=True)
        playwright.expect(status).to_be_visible()
        link = page.get_by_role("link", name="Open on YouTube at this time")
        playwright.expect(link).to_have_attribute("href", "https://www.youtube.com/watch?v=deskvid0000&t=12s")
        playwright.expect(page.get_by_role("heading", name="Binary Search", exact=True)).to_be_visible()
        assert page.evaluate("playerStarts") == [0]

        page.get_by_role("button", name="Retry in Study Desk").click()
        playwright.expect(status).to_be_hidden()
        assert page.evaluate("playerStarts") == [0, 12]
        page.clock.fast_forward(12500)
        playwright.expect(status).to_be_visible()
        assert page.evaluate("playerStarts") == [0, 12]
        browser.close()


def test_notes_reject_wrong_dbms_passage_and_missing_course_qualification(
    study_desk_server, isolate_runtime_paths, monkeypatch,
):
    from unittest.mock import AsyncMock

    from backend.infra.llm_gateway import LLMGateway

    earlier = "Data becomes information when analyzed and placed in context."
    table_quote = "टेक्स्ट फॉर्मेट में है और जो टू डायमेंशन टेबल्स में स्टोर्ड है"
    access_quote = "एक्सेस इलेक्ट्रॉनिकली फ्रॉम अ कंप्यूटर सिस्टम"
    later = "हम यहां पर जो ज्यादातर स्टडी करेंगे वो डाटा " + table_quote + "। " + access_quote + "।"
    with closing(init_connection(isolate_runtime_paths["db_path"])) as conn:
        conn.execute("UPDATE notes SET personal_notes = 'Keep my reminder' WHERE lesson_id = 'desk-0'")
        conn.execute(
            "UPDATE chunks SET start_sec = 203, end_sec = 309, content = ? WHERE id = 'desk-chunk-0'",
            (earlier,),
        )
        conn.execute(
            "INSERT INTO chunks (id,course_id,lesson_id,chunk_index,start_sec,end_sec,content) "
            "VALUES ('later-dbms','desk','desk-0',1,309,427,?)",
            (later,),
        )
        conn.commit()

    from backend.services.notes import _note_cues

    wrong_lesson = next(iter(_note_cues(
        [{"id": "desk-chunk-1", "start_sec": 12, "content": "An operating system serves a different lesson."}],
        "desk|Virtual Memory",
    )))
    call = 0

    async def transport(prompt, **_kwargs):
        nonlocal call
        import re

        ids = {body: cue for cue, body in re.findall(r"(?m)^(s[a-f0-9]{12}): (.+)$", prompt)}
        earlier_id = ids[earlier]
        qualified_id = next(value for body, value in ids.items() if table_quote in body)
        access_id = next(value for body, value in ids.items() if access_quote in body)
        cases = [
            {"style": "prose", "cues": [earlier_id], "claim": "Access the database electronically. [03:23]"},
            {"style": "prose", "cues": [qualified_id], "claim": "Databases generally store data in two-dimensional tables."},
            {"style": "prose", "cues": [wrong_lesson]},
            {"style": "prose", "cues": [qualified_id, access_id]},
        ]
        result = cases[call]
        call += 1
        return json.dumps({"blocks": [result]}), "controlled"

    monkeypatch.setattr(LLMGateway, "generate_text", AsyncMock(side_effect=transport))
    route = f"{study_desk_server}/api/lessons/desk-0/notes/regenerate"
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.route("https://www.youtube.com/**", lambda request: request.abort())
        page.add_init_script("""
            window.noteSeeks = [];
            window.YT = {Player: class {
              constructor(el, options) { setTimeout(() => options.events.onReady({target: this}), 0); }
              getPlayerState() { return 2; }
              setPlaybackRate() {}
              seekTo(seconds) { noteSeeks.push(seconds); }
              playVideo() {}
              destroy() {}
            }};
        """)
        page.goto(study_desk_server)
        playwright.expect(page.get_by_role("heading", name="Binary Search", exact=True)).to_be_visible()
        for _ in range(3):
            response = page.request.post(route).json()
            assert response["generation_mode"] == "deterministic"
            assert "did not pass the source check" in response["content_markdown"]
            assert "generally store" not in response["content_markdown"]
            assert response["personal_notes"] == "Keep my reminder"

        notes = page.get_by_role("button", name="Notes", exact=True)
        notes.click()
        dialog = page.get_by_role("dialog", name="Notes", exact=True)
        playwright.expect(dialog.get_by_text("Source excerpts", exact=True)).to_be_visible()
        dialog.get_by_role("button", name="Full Notes", exact=True).click()
        playwright.expect(dialog.get_by_role("button", name="Jump to Binary Search at 05:09")).to_be_visible()
        page.keyboard.press("Escape")

        response = page.request.post(route).json()
        assert response["generation_mode"] == "llm"
        assert response["id"] == "note-0"
        assert response["personal_notes"] == "Keep my reminder"
        assert "[03:23]" not in response["content_markdown"]
        assert response["content_markdown"].count("[05:09]") == 2
        notes.click()
        playwright.expect(dialog.get_by_role("heading", name="Binary Search", exact=True)).to_have_count(1)
        playwright.expect(dialog.get_by_text("AI-selected transcript excerpts", exact=True)).to_be_visible()
        playwright.expect(dialog.get_by_text("यहां पर जो ज्यादातर स्टडी करेंगे", exact=False)).to_be_visible()
        playwright.expect(dialog.get_by_role("button", name="▶ 05:09")).to_have_count(2)
        dialog.get_by_role("button", name="Full Notes", exact=True).click()
        playwright.expect(dialog.get_by_role("heading", name="Binary Search", exact=True)).to_have_count(1)
        playwright.expect(dialog.get_by_role("button", name="▶ 05:09")).to_have_count(2)
        dialog.get_by_role("button", name="▶ 05:09").last.click()
        playwright.expect(dialog).to_be_hidden()
        assert page.evaluate("noteSeeks.at(-1)") == 309
        browser.close()


def test_goal_import_waits_and_resumes_without_retry_click(react_server, monkeypatch):
    from unittest.mock import AsyncMock
    from backend.infra import job_worker
    from backend.routers import courses
    from backend.services import transcription

    now = [1000.0]
    attempts = []
    monkeypatch.setattr(job_worker, "time", lambda: now[0])
    monkeypatch.setattr(job_worker.job_worker, "poll_interval", 0.05)
    monkeypatch.setattr(transcription, "fetch_youtube_captions", AsyncMock(return_value=[]))

    def metadata(*_args, **_kwargs):
        attempts.append(now[0])
        if now[0] < 1120:
            raise transcription.CaptionRateLimited(1120)
        return {"id": "fixture9999", "title": "Source after cooldown", "duration": 60}

    monkeypatch.setattr(courses, "extract_metadata", metadata)
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.route("https://www.youtube.com/**", lambda request: request.abort())
        page.goto(react_server)
        page.get_by_role("button", name="Create Your First Study Goal").click()
        dialog = page.get_by_role("dialog", name="Create New Study Goal")
        dialog.get_by_label("Course / Exam Title").fill("Retry demonstration")
        dialog.get_by_label("Target Exam Date").fill("2027-12-31")
        dialog.locator('input[placeholder^="https://youtube.com/playlist"]').fill("https://youtu.be/fixture9999")
        dialog.get_by_role("button", name="Create & Build Schedule").click()
        playwright.expect(dialog).to_be_hidden()
        playwright.expect(page.get_by_text("YouTube import paused · retry scheduled", exact=True)).to_be_visible()
        now[0] = 1119
        page.wait_for_timeout(180)
        assert attempts == [1000]
        now[0] = 1120
        playwright.expect(page.get_by_role("heading", name="Source after cooldown", exact=True)).to_be_visible(timeout=10000)
        assert attempts == [1000, 1120]
        course = page.get_by_label("Study course").input_value()
        assert len(page.request.get(f"{react_server}/api/courses/{course}/sources").json()) == 1
        assert len(page.request.get(f"{react_server}/api/courses/{course}/lessons").json()) == 1
        browser.close()


@pytest.mark.parametrize(("width", "height", "theme"), [(1280, 800, "light"), (1440, 900, "dark")])
def test_youtube_link_is_available_before_timeout_and_follows_citations(
    study_desk_server, isolate_runtime_paths, width, height, theme
):
    with closing(init_connection(isolate_runtime_paths["db_path"])) as conn:
        conn.execute("UPDATE lessons SET start_sec=90, raw_duration_sec=510 WHERE id='desk-0'")
        conn.execute("UPDATE schedule_allocations SET allocated_start_sec=90 WHERE lesson_id='desk-0'")
        conn.execute("UPDATE notes SET content_markdown=replace(content_markdown,'00:12','01:32') WHERE lesson_id='desk-0'")
        conn.execute("UPDATE chunks SET start_sec=92, end_sec=110 WHERE lesson_id='desk-0'")
        conn.execute("UPDATE lessons SET video_id=NULL WHERE id='desk-1'")
        conn.commit()

    start_url = "https://www.youtube.com/watch?v=deskvid0000&t=90s"
    seek_url = "https://www.youtube.com/watch?v=deskvid0000&t=92s"
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(viewport={"width": width, "height": height})
        opened = []

        def intercept_watch(route):
            opened.append(route.request.url)
            route.fulfill(body="Intercepted public watch link")

        context.route("https://www.youtube.com/watch?*", intercept_watch)
        page = context.new_page()
        page.clock.install()
        page.add_init_script(f"localStorage.setItem('study-lms-theme', '{theme}')")
        page.add_init_script("""
            window.videoSeeks = [];
            window.YT = {Player: class {
                constructor(el, options) {
                    setTimeout(() => options.events.onReady({target: this}), 0);
                }
                getPlayerState() { return 3; }
                setPlaybackRate() {}
                seekTo(seconds) { videoSeeks.push(seconds); }
                playVideo() {}
                pauseVideo() {}
                destroy() {}
            }};
        """)
        page.goto(study_desk_server)
        page.get_by_role("button", name="Binary Search", exact=True).click()
        watch = page.get_by_role("link", name="Open on YouTube", exact=True)
        status = page.get_by_text("YouTube playback did not start here", exact=True)
        playwright.expect(watch).to_be_visible()
        playwright.expect(watch).to_have_attribute("href", start_url)
        assert watch.evaluate("el => el.tabIndex") == 0
        assert watch.evaluate("el => getComputedStyle(el).fontSize") == "12px"
        assert watch.evaluate("""el => {
            const lum = css => css.match(/[0-9.]+/g).slice(0, 3).map(value => {
                const channel = Number(value) / 255;
                return channel < .04045 ? channel / 12.92 : ((channel + .055) / 1.055) ** 2.4;
            }).reduce((sum, channel, i) => sum + channel * [.2126, .7152, .0722][i], 0);
            const fg = lum(getComputedStyle(el).color);
            const bg = lum(getComputedStyle(el.closest('.study-video')).backgroundColor);
            return (Math.max(fg, bg) + .05) / (Math.min(fg, bg) + .05);
        }""") >= 4.5
        assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
        assert page.evaluate("document.documentElement.classList.contains('dark')") == (theme == "dark")
        assert opened == []

        page.locator("main .prose-study").get_by_role("button", name="▶ 01:32", exact=True).first.click()
        playwright.expect(watch).to_have_attribute("href", seek_url)
        page.wait_for_function("videoSeeks.includes(92)")
        playwright.expect(status).to_have_count(0)
        assert opened == []
        watch.focus()
        page.keyboard.press("Shift+Tab")
        page.keyboard.press("Tab")
        playwright.expect(watch).to_be_focused()
        assert watch.evaluate("el => el.matches(':focus-visible')")
        with context.expect_page() as popup:
            watch.press("Enter")
        external = popup.value
        external.wait_for_url(seek_url)
        assert opened == [seek_url]
        external.close()

        page.clock.fast_forward(12500)
        playwright.expect(status).to_be_visible()
        playwright.expect(watch).to_have_count(0)
        playwright.expect(page.get_by_role("link", name="Open on YouTube at this time")).to_have_attribute("href", seek_url)

        page.get_by_role("button", name="Virtual Memory", exact=True).click()
        playwright.expect(page.get_by_role("heading", name="Virtual Memory", exact=True).first).to_be_visible()
        playwright.expect(page.get_by_role("link", name="Open on YouTube", exact=False)).to_have_count(0)
        assert opened == [seek_url]
        browser.close()


def test_completed_plan_does_not_suggest_a_completed_lesson_after_mastery(study_desk_server, isolate_runtime_paths):
    with closing(init_connection(isolate_runtime_paths["db_path"])) as conn:
        conn.execute("UPDATE lessons SET is_tested_out=1 WHERE id='desk-0'")
        conn.execute("DELETE FROM schedule_allocations WHERE lesson_id='desk-0'")
        conn.execute("UPDATE schedule_allocations SET is_completed=1 WHERE lesson_id='desk-1'")
        conn.commit()

    with playwright.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.route("https://www.youtube.com/**", lambda route: route.abort())
        page.goto(study_desk_server)
        playwright.expect(page.get_by_role("heading", name="Binary Search", exact=True).first).to_be_visible()
        playwright.expect(page.locator("header").get_by_text("100% Completed")).to_be_visible()
        footer = page.locator("footer.study-momentum")
        playwright.expect(footer.get_by_text("Study plan complete", exact=True)).to_be_visible()
        playwright.expect(footer.get_by_text("Up next", exact=True)).to_have_count(0)
        playwright.expect(footer.get_by_role("button", name="Continue", exact=True)).to_have_count(0)
        browser.close()


def test_completed_last_lesson_can_resume_an_unfinished_plan(study_desk_server, isolate_runtime_paths):
    with closing(init_connection(isolate_runtime_paths["db_path"])) as conn:
        conn.execute("UPDATE schedule_allocations SET is_completed=1 WHERE lesson_id='desk-1'")
        conn.commit()

    def allocation_state(page):
        schedule = page.request.get(f"{study_desk_server}/api/courses/desk/schedule").json()
        return [
            (item["id"], item["lesson_id"], day["date"], item["is_completed"])
            for day in schedule["days"]
            for item in day["allocations"]
        ]

    with playwright.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.route("https://www.youtube.com/**", lambda route: route.abort())
        page.goto(study_desk_server)
        rail = page.locator("aside").first
        footer = page.locator("footer.study-momentum")

        def select_completed_last_lesson():
            rail.get_by_role("button", name="Virtual Memory", exact=True).click()
            playwright.expect(page.get_by_role("heading", name="Virtual Memory", exact=True)).to_be_visible()

        before = allocation_state(page)
        assert [(lesson, done) for _, lesson, _, done in before] == [("desk-0", False), ("desk-1", True)]
        for _ in range(2):
            select_completed_last_lesson()
            playwright.expect(page.locator("header").get_by_text("50% Completed")).to_be_visible()
            playwright.expect(footer.get_by_text("Study plan complete", exact=True)).to_have_count(0)
            playwright.expect(footer.get_by_text("Session complete", exact=True)).to_be_visible()
            playwright.expect(footer.get_by_role("button", name="Resume study plan")).to_be_visible()
            assert allocation_state(page) == before
            page.reload()

        select_completed_last_lesson()
        footer.get_by_role("button", name="Resume study plan").click()
        playwright.expect(page.get_by_role("heading", name="Binary Search", exact=True)).to_be_visible()
        playwright.expect(page.locator("header").get_by_text("50% Completed")).to_be_visible()
        assert allocation_state(page) == before
        footer.get_by_role("button", name="Mark Complete", exact=True).click()
        playwright.expect(page.locator("header").get_by_text("100% Completed")).to_be_visible()
        playwright.expect(footer.get_by_text("Study plan complete", exact=True)).to_be_visible()
        select_completed_last_lesson()
        playwright.expect(footer.get_by_text("Study plan complete", exact=True)).to_be_visible()
        page.reload()
        select_completed_last_lesson()
        playwright.expect(footer.get_by_text("Study plan complete", exact=True)).to_be_visible()
        playwright.expect(footer.get_by_role("button", name="Resume study plan")).to_have_count(0)
        assert allocation_state(page) == [(alloc, lesson, when, True) for alloc, lesson, when, _ in before]
        browser.close()


def test_player_keeps_the_same_position_across_focus_and_video_visibility(study_desk_server, isolate_runtime_paths):
    with closing(init_connection(isolate_runtime_paths["db_path"])) as conn:
        conn.execute("UPDATE lessons SET end_sec=900, raw_duration_sec=900 WHERE id='desk-0'")
        conn.execute("UPDATE schedule_allocations SET allocated_end_sec=750, split_count=2 WHERE lesson_id='desk-0'")
        conn.execute(
            "INSERT INTO schedule_allocations (id,course_id,lesson_id,scheduled_date,split_index,split_count,"
            "allocated_start_sec,allocated_end_sec,effective_minutes) "
            "SELECT 'later-binary',course_id,lesson_id,scheduled_date,1,2,750,900,2.5 "
            "FROM schedule_allocations WHERE lesson_id='desk-0'"
        )
        conn.execute(
            "UPDATE lessons SET video_id='deskvid0000', start_sec=900, end_sec=1500 WHERE id='desk-1'"
        )
        conn.execute(
            "UPDATE schedule_allocations SET allocated_start_sec=900, allocated_end_sec=1500 WHERE lesson_id='desk-1'"
        )
        conn.execute(
            "UPDATE notes SET content_markdown='Sorted intervals [10:20]. Further comparisons [11:00].' "
            "WHERE lesson_id='desk-0'"
        )
        conn.commit()

    with playwright.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.route("https://www.youtube.com/**", lambda route: route.abort())
        page.clock.install()
        page.add_init_script("""
            window.players = [];
            window.commands = [];
            window.YT = {Player: class {
                constructor(_, options) {
                    this.time = options.playerVars.start;
                    this.state = 2;
                    this.start = this.time;
                    this.end = options.playerVars.end;
                    players.push(this);
                    setTimeout(() => options.events.onReady({target: this}), 0);
                }
                getPlayerState() { return this.state; }
                getCurrentTime() { return this.time; }
                setPlaybackRate() {}
                seekTo(seconds) { this.time = seconds; commands.push(['seek', seconds]); }
                playVideo() { this.state = 1; commands.push(['play', this.time]); }
                pauseVideo() { this.state = 2; commands.push(['pause', this.time]); }
                destroy() { this.destroyed = true; }
            }};
        """)
        page.goto(study_desk_server)
        page.get_by_role("button", name="▶ 10:20", exact=True).click()
        page.wait_for_function("commands.some(([action, sec]) => action === 'play' && sec === 620)")
        page.evaluate("players.at(-1).time = 640")
        page.clock.fast_forward(500)
        page.get_by_title("Toggle Focus Reader Mode (F)").click()
        playwright.expect(page.get_by_role("link", name="Open on YouTube", exact=True)).to_be_hidden()
        page.wait_for_function("players.at(-1).state === 2")
        page.get_by_title("Toggle Focus Reader Mode (F)").click()
        playwright.expect(page.get_by_role("link", name="Open on YouTube", exact=True)).to_be_visible()
        page.clock.fast_forward(500)
        assert page.evaluate("players.at(-1).time") == 640
        assert page.evaluate("players.at(-1).state") == 1

        page.evaluate("players.at(-1).time = 650; players.at(-1).state = 2")
        page.clock.fast_forward(500)
        page.get_by_role("button", name="Hide Video", exact=True).click()
        playwright.expect(page.get_by_role("link", name="Open on YouTube", exact=True)).to_be_hidden()
        page.get_by_role("button", name="Show Video", exact=True).click()
        playwright.expect(page.get_by_role("link", name="Open on YouTube", exact=True)).to_be_visible()
        page.clock.fast_forward(500)
        assert page.evaluate("players.at(-1).time") == 650
        assert page.evaluate("players.at(-1).state") == 2

        page.evaluate("players.at(-1).state = 1")
        page.get_by_role("button", name="Hide Video", exact=True).click()
        page.evaluate("commands.length = 0")
        page.get_by_role("button", name="▶ 11:00", exact=True).click()
        page.wait_for_function("commands.some(([action, sec]) => action === 'play' && sec === 660)")
        assert page.evaluate("commands") == [["seek", 660], ["play", 660]]
        assert page.evaluate("players.at(-1).time") == 660

        page.get_by_role("button", name="Hide Video", exact=True).click()
        rail = page.locator("aside").first
        rail.get_by_role("button", name="Binary Search", exact=True).last.click()
        page.wait_for_function("players.length === 1 && players[0].destroyed")
        page.get_by_role("button", name="Show Video", exact=True).click()
        page.wait_for_function("players.at(-1).start === 750 && players.at(-1).time === 750")
        assert page.evaluate("players.at(-1).end") == 900

        page.get_by_role("button", name="Hide Video", exact=True).click()
        rail.get_by_role("button", name="Virtual Memory", exact=True).click()
        playwright.expect(page.get_by_role("heading", name="Virtual Memory", exact=True)).to_be_visible()
        page.wait_for_function("players.length === 2 && players[1].destroyed")
        page.get_by_role("button", name="Show Video", exact=True).click()
        page.wait_for_function("players.at(-1).start === 900 && players.at(-1).time === 900")
        assert page.evaluate("players.at(-1).end") == 1500
        assert page.evaluate("players.length === 3")
        browser.close()


def test_new_citation_wins_while_retry_player_is_loading(study_desk_server, isolate_runtime_paths):
    with closing(init_connection(isolate_runtime_paths["db_path"])) as conn:
        conn.execute("UPDATE notes SET content_markdown='Start [00:12]. Comparison [00:42].' WHERE lesson_id='desk-0'")
        conn.commit()
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.clock.install()
        page.add_init_script("""
            window.starts = [];
            window.plays = [];
            window.YT = {Player: class {
                constructor(_, options) {
                    this.time = options.playerVars.start;
                    starts.push(this.time);
                    window.ready = () => options.events.onReady({target: this});
                    if (starts.length === 1) setTimeout(window.ready, 0);
                }
                getPlayerState() { return 3; }
                setPlaybackRate() {}
                seekTo(seconds) { this.time = seconds; }
                playVideo() { plays.push(this.time); }
                pauseVideo() {}
                destroy() {}
            }};
        """)
        page.goto(study_desk_server)
        page.get_by_role("button", name="▶ 00:12", exact=True).click()
        page.clock.fast_forward(12500)
        page.get_by_role("button", name="Retry in Study Desk").click()
        page.wait_for_function("starts.length === 2")
        page.get_by_role("button", name="▶ 00:42", exact=True).click()
        playwright.expect(page.get_by_role("link", name="Open on YouTube", exact=True)).to_have_attribute(
            "href", "https://www.youtube.com/watch?v=deskvid0000&t=42s"
        )
        page.evaluate("plays.length = 0; ready()")
        assert page.evaluate("starts") == [0, 12]
        assert page.evaluate("plays") == [42]
        browser.close()
