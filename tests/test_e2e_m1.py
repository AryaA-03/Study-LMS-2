"""First-run onboarding and the local settings panel."""

from playwright.sync_api import expect
import pytest

from browser_cases import button, dialog, get_json

pytestmark = pytest.mark.e2e


def test_e2e_m1_golden_path(react_page):
    page = react_page
    page.goto("/")
    expect(page.get_by_role("heading", name="Your study desk")).to_be_visible()
    page.get_by_title("Settings, AI Keys & Data Portability").click()
    settings = dialog(page, "Settings, AI Keys & Models")
    expect(settings.get_by_text("Data Portability & Storage Cleanup")).to_be_visible()
    assert get_json(page, "settings")["ytdlp_version"]
    button(settings, "Close").click()
    expect(settings).to_be_hidden()
    button(page, "Create Your First Study Goal").click()
    creator = dialog(page, "Create New Study Goal")
    creator.get_by_label("Course / Exam Title").fill("Distributed Systems")
    creator.get_by_label("Daily Study (min)").fill("90")
    creator.get_by_label("Scheduling Mode").select_option("fixed")
    button(creator, "Create & Build Schedule").click()
    expect(creator).to_be_hidden()
    expect(page.get_by_label("Study course").locator("option:checked")).to_have_text("Distributed Systems")
    course, = get_json(page, "courses")
    assert course["minutes_per_day"] == 90 and course["schedule_strategy"] == "fixed"
