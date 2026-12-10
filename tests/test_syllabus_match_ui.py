"""Preview matches, adjust the included lessons, and replan on apply."""

from playwright.sync_api import expect
import pytest

from browser_cases import allocations, button, dialog, plan

pytestmark = pytest.mark.e2e


def test_syllabus_matching_and_auto_selection_ui_flow(react_course):
    page = react_course
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    plan(page, "University Syllabus Matcher")
    matcher = dialog(page, "University Syllabus Auto-Matcher")
    matcher.get_by_label("University syllabus").fill(
        "Unit 1: Deterministic Finite Automata\nUnit 2: Context-Free Grammars"
    )
    button(matcher, "strict").click()
    with page.expect_response(lambda r: r.url.endswith("/syllabus/match") and r.ok) as preview:
        button(matcher, "Preview Match").click()
    topics = preview.value.json()["topics"]
    expect(matcher.get_by_text("Matched:", exact=False)).to_be_visible()
    expect(matcher.get_by_text("min saved", exact=False)).to_be_visible()
    group = matcher.get_by_role("list", name="Matched syllabus topics")
    expect(group.get_by_role("listitem")).to_have_count(len(topics))
    expect(group.get_by_text("Deterministic Finite Automata", exact=False).first).to_be_visible()
    expect(group.get_by_text("Context-Free Grammars", exact=False).first).to_be_visible()
    button(matcher, "All Videos Checklist").click()
    expect(matcher.get_by_role("checkbox", name="Context-Free Grammars", exact=False)).to_be_checked()
    turing = matcher.get_by_role("checkbox", name="Turing Machines", exact=False)
    expect(turing).not_to_be_checked()
    turing.check()
    button(matcher, "Apply to Schedule").click()
    expect(matcher).to_be_hidden()
    ids = {item["lesson_id"] for item in allocations(page)}
    assert {"lesson-0", "lesson-2", "lesson-4"} <= ids
    assert "lesson-3" not in ids
    assert not errors
