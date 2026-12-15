"""Screenshots of every screen, dark and light, for reviewing the design. Only with STEPWISE_SHOTS:

STEPWISE_SHOTS=/tmp/look uv run pytest tests/test_look.py
"""

import os
import sys
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

import test_window
from conftest import run_git
from stepwise_app import inbox
from test_window import begin, box, open_repo

# The window tests' fixtures, used here too.
browser = test_window.browser
page = test_window.page

FOLDER = os.environ.get("STEPWISE_SHOTS", "")
pytestmark = pytest.mark.skipif(not FOLDER, reason="only to look at the design")
SIZES = {"wide": (1440, 900), "narrow": (1180, 760)}


def both(page: Page, name: str) -> None:
    """The screen in both looks, at both sizes, with the pointer out of the way."""
    page.mouse.move(1, 1)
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
    page.get_by_role("banner").get_by_role("button", name="Apply to my folder").click()
    both(page, "24-apply-dialog")
    dialog = page.get_by_role("dialog")
    mine = (repo / "app.py").read_text()
    (repo / "app.py").write_text("def greet():\n    return 'mine'\n")
    dialog.get_by_role("button", name="Apply to my folder").click()
    expect(dialog).to_contain_text("Nothing was applied")
    both(page, "24-apply-blocked")
    (repo / "app.py").write_text(mine)
    dialog.get_by_role("button", name="Try again").click()
    expect(dialog).to_contain_text("shout.py")
    both(page, "24-apply-done")
    dialog.get_by_role("button", name="Close").click()
    expect(page.locator("#saved")).to_have_text("Applied to your folder")
    both(page, "27-done-applied")
    page.get_by_role("button", name="Keyboard").click()
    both(page, "25-keys-dialog")
    page.keyboard.press("Escape")
    page.get_by_role("link", name="All tasks").click()
    both(page, "26-home-with-tasks")


def test_the_plan_graph(page: Page, repo: Path) -> None:
    """The branching plan: plan ready, a step to review on one branch, done."""
    begin(page, repo, "Add retry with backoff to uploads")
    expect(box(page, "tests")).to_contain_text("Waits for steps 2 and 3")
    page.wait_for_timeout(600)
    both(page, "50-graph-plan-ready")
    page.get_by_role("button", name="Start", exact=True).click()
    side = page.get_by_label("Step", exact=True)
    for id in ("backoff", "wrap"):
        expect(box(page, id)).to_contain_text("Needs your review")
        box(page, id).click()
        side.get_by_role("button", name="Accept").click()
        expect(box(page, id)).to_contain_text("Passed")
    expect(page.locator(".toast")).to_have_count(0, timeout=15_000)  # the undo toast goes
    box(page, "setting").click()
    expect(side.get_by_role("heading", name="Add a setting for max retries")).to_be_visible()
    both(page, "51-graph-review")
    page.get_by_role("button", name="Automatic").click()
    expect(page.get_by_role("dialog", name="Automatic")).to_be_visible()
    both(page, "54-automatic-dialog")
    page.get_by_role("dialog").get_by_role("button", name="Cancel").click()
    side.get_by_role("button", name="Accept").click()
    box(page, "logretry").click()
    side.get_by_role("button", name="Accept").click()
    expect(box(page, "tests")).to_contain_text("Needs your review")
    box(page, "tests").click()
    side.get_by_role("button", name="Accept").click()
    expect(box(page, "check")).to_contain_text("Passed", timeout=30_000)
    expect(page.locator(".toast")).to_have_count(0, timeout=15_000)
    expect(page.get_by_label("Step", exact=True)).to_contain_text("The whole change")
    both(page, "52-graph-done")


def test_a_long_plan(page: Page, repo: Path) -> None:
    """Twenty steps: the chart stands on the step that needs you, with a map of the rest."""
    begin(page, repo, "big plan of 20", "")
    page.get_by_role("button", name="Start", exact=True).click()
    expect(box(page, "s0")).to_contain_text("Needs your review")
    page.wait_for_timeout(600)
    both(page, "53-graph-long")


def test_plan_ready_and_a_decision(page: Page, repo: Path) -> None:
    begin(page, repo, "Change the greeting to hello and add a shout")
    expect(box(page, "greet")).to_contain_text("Planned")
    both(page, "40-plan-ready")
    page.get_by_role("link", name="All tasks").click()
    open_repo(page, repo)  # its commands are confirmed now
    page.get_by_label("What do you want to change?").fill("ask me")
    page.get_by_role("button", name="Plan it").click()
    expect(page.get_by_label("Step", exact=True)).to_contain_text("Hello or hey?")
    both(page, "41-decision-waiting")


def test_a_failed_check(page: Page, repo: Path) -> None:
    # The check fails on the step and on every fix the agent tries.
    probe = "import sys; t = open('app.py').read(); sys.exit('oops' in t or 'try' in t)"
    begin(page, repo, "break it", f'"{sys.executable}" -c "{probe}"')
    page.get_by_role("button", name="Start", exact=True).click()
    side = page.get_by_label("Step", exact=True)
    for _ in range(6):
        if "check failed" in (box(page, "bad").get_attribute("aria-label") or ""):
            break
        accept = side.get_by_role("button", name="Accept")
        if accept.count() and accept.is_enabled():
            accept.click()
        page.wait_for_timeout(1500)
    expect(box(page, "bad")).to_have_attribute("aria-label", "Step 1, Break it, check failed")
    both(page, "42-failed-check")


def test_pull_request(page: Page, repo: Path, tmp_path: Path) -> None:
    there = tmp_path / "there.git"
    run_git(tmp_path, "init", "-q", "--bare", "-b", "main", str(there))
    run_git(repo, "remote", "add", "origin", str(there))
    run_git(repo, "config", "user.name", "Ann Example")
    run_git(repo, "config", "user.email", "ann@localhost")
    run_git(repo, "push", "-q", "origin", "main")
    begin(page, repo, "Change the greeting to hello and add a shout")
    page.get_by_role("button", name="Start", exact=True).click()
    side = page.get_by_label("Step", exact=True)
    expect(side.get_by_role("heading", name="Change the greeting")).to_be_visible()
    side.get_by_role("button", name="Accept").click()
    expect(side.get_by_role("heading", name="Add a shout")).to_be_visible()
    side.get_by_role("button", name="Accept").click()
    expect(box(page, "pr")).to_contain_text("Ready to make")
    page.wait_for_timeout(5500)  # the undo toast goes
    both(page, "43-done-with-a-remote")
    box(page, "pr").click()
    expect(side.get_by_label("Branch")).to_be_visible()
    both(page, "44-pull-request")
    side.get_by_label("Branch").fill("hello")
    side.get_by_role("button", name="Make the branch").click()
    expect(side.get_by_role("button", name="Push to origin")).to_be_visible()
    both(page, "45-pull-request-branch")
    side.get_by_role("button", name="Push to origin").click()
    expect(side).to_contain_text("Pushed.")
    both(page, "46-pull-request-pushed")


def test_settings(page: Page) -> None:
    page.get_by_role("button", name="Settings").click()
    expect(page.get_by_role("heading", name="Settings", level=1)).to_be_visible()
    both(page, "30-settings-top")
    page.mouse.wheel(0, 1400)
    both(page, "31-settings-middle")
    page.mouse.wheel(0, 3000)
    both(page, "32-settings-bottom")
