"""Reusable assertions for the current React study flows."""

import re

from playwright.sync_api import expect


def button(view, title):
    return view.get_by_role("button", name=title, exact=True)


def plan(page, action):
    button(page, "Plan").click()
    button(page, action).click()


def dialog(page, title):
    return page.get_by_role("dialog", name=title, exact=True)


def studio(page):
    return page.locator("#pane-right-studio")


def get_json(page, path):
    response = page.request.get(f"/api/{path}")
    assert response.ok, response.text()
    return response.json()


def allocations(page):
    return [item for day in get_json(page, "courses/desk/schedule")["days"] for item in day["allocations"]]


def lesson_menu(page, action):
    page.get_by_title("More lesson actions", exact=True).click()
    button(page, action).click()


def change_plan(page, *, title=None, speed=None, strategy=None, buffer=None, exam=None):
    plan(page, "Edit Course & Timings")
    form = dialog(page, "Edit Course & Study Timings")
    if title is not None:
        form.get_by_label("Course Title").fill(title)
    if speed is not None:
        form.get_by_label("Playback Speed").select_option(str(speed))
    if strategy is not None:
        form.get_by_label("Strategy").select_option(strategy)
    if buffer is not None:
        form.get_by_label("Revision Buffer").fill(str(buffer))
    if exam is not None:
        form.get_by_label("Exam Target Date").fill(exam)
    button(form, "Save & Repack Schedule").click()
    expect(form).to_be_hidden()


def answer_diagnostic(page):
    title = "2-Minute Diagnostic Pre-Test"
    with page.expect_response(lambda response: response.url.endswith("/quizzes/generate") and response.ok) as response:
        plan(page, "2-Min Diagnostic Pre-Test")
    quiz = response.value.json()
    view = dialog(page, title)
    expect(view.get_by_text(re.compile(r"Remaining: (02:00|01:[0-5]\d)"))).to_be_visible()
    questions = quiz["questions"]
    assert len(questions) >= 3
    assert len({question["lesson_id"] for question in questions}) >= 3
    assert all(len(question["options"]) == 4 for question in questions)
    for index, question in enumerate(questions):
        correct = question["correct_index"]
        text = question["options"][correct]
        expect(view.get_by_text(question["topic_name"], exact=True).first).to_be_visible()
        group = view.get_by_role("group").nth(index)
        expect(group).to_have_accessible_name(f"{index + 1}. {question['question']}")
        answer = group.get_by_role("button").nth(correct)
        expect(answer).to_contain_text(text)
        answer.click()
        expect(answer).to_have_attribute("aria-pressed", "true")
    with page.expect_response(lambda response: response.url.endswith("/submit") and response.ok) as submission:
        button(view, "Submit Exam").click()
    result = submission.value.json()
    assert result["score"] == 100
    assert len(result["tested_out_lessons"]) >= 3
    expect(view.get_by_text(re.compile(r"Final Score: 100%"))).to_be_visible()
    button(view, "Close").click()
    expect(view).to_be_hidden()
    return result


def study_ask(page, query, passage, *, notebook=False):
    panel = studio(page)
    button(panel, "Ask AI").click()
    if notebook:
        button(panel, "Notebook").click()
    panel.get_by_placeholder("Ask a question...").fill(query)
    button(panel, "Ask").click()
    expect(panel.get_by_text(query, exact=True)).to_be_visible()
    expect(panel.locator(".studio-answer").get_by_text(passage)).to_be_visible()
    return panel
