"""Read the lesson, seek to its evidence, and save personal notes."""

from playwright.sync_api import expect
import pytest

from browser_cases import button, get_json, studio

pytestmark = pytest.mark.e2e


def test_e2e_m2_notes_and_tabs(react_course):
    page = react_course
    notes = page.locator("main .prose-study")
    expect(notes.get_by_text("five-tuple", exact=False)).to_be_visible()
    notes.get_by_role("button", name="▶ 00:30").click()
    assert page.evaluate("videoActions.some(action => action.sec === 30)")
    panel = studio(page)
    button(panel, "My Notes").click()
    editor = panel.get_by_label("Personal notes")
    expect(editor).to_have_value("Review the five tuples.")
    editor.fill("Review transitions and accepting states.")
    button(panel, "Save").click()
    expect(page.get_by_text("Saved personal notes", exact=True)).to_be_visible()
    assert get_json(page, "lessons/lesson-0/notes")["personal_notes"] == "Review transitions and accepting states."
    button(panel, "Ask AI").click()
    expect(editor).to_have_count(0)
    expect(notes.get_by_text("five-tuple", exact=False)).to_be_visible()
