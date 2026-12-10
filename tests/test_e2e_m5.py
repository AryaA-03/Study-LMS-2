"""Local data portability and storage maintenance in React Settings."""

import json

from playwright.sync_api import expect
import pytest

from browser_cases import button, dialog

pytestmark = pytest.mark.e2e


def test_e2e_m5_storage_guard(react_course):
    page = react_course
    page.get_by_title("Settings, AI Keys & Data Portability").click()
    settings = dialog(page, "Settings, AI Keys & Models")
    with page.expect_download() as backup:
        settings.get_by_role("link", name="Backup SQLite DB").click()
    assert backup.value.suggested_filename.endswith(".db")
    assert backup.value.failure() is None
    with page.expect_download() as bundle:
        settings.get_by_role("link", name="Export Course JSON").click()
    export = json.loads(bundle.value.path().read_text(encoding="utf-8"))
    assert export["course"]["id"] == "desk"
    assert len(export["lessons"]) == 5
    with page.expect_response(lambda response: response.url.endswith("/vacuum") and response.ok):
        button(settings, "Compact DB").click()
    expect(page.get_by_text("SQLite database compacted", exact=False)).to_be_visible()
    button(settings, "Close").click()
    expect(settings).to_be_hidden()
