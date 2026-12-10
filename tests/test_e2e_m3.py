"""Discover notebook sources and follow a grounded answer to its video."""

from playwright.sync_api import expect
import pytest

from browser_cases import button, dialog, study_ask

pytestmark = pytest.mark.e2e


def test_e2e_m3_sources_and_grounded_qa(react_course):
    page = react_course
    rail = page.locator(".study-syllabus")
    for source in ("Theory Lectures", "Automata Syllabus.pdf", "GeeksforGeeks"):
        expect(rail.get_by_text(source, exact=True)).to_be_visible()
    button(rail, "Add").click()
    source = dialog(page, "Add Study Source")
    button(source, "PDF").click()
    expect(source.locator('input[type=file]')).to_be_visible()
    button(source, "Web").click()
    expect(source.get_by_placeholder("https://geeksforgeeks.org/...")).to_be_visible()
    expect(source.locator('input[type=file]')).to_have_count(0)
    button(source, "Close").click()
    expect(source).to_be_hidden()
    panel = study_ask(page, "What is a deterministic finite automaton?", "five-tuple")
    panel.get_by_role("button", name="Jump to Deterministic Finite Automata at 00:30").click()
    assert page.evaluate("videoActions.some(action => action.sec === 30)")
