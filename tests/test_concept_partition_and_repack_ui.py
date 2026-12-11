"""Exercise the schedule undo and source replay through the actual React controls."""

import re

from playwright.sync_api import expect
import pytest

from browser_cases import allocations, button, change_plan, dialog, get_json, studio

pytestmark = pytest.mark.e2e


def test_ui_concept_repacking_and_timestamp_seeking(react_course):
    page = react_course
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    before = get_json(page, "courses/desk")
    before_allocations = allocations(page)
    change_plan(page, speed=1.5, buffer=2)
    expect(page.get_by_text(re.compile(r"^Finish: \d{4}-\d{2}-\d{2}$"))).to_be_visible()
    assert get_json(page, "courses/desk")["playback_speed"] == 1.5
    button(page, "Undo Change").click()
    expect(page.get_by_text("Previous schedule restored")).to_be_visible()
    assert get_json(page, "courses/desk")["playback_speed"] == before["playback_speed"]
    assert allocations(page) == before_allocations

    page.locator("main .prose-study").get_by_role("button", name="▶ 00:30").click()
    assert page.evaluate("videoActions.some(action => action.sec === 30)")
    panel = studio(page)
    with page.expect_response(lambda response: response.url.endswith("/quizzes/generate") and response.ok) as response:
        button(panel, "Quiz").click()
    question = response.value.json()["questions"][0]
    incorrect = question["options"][(question["correct_index"] + 1) % 4]
    panel.get_by_role("button", name=re.compile(re.escape(incorrect) + "$")).first.click()
    button(panel, "Submit & Grade Quiz").click()
    expect(panel.get_by_text("Score: 0%", exact=False)).to_be_visible()
    page.evaluate("videoActions.length = 0")
    panel.get_by_role("button", name=re.compile("Watch Explanation")).first.click()
    assert page.evaluate("videoActions.some(action => action.sec === 30)")

    button(page, "Notes").click()
    button(dialog(page, "Notes"), "Exam Cram Sheet").click()
    cram = dialog(page, "Last-Night Exam Cram Sheet")
    expect(cram.get_by_text("Rapid Recall Sheet", exact=False)).to_be_visible()
    page.evaluate("videoActions.length = 0")
    cram.get_by_role("link", name="Watch 00:00").first.click()
    expect(cram).to_be_hidden()
    assert page.evaluate("videoActions.some(action => action.sec === 0)")
    assert not errors
