import pytest

pytestmark = pytest.mark.e2e


def test_three_way_filter_ui_flow(react_course):
    """Check lesson visibility, selection feedback, and independent schedule state."""
    from playwright.sync_api import expect
    from browser_cases import allocations, button

    page = react_course
    rail = page.locator(".study-syllabus")
    concepts = ("Deterministic Finite Automata", "Context-Free Grammars", "Turing Machines")
    examples = ("DFA Worked Example", "Pumping Lemma Exercise")
    original = allocations(page)
    for filter_name, visible, hidden in (
        ("Concepts", concepts, examples),
        ("Examples", examples, concepts),
        ("All", concepts + examples, ()),
    ):
        button(rail, filter_name).click()
        expect(button(rail, filter_name)).to_have_attribute("aria-pressed", "true")
        for title in visible:
            expect(button(rail, title)).to_be_visible()
        for title in hidden:
            expect(button(rail, title)).to_have_count(0)
    assert allocations(page) == original
