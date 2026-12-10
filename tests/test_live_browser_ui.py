"""React study flow, pacing, note controls, and presentation checks."""

from datetime import date, timedelta
import re

from playwright.sync_api import expect
import pytest

from browser_cases import allocations, answer_diagnostic, button, change_plan, dialog, get_json, plan, studio, study_ask

pytestmark = pytest.mark.e2e


def test_ui_theme_switching_and_persistence(react_course):
    page = react_course
    theme = page.get_by_title("Toggle Warm Paper Light / Deep Graphite Dark")
    root = page.locator("html")
    expect(root).not_to_have_class(re.compile(r"\bdark\b"))
    theme.click()
    expect(root).to_have_class(re.compile(r"\bdark\b"))
    assert page.evaluate("localStorage.getItem('study-lms-theme')") == "dark"
    page.reload()
    expect(root).to_have_class(re.compile(r"\bdark\b"))
    theme.click()
    expect(root).not_to_have_class(re.compile(r"\bdark\b"))
    page.reload()
    expect(root).not_to_have_class(re.compile(r"\bdark\b"))


def test_ui_course_pacing_and_date_alignment(react_course):
    page = react_course
    exam = get_json(page, "courses/desk")["target_date"]
    change_plan(page, strategy="paced", buffer=0)
    initial = get_json(page, "courses/desk/schedule")
    assert initial["projected_finish_date"] == exam
    change_plan(page, buffer=2)
    review = get_json(page, "courses/desk/schedule")
    assert review["projected_finish_date"] == (date.fromisoformat(exam) - timedelta(days=2)).isoformat()
    assert get_json(page, "courses/desk")["target_date"] == exam
    change_plan(page, strategy="fixed")
    assert get_json(page, "courses/desk/schedule")["schedule_strategy"] == "fixed"
    change_plan(page, strategy="paced", buffer=0)
    assert get_json(page, "courses/desk/schedule")["projected_finish_date"] == exam


def test_ui_collapsible_studio_and_days(react_course):
    page = react_course
    page.get_by_title("Collapse Studio Panel").click()
    expect(studio(page)).to_have_count(0)
    page.get_by_title("Open Studio Panel").click()
    expect(studio(page)).to_be_visible()
    rail = page.locator(".study-syllabus")
    page.get_by_title("Toggle Lesson Syllabus Rail").click()
    expect(rail).to_have_count(0)
    page.get_by_title("Expand Syllabus Rail").click()
    day = rail.get_by_role("button", name=re.compile("^Day 1"))
    expect(day).to_have_attribute("aria-expanded", "true")
    day.click()
    expect(day).to_have_attribute("aria-expanded", "false")
    expect(button(rail, "Deterministic Finite Automata")).to_have_count(0)
    day.click()
    expect(button(rail, "Deterministic Finite Automata")).to_be_visible()


def test_ui_selective_video_filtering_and_curriculum_drawer(react_course):
    page = react_course
    original = sum(item["effective_minutes"] for item in allocations(page))
    plan(page, "Curriculum Inspector")
    drawer = dialog(page, "Curriculum Inspector")
    expect(drawer.get_by_text("5 of 5 lessons active", exact=False)).to_be_visible()
    button(drawer, "Skip All Examples").click()
    expect(drawer.get_by_text("3 of 5 lessons active", exact=False)).to_be_visible()
    after = allocations(page)
    assert {a["lesson_id"] for a in after} == {"lesson-0", "lesson-2", "lesson-4"}
    assert sum(a["effective_minutes"] for a in after) < original
    button(drawer, "Select All").click()
    expect(drawer.get_by_text("5 of 5 lessons active", exact=False)).to_be_visible()
    assert len({a["lesson_id"] for a in allocations(page)}) == 5
    button(drawer, "Close").click()
    expect(drawer).to_be_hidden()


def test_ui_course_and_schedule_inspection(react_course):
    page = react_course
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    expect(page.get_by_label("Study course").locator("option:checked")).to_have_text("Theory of Computation")
    expect(page.locator(".study-syllabus").get_by_role("button", name=re.compile("^Day 1"))).to_be_visible()
    schedule = get_json(page, "courses/desk/schedule")
    assert schedule["days"][0]["allocations"]
    page.get_by_title("Toggle Warm Paper Light / Deep Graphite Dark").click()
    expect(page.locator("html")).to_have_class(re.compile("dark"))
    assert not errors


def test_ui_edit_course_modal_and_replan(react_course):
    page = react_course
    plan(page, "Edit Course & Timings")
    form = dialog(page, "Edit Course & Study Timings")
    expect(form.get_by_label("Course Title")).to_have_value("Theory of Computation")
    button(form, "Cancel").click()
    change_plan(page, title="Automata Exam Review", speed=1.5)
    expect(page.get_by_label("Study course").locator("option:checked")).to_have_text("Automata Exam Review")
    assert get_json(page, "courses/desk")["playback_speed"] == 1.5
    page.wait_for_function("videoActions.some(action => action.rate === 1.5)")


def test_ui_edit_lesson_and_priority_toggle(react_course):
    page = react_course
    tooltip = "Click to toggle Core / Deep-Dive priority"
    toggle = page.get_by_title(tooltip)
    expect(toggle).to_have_text("Core")
    toggle.click()
    expect(toggle).to_have_text("Deep-Dive")
    page.get_by_title("Edit Lesson Details", exact=True).click()
    form = dialog(page, "Edit Lesson Details")
    form.get_by_label("Lesson Title").fill("Automata Theory Foundations")
    form.get_by_label("Topic Group (Chapter)").fill("Core Theory")
    button(form, "Save").click()
    expect(form).to_be_hidden()
    expect(page.get_by_role("heading", name="Automata Theory Foundations")).to_be_visible()
    expect(button(page.locator(".study-syllabus"), "Automata Theory Foundations")).to_be_visible()
    expect(page.get_by_text("Core Theory ›", exact=True)).to_be_visible()


def test_ui_personal_notes_toolbar_and_save(react_course):
    page = react_course
    panel = studio(page)
    button(panel, "My Notes").click()
    editor = panel.get_by_label("Personal notes")
    editor.fill("**Strong** recall: list each transition.")
    button(panel, "Save").click()
    expect(page.get_by_text("Saved personal notes", exact=True)).to_be_visible()
    page.reload()
    button(studio(page), "My Notes").click()
    expect(studio(page).get_by_label("Personal notes")).to_have_value("**Strong** recall: list each transition.")


def test_ui_diagnostic_pre_test_2m_flow(react_course):
    result = answer_diagnostic(react_course)
    assert result["schedule_updated"]
    assert not ({item["lesson_id"] for item in allocations(react_course) if not item["is_completed"]}
                & set(result["tested_out_lessons"]))


def test_ui_explicit_continuation_and_shortcuts(react_course):
    page = react_course
    page.get_by_title("Settings, AI Keys & Data Portability").click()
    settings = dialog(page, "Settings, AI Keys & Models")
    expect(settings).to_be_visible()
    page.keyboard.press("Escape")
    expect(settings).to_be_hidden()
    button(page, "Mark Complete & Continue").click()
    expect(page.get_by_role("heading", name="DFA Worked Example")).to_be_visible()
    assert next(item for item in allocations(page) if item["lesson_id"] == "lesson-0")["is_completed"]


def test_ui_move_lesson_later_and_undo(react_course):
    page = react_course
    before = allocations(page)
    rail = page.locator(".study-syllabus")
    day = rail.get_by_role("button", name=re.compile("^Day 1"))
    first_lesson = button(rail, "Deterministic Finite Automata")
    expect(day).to_be_visible()
    first_lesson.locator("..").get_by_title("Skip to later day").click()
    expect(page.get_by_text("Skipped", exact=False)).to_be_visible()
    old_date = next(item["scheduled_date"] for item in before if item["lesson_id"] == "lesson-0")
    assert all(item["scheduled_date"] > old_date or item["is_skipped"]
               for item in allocations(page) if item["lesson_id"] == "lesson-0")
    button(page, "Undo Change").click()
    expect(page.get_by_text("Previous schedule restored")).to_be_visible()
    assert allocations(page) == before


def test_ui_pyq_upload_and_cram_sheet_print(react_course):
    page = react_course
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    panel = studio(page)
    button(panel, "PYQs").click()
    panel.get_by_placeholder(re.compile("Paper title")).fill("End-term Sample")
    panel.get_by_placeholder(re.compile("Or paste past exam questions")).fill(
        "Q1. Explain the five-tuple definition of a deterministic finite automaton and its transition function. (5 marks)"
    )
    button(panel, "Match Past Questions to Syllabus").click()
    expect(panel.get_by_text("five-tuple definition", exact=False)).to_be_visible()
    rail = page.locator(".study-syllabus")
    button(rail, "PYQs").click()
    expect(button(rail, "Deterministic Finite Automata")).to_be_visible()
    expect(button(rail, "Turing Machines")).to_have_count(0)
    button(page, "Notes").click()
    button(dialog(page, "Notes"), "Exam Cram Sheet").click()
    cram = dialog(page, "Last-Night Exam Cram Sheet")
    expect(cram.get_by_text("Top Repeated PYQs", exact=False)).to_be_visible()
    expect(cram.get_by_text("Deterministic Finite Automata", exact=False).first).to_be_visible()
    page.evaluate("window.print = () => { window.printRequested = true; }")
    button(cram, "Print A4 / PDF").click()
    assert page.evaluate("window.printRequested")
    page.emulate_media(media="print")
    expect(cram.get_by_text("Rapid Recall Sheet", exact=False)).to_be_visible()
    expect(studio(page)).to_be_hidden()
    page.emulate_media(media="screen")
    with page.expect_download() as file:
        button(cram, ".md").click()
    assert "five-tuple definition" in file.value.path().read_text(encoding="utf-8")
    assert not errors


@pytest.mark.parametrize("dark", [False, True])
def test_ui_notes_pane_height_retention_on_rail_collapse(react_course, dark):
    page = react_course
    if dark:
        page.get_by_title("Toggle Warm Paper Light / Deep Graphite Dark").click()
    button(page, "25%").click()
    notes = page.locator(".study-reading-pane")
    viewport = page.viewport_size["height"]
    height = notes.bounding_box()["height"]
    assert height / viewport >= 0.50
    page.get_by_title("Toggle Lesson Syllabus Rail").click()
    assert notes.bounding_box()["height"] / viewport >= 0.55
    assert notes.bounding_box()["height"] >= height - 1


@pytest.mark.parametrize("dark", [False, True])
def test_ui_dual_splitters_resize_and_persistence(react_course, dark):
    page = react_course
    page.set_viewport_size({"width": 1280, "height": 800})
    if dark:
        page.get_by_title("Toggle Warm Paper Light / Deep Graphite Dark").click()
    horizontal = page.get_by_role("separator", name="Resize video and notes")
    vertical = page.get_by_role("separator", name="Resize Studio")
    handle = horizontal.bounding_box()
    page.mouse.move(handle["x"] + 25, handle["y"] + handle["height"] / 2)
    page.mouse.down()
    expect(page.get_by_title("Test video player")).to_have_css("pointer-events", "none")
    page.mouse.move(handle["x"] + 25, handle["y"] + 60, steps=5)
    page.mouse.up()
    height = int(horizontal.get_attribute("aria-valuenow"))
    assert height > 38
    handle = vertical.bounding_box()
    page.mouse.move(handle["x"] + 4, handle["y"] + 25)
    page.mouse.down()
    page.mouse.move(handle["x"] - 36, handle["y"] + 25, steps=4)
    page.mouse.up()
    width = int(vertical.get_attribute("aria-valuenow"))
    assert width == 410
    page.reload()
    expect(horizontal).to_have_attribute("aria-valuenow", str(height))
    expect(vertical).to_have_attribute("aria-valuenow", str(width))
    horizontal.dblclick(position={"x": 25, "y": 5})
    vertical.dblclick()
    expect(horizontal).to_have_attribute("aria-valuenow", "38")
    expect(vertical).to_have_attribute("aria-valuenow", "370")
    page.get_by_title("Collapse Studio Panel").click()
    page.reload()
    expect(studio(page)).to_have_count(0)
    page.get_by_title("Open Studio Panel").click()
    expect(studio(page)).to_be_visible()


@pytest.mark.parametrize("dark", [False, True])
def test_ui_wcag_contrast_and_zero_purple_palette(react_course, dark):
    page = react_course
    if dark:
        page.get_by_title("Toggle Warm Paper Light / Deep Graphite Dark").click()
    panel = study_ask(page, "What is a deterministic finite automaton?", "five-tuple")
    ratios = panel.evaluate("""node => {
      const lum = color => {
        const [r,g,b] = color.match(/[0-9.]+/g).slice(0, 3)
          .map(Number).map(x => x / 255).map(x => x <= .04045 ? x / 12.92 : ((x + .055) / 1.055) ** 2.4);
        return .2126*r + .7152*g + .0722*b;
      };
      const background = element => {
        for (let item = element; item; item = item.parentElement) {
          const value = getComputedStyle(item).backgroundColor;
          if (value.startsWith('rgb(')) return value;
        }
        throw Error('No opaque background');
      };
      return [...node.querySelectorAll('.studio-answer p, .studio-answer strong, .ts-pill')]
        .filter(element => element.getClientRects().length)
        .map(element => {
          const a = lum(getComputedStyle(element).color), b = lum(background(element));
          return (Math.max(a,b)+.05)/(Math.min(a,b)+.05);
        });
    }""")
    assert len(ratios) >= 3 and min(ratios) >= 4.5
    palette = page.evaluate("""() => [...document.querySelectorAll('body *')]
        .filter(el => el.getClientRects().length && el.tagName !== 'IFRAME')
        .flatMap(el => {const c = getComputedStyle(el); return [c.color,c.backgroundColor,c.borderTopColor];})
        .filter(value => {
            const rgb = value.match(/[0-9.]+/g)?.map(Number);
            if (!rgb || rgb[3] === 0) return false;
            const [r,g,b] = rgb;
            return r > g + 25 && b > g + 15 && Math.max(r,b) - Math.min(r,b) < 100;
        })""")
    assert not palette
