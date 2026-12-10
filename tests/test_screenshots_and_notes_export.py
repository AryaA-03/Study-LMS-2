"""Copy, print, download, and attach lecture captures to personal notes."""

import re

from playwright.sync_api import expect
import pytest

from browser_cases import get_json, lesson_menu, studio

pytestmark = pytest.mark.e2e


def test_screenshot_to_notes_and_notes_export(react_course, monkeypatch):
    page = react_course
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    async def capture_fixture(db, course_id, lesson_id, video_id, start_sec, end_sec):
        assert (course_id, lesson_id) == ("desk", "lesson-0")
        db.execute(
            "INSERT INTO screenshots (id,course_id,lesson_id,timestamp_sec,file_path,caption) "
            "VALUES ('sample-slide','desk','lesson-0',35,'sample-slide.png','Transition diagram')"
        )
        db.commit()
        return [{"id": "sample-slide", "timestamp_sec": 35, "url": "/api/screenshots/desk/lesson-0/sample-slide.png",
                 "caption": "Transition diagram", "formatted_time": "00:35"}]

    monkeypatch.setattr("backend.routers.screenshots.capture_lesson_keyframes", capture_fixture)
    page.route("**/api/screenshots/desk/lesson-0/sample-slide.png", lambda route: route.fulfill(
        content_type="image/svg+xml", body='<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"/>'))
    lesson_menu(page, "Copy to My Notes")
    panel = studio(page)
    expect(panel.get_by_label("Personal notes")).to_have_value(
        get_json(page, "lessons/lesson-0/notes")["personal_notes"]
    )
    assert "five-tuple" in panel.get_by_label("Personal notes").input_value()
    lesson_menu(page, "Capture Slide Keyframes")
    slide = page.get_by_role("img", name="Transition diagram")
    expect(slide).to_be_visible()
    page.get_by_role("button", name="Save frame to My Notes").click()
    expect(panel.get_by_label("Personal notes")).to_have_value(re.compile("Transition diagram"))
    expect(panel.get_by_label("Personal notes")).to_have_value(
        get_json(page, "lessons/lesson-0/notes")["personal_notes"]
    )
    assert "Transition diagram" in panel.get_by_label("Personal notes").input_value()
    page.evaluate("window.print = () => { window.printRequested = true; }")
    lesson_menu(page, "Print Notes")
    assert page.evaluate("window.printRequested")
    page.emulate_media(media="print")
    expect(page.get_by_role("heading", name="Deterministic Finite Automata", exact=True)).to_be_visible()
    expect(panel).to_be_hidden()
    page.emulate_media(media="screen")
    with page.expect_download() as file:
        lesson_menu(page, "Download Notes (.md)")
    assert file.value.suggested_filename.endswith(".md")
    assert "five-tuple" in file.value.path().read_text(encoding="utf-8")
    assert not errors
