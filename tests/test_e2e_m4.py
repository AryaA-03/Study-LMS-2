"""Grade a lesson quiz, review a card, and open both exam modes."""

import re

from playwright.sync_api import expect
import pytest

from browser_cases import button, dialog, get_json, plan, studio

pytestmark = pytest.mark.e2e


def test_e2e_m4_quiz_mastery_and_fsrs(react_course):
    page = react_course
    panel = studio(page)
    with page.expect_response(lambda response: response.url.endswith("/quizzes/generate") and response.ok) as response:
        button(panel, "Quiz").click()
    quiz = response.value.json()
    assert quiz["questions"]
    for question in quiz["questions"]:
        answer = question["options"][question["correct_index"]]
        panel.get_by_role("button", name=re.compile(re.escape(answer) + "$")).first.click()
    button(panel, "Submit & Grade Quiz").click()
    expect(panel.get_by_text("Score: 100%", exact=False)).to_be_visible()
    button(panel, "Flashcards").click()
    expect(panel.get_by_text("Retention target:", exact=False)).to_be_visible()
    button(panel, "Add").click()
    panel.get_by_placeholder("Front (Question / Term)").fill("How many components define a DFA?")
    panel.get_by_placeholder("Back (Answer / Formula)").fill("Five components.")
    button(panel, "Save Flashcard").click()
    expect(panel.get_by_text("How many components define a DFA?", exact=True)).to_be_visible()
    button(panel, "Show Answer").click()
    expect(panel.get_by_text("Five components.", exact=True)).to_be_visible()
    with page.expect_response(lambda item: item.url.endswith("/review") and item.ok):
        button(panel, "Good").click()
    cards = get_json(page, "courses/desk/flashcards")
    card = next(card for card in cards if card["front"] == "How many components define a DFA?")
    assert card["reps"] == 1
    plan(page, "2-Min Diagnostic Pre-Test")
    diagnostic = dialog(page, "2-Minute Diagnostic Pre-Test")
    expect(diagnostic.get_by_text("Remaining:", exact=False)).to_be_visible()
    button(diagnostic, "Close").click()
    plan(page, "Timed Mock Exam")
    mock = dialog(page, "Timed Subject Mock Exam")
    expect(mock.get_by_text("Elapsed:", exact=False)).to_be_visible()
    written = mock.get_by_role("textbox", name=re.compile("Written answer"))
    expect(written.first).to_be_visible()
    written.first.fill("The finite automaton follows a transition for each input symbol.")
    with page.expect_response(lambda result: result.url.endswith("/submit") and result.ok) as submitted:
        button(mock, "Submit Exam").click()
    assert submitted.value.json()["short_answer_evaluations"]
    expect(mock.get_by_text("Final Score:", exact=False)).to_be_visible()
    button(mock, "Close").click()
    expect(mock).to_be_hidden()
