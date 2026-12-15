"""Screenshots of every screen, dark and light, for reviewing the design. Only with STEPWISE_SHOTS:

STEPWISE_SHOTS=/tmp/look uv run pytest tests/test_look.py
"""

import os
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

import test_window
from stepwise_app import inbox
from test_window import begin, box, open_repo

# The window tests' fixtures, used here too.
browser = test_window.browser
page = test_window.page

FOLDER = os.environ.get("STEPWISE_SHOTS", "")
pytestmark = pytest.mark.skipif(not FOLDER, reason="only to look at the design")
SIZES = {"wide": (1440, 900), "narrow": (1180, 760)}


def both(page: Page, name: str) -> None:
    """The screen in both looks, at both sizes."""
    for size, (width, height) in SIZES.items():
        page.set_viewport_size({"width": width, "height": height})
        for look in ("dark", "light"):
            page.evaluate("look => document.documentElement.dataset.theme = look", look)
            page.wait_for_timeout(250)
            page.screenshot(path=Path(FOLDER) / f"{name}-{look}-{size}.png")
    page.evaluate("document.documentElement.dataset.theme = 'dark'")
    page.set_viewport_size({"width": 1440, "height": 900})


def test_home_and_hand_over(page: Page, repo: Path, tmp_path: Path) -> None:
    page.set_viewport_size({"width": 1440, "height": 900})
    expect(page.get_by_label("Repo folder")).to_be_visible()
    both(page, "10-home")
    open_repo(page, repo)
    expect(page.get_by_label("Build and test")).to_be_visible()
    both(page, "11-home-confirm-commands")
    page.get_by_role("button", name="Use these").click()
    both(page, "12-home-ready-to-ask")
    page.get_by_label("What do you want to change?").fill("My own half-written task")
    inbox.write(tmp_path / "home", repo, "Add a shout", plan=False)
    expect(page.get_by_role("group", name="A task is waiting")).to_be_visible(timeout=10_000)
    both(page, "13-home-task-waiting-banner")
    page.get_by_role("button", name="Use it").click()
    page.wait_for_timeout(800)
    both(page, "14-home-filled-from-command-line")


def test_task(page: Page, repo: Path) -> None:
    begin(page, repo, "Change the greeting to hello and add a shout")
    expect(box(page, "greet")).to_contain_text("Planned")
    both(page, "20-task-planned")
    page.get_by_role("button", name="Start", exact=True).click()
    expect(box(page, "greet")).to_contain_text("Needs your review")
    box(page, "greet").click()
    both(page, "21-step-review")
    side = page.get_by_label("Step", exact=True)
    side.get_by_role("button", name="Accept").click()
    expect(side.get_by_role("heading", name="Add a shout")).to_be_visible()
    side.get_by_role("button", name="Edit", exact=True).click()
    side.get_by_label("Code of shout.py").click()
    page.keyboard.press("Control+End")
    page.keyboard.type("# mine")
    both(page, "22-step-edit")
    side.get_by_role("button", name="Accept with my edits").click()
    page.wait_for_timeout(4000)
    both(page, "23-all-done")
    page.get_by_role("button", name="Apply to my folder").click()
    both(page, "24-apply-dialog")
    page.keyboard.press("Escape")
    page.get_by_role("button", name="Keyboard").click()
    both(page, "25-keys-dialog")
    page.keyboard.press("Escape")
    page.get_by_role("link", name="Stepwise").click()
    both(page, "26-home-with-tasks")


def test_settings(page: Page) -> None:
    page.get_by_role("button", name="Settings").click()
    expect(page.get_by_role("heading", name="Settings", level=1)).to_be_visible()
    both(page, "30-settings-top")
    page.mouse.wheel(0, 1400)
    both(page, "31-settings-middle")
    page.mouse.wheel(0, 3000)
    both(page, "32-settings-bottom")
