"""Check the commands that bring learners into each major React workflow."""

import re

from playwright.sync_api import expect
import pytest

from browser_cases import button, dialog, plan, studio

pytestmark = pytest.mark.e2e


def test_audit_all_ui_buttons_and_features(react_course):
    page = react_course
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.get_by_title("Toggle Warm Paper Light / Deep Graphite Dark").click()
    expect(page.locator("html")).to_have_class(re.compile("dark"))
    page.get_by_title("Collapse Studio Panel").click()
    expect(studio(page)).to_have_count(0)
    page.get_by_title("Open Studio Panel").click()
    for menu, heading in (
        ("Timed Mock Exam", "Timed Subject Mock Exam"),
        ("Edit Course & Timings", "Edit Course & Study Timings"),
        ("Curriculum Inspector", "Curriculum Inspector"),
        ("2-Min Diagnostic Pre-Test", "2-Minute Diagnostic Pre-Test"),
        ("University Syllabus Matcher", "University Syllabus Auto-Matcher"),
    ):
        plan(page, menu)
        opened = dialog(page, heading)
        expect(opened).to_be_visible()
        button(opened, "Close").click()
        expect(opened).to_be_hidden()

    button(page, "Notes").click()
    button(dialog(page, "Notes"), "Exam Cram Sheet").click()
    cram = dialog(page, "Last-Night Exam Cram Sheet")
    expect(cram.get_by_text("Rapid Recall Sheet", exact=False)).to_be_visible()
    button(cram, "Close Cram Sheet").click()
    page.get_by_title("Settings, AI Keys & Data Portability").click()
    settings = dialog(page, "Settings, AI Keys & Models")
    expect(settings.get_by_text("Data Portability & Storage Cleanup")).to_be_visible()
    button(settings, "Close").click()
    page.keyboard.press("Control+k")
    command = page.get_by_placeholder("Jump to lesson or run command...")
    expect(command).to_be_visible()
    command.fill("settings")
    expect(button(page, "Open Settings & Data Portability")).to_be_visible()
    page.keyboard.press("Escape")
    expect(command).to_be_hidden()

    rail = page.locator(".study-syllabus")
    for name in ("Concepts", "Examples", "All"):
        button(rail, name).click()
        expect(button(rail, name)).to_have_attribute("aria-pressed", "true")
    button(rail, "Add").click()
    source = dialog(page, "Add Study Source")
    button(source, "Transcript").click()
    expect(source.get_by_placeholder(re.compile("Paste raw lecture transcript"))).to_be_visible()
    button(source, "Close").click()

    button(page, "25%").click()
    expect(page.get_by_role("separator", name="Resize video and notes")).to_have_attribute("aria-valuenow", "25")
    button(page, "38%").click()
    expect(page.get_by_role("separator", name="Resize video and notes")).to_have_attribute("aria-valuenow", "38")
    page.get_by_title("Edit Lesson Details", exact=True).click()
    lesson = dialog(page, "Edit Lesson Details")
    expect(lesson.get_by_label("Lesson Title")).to_have_value("Deterministic Finite Automata")
    button(lesson, "Cancel").click()
    panel = studio(page)
    for name in ("Quiz", "Flashcards", "Ask AI", "PYQs", "My Notes"):
        tab = button(panel, name)
        tab.click()
        expect(tab).to_have_attribute("aria-pressed", "true")
    expect(panel.get_by_label("Personal notes")).to_be_visible()
    assert not errors
