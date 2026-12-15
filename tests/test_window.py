"""The window in a real browser, from source or compiled, against the pretend agent.

STEPWISE_SHOTS can name a folder for screenshots.
"""

import os
import re
import subprocess
import sys
from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Locator, Page, expect, sync_playwright

from conftest import CHECK, app_command, run_git
from stepwise_app import inbox
from stepwise_app.server import WEB

END = "ControlOrMeta+End"  # to the end of the code: Ctrl+End, or Cmd+End on a Mac
# What WebKit reports as errors that are not faults of the page.
HARMLESS = ("ResizeObserver loop", "WebSocket connection", "closed before the connection")

pytestmark = pytest.mark.skipif(not (WEB / "index.html").exists(), reason="the window is not built")


@pytest.fixture(scope="module")
def browser() -> Generator[Browser]:
    with sync_playwright() as playwright:
        # The engine the app's own window uses: Edge on Windows, Safari's WebKit on a Mac.
        if sys.platform == "win32":
            browser = playwright.chromium.launch(channel="msedge")
        elif sys.platform == "darwin":
            browser = playwright.webkit.launch()
        else:
            browser = playwright.chromium.launch()
        yield browser
        browser.close()


@pytest.fixture
def page(browser: Browser, tmp_path: Path, repo: Path) -> Generator[Page]:
    """The app's page. Anything the page or its security rules complain about is a failure."""
    app = subprocess.Popen(
        [*app_command(), "open", "--serve"],
        stdout=subprocess.PIPE,
        encoding="utf-8",
        env={**os.environ, "STEPWISE_HOME": str(tmp_path / "home")},
    )
    assert app.stdout
    page = browser.new_page(viewport={"width": 1440, "height": 900}, color_scheme="dark")
    page.set_default_timeout(20_000)
    expect.set_options(timeout=20_000)
    problems: list[str] = []
    page.on(
        "pageerror",
        lambda error: (
            None if str(error).startswith(HARMLESS) else problems.append(f"{error} | {error.stack}")
        ),
    )
    page.on(
        "console",
        lambda said: (
            problems.append(said.text)
            if said.type == "error"
            and "status of 4" not in said.text  # refusals the tests ask for
            and not any(harmless in said.text for harmless in HARMLESS)
            else None
        ),
    )
    try:
        page.goto(app.stdout.readline().strip())
        yield page
        assert problems == []
    finally:
        page.close()
        app.kill()
        app.wait()


def shot(page: Page, name: str) -> None:
    if folder := os.environ.get("STEPWISE_SHOTS"):
        page.wait_for_timeout(400)  # lets the graph come to rest
        page.screenshot(path=Path(folder) / f"{name}.png")


def open_repo(page: Page, repo: Path) -> None:
    """Fill in the folder and open it. A page still loading can empty the field, so fill again."""
    field = page.get_by_label("Repo folder")
    button = page.get_by_role("button", name="Open")
    for _ in range(10):
        field.fill(str(repo))
        if button.is_enabled():
            break
        page.wait_for_timeout(300)
    button.click()


def begin(page: Page, repo: Path, message: str, check: str = CHECK) -> None:
    open_repo(page, repo)
    fields = page.get_by_label("Build and test")
    expect(fields).to_be_visible()
    shot(page, "start-confirm")
    fields.fill(check)
    page.get_by_role("button", name="Use these").click()
    page.get_by_label("What do you want to change?").fill(message)
    shot(page, "start")
    page.get_by_role("button", name="Plan it").click()


def box(page: Page, id: str):
    return page.locator(f"button[data-step={id}]")


def says(page: Page, id: str, words: str, timeout: float = 20_000) -> None:
    """A step that needs nobody is a calm node on the chart and says the rest when pointed at."""
    expect(box(page, id)).to_have_attribute("title", re.compile(words), timeout=timeout)
    expect(box(page, id)).to_have_class(re.compile(r"\bn-calm\b"))


def test_the_whole_flow(page: Page, repo: Path) -> None:
    begin(page, repo, "Change the greeting to hello and add a shout")
    expect(box(page, "goal")).to_be_visible()
    expect(box(page, "greet")).to_contain_text("Planned")
    expect(box(page, "word")).to_have_class(re.compile("decided"))
    expect(page.locator("#saved")).to_have_text("Nothing changed yet")
    shot(page, "graph-growing")

    # A chat line leads to its box, and a box leads to its chat line.
    page.get_by_role("button", name="Decision: Say hello").click()
    side = page.get_by_label("Step", exact=True)
    expect(side).to_contain_text("It is friendlier.")
    expect(page.locator(".line.lit")).to_contain_text("I will change the greeting")

    page.get_by_role("button", name="Start", exact=True).click()
    expect(box(page, "greet")).to_contain_text("Needs your review")
    box(page, "greet").click()
    expect(side.locator(".cm-deletedChunk").first).to_contain_text("return 'hi'")
    expect(side).to_contain_text("return 'hello'")
    expect(side.locator(".cm-deletedChunk").first).to_have_css(
        "background-color", "rgb(49, 26, 27)"
    )
    shot(page, "step-review")
    side.get_by_role("button", name="Accept").click()
    expect(page.locator("#saved")).to_have_text("Safe copy passes its check")

    # The next step opens by itself. It is edited in place, then accepted.
    expect(side.get_by_role("heading", name="Add a shout")).to_be_visible()
    side.get_by_role("button", name="Edit", exact=True).click()
    code = side.get_by_label("Code of shout.py")
    code.click()
    page.keyboard.press(END)
    page.keyboard.type("# mine")
    shot(page, "step-edit")
    side.get_by_role("button", name="Accept with my edits").click()
    says(page, "shout", "Passed with your edit")
    says(page, "check", "Passed")
    assert not (repo / "shout.py").exists()

    # Apply is in the toolbar always, and on the finished panel as its default.
    expect(side.get_by_role("button", name="Apply to my folder")).to_be_visible()
    toolbar = page.get_by_role("banner")
    toolbar.get_by_role("button", name="Apply to my folder").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_role("button", name="Apply to my folder").click()
    expect(dialog).to_contain_text("shout.py")
    dialog.get_by_role("button", name="Close").click()
    expect(toolbar.get_by_role("button", name="Apply to my folder")).to_be_disabled()
    expect(page.locator("#saved")).to_have_text("Applied to your folder")
    expect(side).to_contain_text("Applied to")
    shot(page, "ready")
    assert (repo / "shout.py").read_text().endswith("# mine")
    assert "hello" in (repo / "app.py").read_text()

    # A reload, and the list of tasks, both lead back here.
    page.reload()
    says(page, "shout", "Passed with your edit")
    page.get_by_role("link", name="All tasks").click()
    expect(page.get_by_text("Applied", exact=True)).to_be_visible()
    page.get_by_text("Applied", exact=True).click()
    expect(box(page, "shout")).to_be_visible()


def test_text_is_never_html_and_errors_are_shown(page: Page, repo: Path) -> None:
    page.get_by_label("Repo folder").fill(str(repo / "nothing"))
    page.get_by_role("button", name="Open").click()
    expect(page.get_by_role("alert")).to_contain_text("does not exist")
    begin(page, repo, "<img src=x onerror=alert(1)>", "")
    expect(page.locator(".line.agent")).to_contain_text("<img src=x onerror=")
    assert page.locator("img").count() == 0
    assert page.title() == "Stepwise"


def test_a_question_and_the_keyboard(page: Page, repo: Path) -> None:
    begin(page, repo, "ask me", "")
    side = page.get_by_label("Step", exact=True)
    expect(side).to_contain_text("Hello or hey?")
    box(page, "goal").focus()
    page.keyboard.press("ArrowDown")  # the chart is one stop for Tab; arrows walk its edges
    expect(box(page, "tone")).to_be_focused()
    page.keyboard.press("Enter")
    expect(box(page, "tone")).to_have_attribute("aria-pressed", "true")
    side.get_by_role("button", name="Hey").press("Enter")
    expect(box(page, "tone")).to_have_attribute("title", re.compile("Hey"))
    expect(page.get_by_label("Graph").get_by_text("Nothing needs you")).to_be_visible()


def test_the_chat_gives_way_to_the_step_panel(page: Page, repo: Path) -> None:
    page.set_viewport_size({"width": 1180, "height": 760})
    begin(page, repo, "Change the greeting to hello and add a shout")
    chat = page.get_by_role("region", name="Chat")
    side = page.get_by_label("Step", exact=True)
    # Plan ready: the chart is the whole stage beside the chat, and no step is open.
    expect(box(page, "greet")).to_contain_text("Planned")
    expect(chat).to_be_visible()
    expect(side).to_have_count(0)
    page.get_by_role("button", name="Start", exact=True).click()
    expect(box(page, "greet")).to_contain_text("Needs your review")
    # The step opens by itself; under 1280 wide the chat folds to its rail to make room.
    expect(side).to_be_visible()
    expect(chat).to_be_hidden()
    page.get_by_role("button", name="Show the chat").click()
    expect(chat).to_be_visible()
    expect(side).to_be_visible()
    page.get_by_role("button", name="Hide the chat").click()
    expect(chat).to_be_hidden()

    # The step panel is as wide as the person makes it, and stays so.
    before = side.bounding_box()
    assert before
    page.get_by_role("separator", name="Resize the step panel").focus()
    page.keyboard.press("ArrowLeft")
    page.keyboard.press("ArrowLeft")
    expect(side).to_have_js_property("offsetWidth", round(before["width"]) + 32)
    page.reload()
    expect(side).to_have_js_property("offsetWidth", round(before["width"]) + 32)

    # Esc on the chart closes the step; the chat comes back with the room.
    box(page, "greet").focus()
    page.keyboard.press("Escape")
    expect(side).to_have_count(0)
    expect(chat).to_be_visible()


def test_the_window_feels_like_a_window(page: Page) -> None:
    # Told by the Mac app that the toolbar is the title bar: room is left for the traffic lights.
    expect(page.get_by_label("Repo folder")).to_be_visible()
    address, _, place = page.url.partition("#")
    page.goto(f"{address}?chrome=mac#{place}")
    expect(page.locator("html")).to_have_attribute("data-chrome", "mac")
    expect(page.locator("header.top")).to_have_css("padding-left", "78px")
    # In the background, it looks it; brought back, it does not.
    page.evaluate("dispatchEvent(new Event('blur'))")
    expect(page.locator("html")).to_have_attribute("data-inactive", "")
    page.evaluate("dispatchEvent(new Event('focus'))")
    expect(page.locator("html")).not_to_have_attribute("data-inactive", "")
    # No browser menu on the interface; text fields keep theirs.
    shown = "e => e.dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true}))"
    assert page.locator("header.top").evaluate(shown) is False
    assert page.get_by_label("Repo folder").evaluate(shown) is True


def test_reject_and_local_changes(page: Page, repo: Path) -> None:
    begin(page, repo, "Change the greeting", "")
    page.get_by_role("button", name="Start", exact=True).click()
    side = page.get_by_label("Step", exact=True)
    side.get_by_role("button", name="Ask for a change").click()
    side.get_by_label("Ask for a change").fill("Say more")
    side.get_by_role("button", name="Send back").click()
    expect(page.get_by_label("Chat").get_by_text("Say more")).to_be_visible()
    page.wait_for_timeout(2000)  # the next draft has the same words as the first
    side.get_by_role("button", name="Accept").click()
    expect(page.locator("#saved")).to_have_text("Saved, not checked")
    (repo / "app.py").write_text("def greet():\n    return 'mine'\n")
    page.get_by_role("banner").get_by_role("button", name="Apply 1 of 2 steps").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_role("button", name="Apply to my folder").click()
    expect(dialog).to_contain_text("nothing was changed")
    expect(dialog).to_contain_text("Your own edits are in the way in: app.py.")
    expect(dialog.get_by_role("button", name="Try again")).to_be_visible()
    assert "mine" in (repo / "app.py").read_text()
    assert "'hi'" in (repo / "test_app.py").read_text()


def test_a_failed_check(page: Page, repo: Path) -> None:
    begin(page, repo, "break it")
    page.get_by_role("button", name="Automatic").click()
    page.get_by_role("button", name="Start", exact=True).click()
    says(page, "bad", "Passed", 60_000)
    expect(page.locator("#saved")).to_have_text("Safe copy passes its check")


FIELDS = """class Field:
    def load(self, value):
        return value


class Text(Field):
    pass


class Email(Text):
    pass
"""


def type_at_end(page: Page, code: Locator, text: str) -> None:
    code.click()
    page.keyboard.press(END)
    page.keyboard.type(text, delay=40)


def test_a_real_editor(page: Page, repo: Path) -> None:
    (repo / "fields.py").write_text(FIELDS, newline="\n")
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-q", "-m", "fields")
    begin(page, repo, "add a method", "")
    page.get_by_role("button", name="Start", exact=True).click()
    side = page.get_by_label("Step", exact=True)
    side.get_by_role("button", name="Accept").click()
    expect(side.get_by_role("heading", name="Use the method")).to_be_visible()

    page.keyboard.press("e")  # Edit
    expect(side.get_by_text("Code help is on.")).to_be_visible()
    code = side.get_by_label("Code of user.py")
    # Typeahead knows the method an earlier accepted step added, through two base classes.
    type_at_end(page, code, "field.sho")
    offered = page.locator(".cm-tooltip-autocomplete")
    expect(offered).to_contain_text("shout_loudly")
    page.wait_for_timeout(300)  # a list that just opened takes no Enter yet
    shot(page, "p45-editor-typeahead")
    page.keyboard.press("Enter")
    page.keyboard.type("(", delay=40)
    expect(page.locator(".cm-lsp-signature-tooltip")).to_contain_text("times")
    shot(page, "p45-editor-signature")
    page.keyboard.type("'x')", delay=40)

    # A wrong type is underlined as it is typed, and hovering says what a name is.
    expect(side.locator(".cm-lintRange-error").first).to_be_visible()
    page.keyboard.press("Escape")
    place = side.locator(".cm-line", has_text="shout_loudly").bounding_box()
    assert place
    for wiggle in range(10):  # new errors coming in close it, so move as a hand would
        page.mouse.move(place["x"] + 80 + wiggle % 2 * 4, place["y"] + 10)
        page.wait_for_timeout(700)
        if page.locator(".cm-tooltip-hover").count():
            break
    expect(page.locator(".cm-tooltip-hover").first).to_contain_text("loudly")
    shot(page, "p45-editor-hover")

    # Go to the definition: another file, read only. The code keeps the keyboard, so no click is
    # needed (on a Mac the hover note can still cover the code for a moment).
    page.mouse.move(5, 5)
    code.focus()
    page.keyboard.press(END)
    for _ in range(8):
        page.keyboard.press("ArrowLeft")
    page.keyboard.press("F12")
    peek = page.get_by_role("dialog", name="fields.py")
    expect(peek).to_contain_text("def shout_loudly")
    shot(page, "p45-editor-definition")
    peek.get_by_role("button", name="Close").click()
    page.keyboard.press("Escape")

    # Uses, then a new name, also in the file that is not open.
    code.focus()  # it keeps its place; a click could land on a hover note
    page.keyboard.press(END)
    for _ in range(8):
        page.keyboard.press("ArrowLeft")
    page.keyboard.press("Shift+F12")
    uses = side.get_by_role("region", name="Uses")
    expect(uses).to_contain_text("fields.py")
    uses.get_by_role("button", name="fields.py").first.click()
    expect(page.get_by_role("dialog", name="fields.py")).to_be_visible()
    page.get_by_role("dialog").get_by_role("button", name="Close").click()
    uses.get_by_role("button", name="Close").click()
    code.focus()
    page.keyboard.press(END)
    for _ in range(8):
        page.keyboard.press("ArrowLeft")
    page.keyboard.press("F2")
    side.get_by_label("New name").fill("shout_softly")
    side.get_by_role("button", name="Rename").click()
    expect(side.get_by_label("Code of fields.py")).to_contain_text("def shout_softly")
    expect(side.get_by_label("Code of user.py")).to_contain_text("field.shout_softly('x')")
    shot(page, "p45-editor-rename")

    # Leaving and coming back loses nothing.
    page.wait_for_timeout(700)
    page.reload()
    box(page, "user").click()
    side.get_by_role("button", name="Edit", exact=True).click()
    expect(side.get_by_label("Code of user.py")).to_contain_text("shout_softly")
    side.get_by_role("button", name="Accept with my edits").click()
    says(page, "check", "Done")
    page.get_by_role("button", name="Whole change", exact=True).click()
    whole = page.get_by_role("dialog")
    expect(whole).to_contain_text("shout_softly")
    shot(page, "p45-whole-change")


def test_no_language_server_is_said(page: Page, repo: Path) -> None:
    (repo / "notes.zig").write_text("const remember_this = 1;\n")
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-q", "-m", "zig")
    begin(page, repo, "ask me", "")
    page.get_by_role("button", name="Propose a change").click()
    own = page.get_by_role("dialog", name="Propose a change")
    own.get_by_label("Find a file").fill("notes")
    own.get_by_role("button", name="notes.zig").click()
    expect(own.get_by_text("names in the repo are offered instead")).to_be_visible()
    type_at_end(page, own.get_by_label("Code of notes.zig"), "const x = remem")
    expect(page.locator(".cm-tooltip-autocomplete")).to_contain_text("remember_this")
    page.keyboard.press("Enter")
    own.get_by_label("Name of your step").fill("Remember")
    shot(page, "p45-own-step")
    own.get_by_role("button", name="Add as my step").click()
    says(page, "own-1", "Done")
    expect(page.get_by_label("Step", exact=True)).to_contain_text("Yours")


def test_undo_an_accept(page: Page, repo: Path) -> None:
    begin(page, repo, "Change the greeting", "")
    page.get_by_role("button", name="Start", exact=True).click()
    side = page.get_by_label("Step", exact=True)
    expect(side.get_by_role("heading", name="Change the greeting")).to_be_visible()
    expect(side.get_by_role("button", name="Accept")).to_be_enabled()
    page.keyboard.press("Shift+A")
    with page.expect_response(re.compile("/undo")) as undone:
        page.get_by_role("button", name="Undo", exact=True).click()
    assert undone.value.status == 200, undone.value.text()
    expect(box(page, "greet")).to_contain_text("Needs your review")
    side.get_by_role("button", name="Ask about this step").click()
    side.get_by_label("Ask about this step").fill("Why hello?")
    side.get_by_role("button", name="Ask", exact=True).click()
    expect(page.get_by_role("button", name="About: Change the greeting")).to_be_visible()
    expect(box(page, "greet")).to_contain_text("Needs your review")  # a question decides nothing


def test_an_edit_shows_everything_it_caused(page: Page, shop: Path) -> None:
    begin(page, shop, "Add a refund limit")
    page.get_by_role("button", name="Automatic").click()
    page.get_by_role("button", name="Start", exact=True).click()
    says(page, "note", "Passed", 90_000)
    says(page, "check", "Passed", 30_000)
    page.get_by_role("button", name="Approve each step").click()
    box(page, "rule").click()
    side = page.get_by_label("Step", exact=True)
    side.get_by_role("button", name="Edit", exact=True).click()
    code = side.get_by_label("Code of check.py")
    code.get_by_text("return amount").click()
    page.keyboard.press("End")
    page.keyboard.type(", 'Too big'")
    page.keyboard.press("Escape")
    side.get_by_role("button", name="Apply edit").click()
    expect(page.locator("#saved")).to_contain_text("The last good version is kept")
    accept = side.get_by_role("button", name="Accept edit and 2 changes")
    expect(accept).to_be_enabled()
    expect(side.get_by_text("your unsent edit was dropped")).to_have_count(0)
    expect(side).to_contain_text("was accepted")
    expect(side).to_contain_text("Fix the payout job")
    expect(page.get_by_role("button", name="1 step needs you")).to_be_visible()
    expect(box(page, "payout")).to_contain_text("Added by your edit")
    shot(page, "p45-redo")
    side.get_by_role("button", name="Undo all").click()
    expect(box(page, "payout")).to_have_count(0)
    expect(page.locator("#saved")).to_have_text("Safe copy passes its check")
    box(page, "rule").click()
    side.get_by_role("button", name="Edit", exact=True).click()
    code.get_by_text("return amount").click()
    page.keyboard.press("End")
    page.keyboard.type(", 'Too big'")
    page.keyboard.press("Escape")
    side.get_by_role("button", name="Apply edit").click()
    side.get_by_role("button", name="Accept edit and 2 changes").click()
    expect(page.locator("#saved")).to_have_text("Safe copy passes its check")
    shot(page, "p45-redo-accepted")


def test_the_plan_is_edited_on_the_map(page: Page, repo: Path) -> None:
    begin(page, repo, "Change the greeting", "")
    expect(box(page, "shout")).to_be_visible()
    page.get_by_role("button", name="Change the plan for Change the greeting").click()
    menu = page.get_by_role("dialog")
    expect(menu).to_contain_text("Needed by Add a shout")
    menu.get_by_label("Keep these, without it").check()
    menu.get_by_role("button", name="Take out of the plan").click()
    expect(box(page, "greet")).to_have_count(0)
    page.get_by_role("button", name="Undo plan edit").click()
    expect(box(page, "greet")).to_be_visible()
    page.get_by_role("button", name="Change the plan for Add a shout").click()
    page.get_by_role("dialog").get_by_role("button", name="Move to later").click()
    says(page, "shout", "Later")
    page.get_by_role("button", name="Change the plan for Add a shout").click()
    page.get_by_role("dialog").get_by_role("button", name="Bring back").click()
    page.get_by_role("button", name="Add a step").click()
    page.get_by_label("What it does").fill("Write it down")
    page.get_by_label("File", exact=True).fill("notes.md")
    page.get_by_role("button", name="Add it").click()
    expect(box(page, "my-write-it-down-1")).to_be_visible()


def test_delete_a_task_after_asking(page: Page, repo: Path) -> None:
    begin(page, repo, "ask me", "")
    expect(box(page, "tone")).to_be_visible()
    page.get_by_role("link", name="All tasks").click()
    page.get_by_role("button", name="Delete ask me").click()
    asked = page.get_by_role("dialog")
    asked.get_by_role("button", name="Keep it").click()
    page.get_by_role("button", name="Delete ask me").click()
    asked.get_by_role("button", name="Delete it").click()
    expect(page.get_by_role("heading", name="Your tasks")).to_have_count(0)
    assert "stepwise" not in run_git(repo, "branch", "--all")


def test_a_missing_check_program_is_named(page: Page, repo: Path, tmp_path: Path) -> None:
    tool = tmp_path / "tools" / ("mytool.exe" if sys.platform == "win32" else "mytool")
    tool.parent.mkdir()
    tool.write_bytes(b"")
    open_repo(page, repo)
    page.get_by_label("Build and test").fill("mytool test")
    expect(page.get_by_text("mytool was not found on this computer.")).to_be_visible()
    page.get_by_label("Where mytool is").fill(str(tool))
    page.get_by_role("button", name="Use it", disabled=False).click()
    expect(page.get_by_text("was not found")).to_have_count(0)
    expect(page.get_by_label("Agent").get_by_text("Claude Code")).to_be_visible()


def test_decisions_no_step_hangs_from_are_one_node(page: Page, repo: Path) -> None:
    begin(page, repo, "a plan with notes", "")
    fold = page.locator('[data-fold="fold:decisions"]')
    expect(fold).to_contain_text("5 decisions")
    expect(page.locator(".decided")).to_have_count(0)
    expect(box(page, "n0")).to_be_visible()
    shot(page, "p46-decisions-folded")
    fold.click()
    side = page.get_by_label("Step", exact=True)
    expect(side).to_contain_text("Decision 1 of 5")
    side.get_by_role("navigation", name="All decisions").get_by_role(
        "button", name="Glue role name"
    ).click()
    expect(side).to_contain_text("Decision 3 of 5")
    expect(fold).to_have_class(re.compile(r"\bn-sel\b"))
    shot(page, "p46-decisions-open")


@pytest.mark.parametrize("count", [5, 20, 60])
def test_who_must_act_is_clear_at_any_size(page: Page, repo: Path, count: int) -> None:
    begin(page, repo, f"big plan of {count}", "")
    expect(box(page, f"s{count - 1}")).to_be_attached()
    expect(page.locator(".node.n-turn")).to_have_count(0)
    shot(page, f"p45-graph-{count}-ready")
    page.get_by_role("button", name="Start", exact=True).click()
    expect(page.locator(".node.n-turn")).to_have_count(1)
    expect(box(page, "s0")).to_contain_text("Needs your review")
    page.get_by_role("button", name="1 step needs you").click()
    expect(box(page, "s0")).to_be_in_viewport()
    assert page.locator(".decided").count() == count // 4  # each drives a step, so each is shown
    shot(page, f"p45-graph-{count}-dark")
    page.keyboard.press("ControlOrMeta+,")  # the theme is in Settings
    page.get_by_role("group", name="Theme", exact=True).get_by_role("button", name="Light").click()
    page.keyboard.press("Escape")
    expect(box(page, "s0")).to_be_visible()
    shot(page, f"p45-graph-{count}-light")
    page.reload()
    expect(page.locator("html")).to_have_attribute("data-theme", "light")  # remembered


def test_a_pasted_plan_is_shown_first_and_becomes_boxes(page: Page, repo: Path) -> None:
    page.get_by_label("Repo folder").fill(str(repo))
    page.get_by_role("button", name="Open").click()
    page.get_by_label("Build and test").fill(CHECK)
    page.get_by_role("button", name="Use these").click()
    words = page.get_by_label("What do you want to change?")
    words.fill("Just a small change")
    page.get_by_role("button", name="Plan it").wait_for()
    pasted = (
        "# Greet\n\n## Open questions\n- Which mark?\n\n## Plan\n"
        "1. Change the greeting in app.py and test_app.py\n2. Add a shout in shout.py, after step 1"
    )
    words.fill(pasted)
    # WebKit can drop a fill that lands mid-render; a person would retype.
    if words.input_value() != pasted:
        words.fill(pasted)
    expect(words).to_have_value(pasted)
    offer = page.get_by_role("group", name="Your plan")
    expect(offer).to_contain_text("2 steps, 1 question")
    expect(offer.get_by_role("listitem").nth(1)).to_contain_text("after 1")
    offer.get_by_role("checkbox").uncheck()
    expect(page.get_by_role("button", name="Plan it")).to_be_visible()
    offer.get_by_role("checkbox").check()
    shot(page, "p6-paste")
    page.get_by_role("button", name="Use this plan").click()

    side = page.get_by_label("Step", exact=True)
    expect(side).to_contain_text("Which mark?")
    expect(page.locator("button[data-step^=change-the-greeting]")).to_contain_text("Planned")
    page.get_by_label("Your own answer").fill("!")
    side.get_by_role("button", name="Answer", exact=True).click()
    # The answer must be in before Start, or the step waits for it and is never written.
    # Answered, the question joins the plan's other decision in one node, and still says its answer.
    fold = page.locator('[data-fold="fold:decisions"]')
    expect(fold).to_contain_text("2 decisions")
    fold.click()
    expect(side).to_contain_text("!")
    page.get_by_role("button", name="Start", exact=True).click()
    greeting = page.locator("button[data-step^=change-the-greeting]")
    expect(greeting).to_contain_text("Needs your review")
    greeting.click()
    expect(side).to_contain_text("From your plan")
    shot(page, "p6-paste-boxes")


def test_a_pull_request_is_pushed_only_when_pressed(page: Page, repo: Path, tmp_path: Path) -> None:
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

    # Once everything is accepted, the pull request is what is left to decide.
    expect(box(page, "pr")).to_contain_text("Ready to make")
    box(page, "pr").click()
    expect(side.get_by_label("Branch")).to_have_value(re.compile("change-the-greeting"))
    expect(side).to_contain_text("By Ann Example <ann@localhost>")
    side.get_by_label("Title").fill("Say hello")
    side.get_by_label("Branch").fill("hello")
    shot(page, "p6-pr")
    side.get_by_role("button", name="Make the branch").click()
    push = side.get_by_role("button", name="Push to origin")
    expect(push).to_be_visible()
    expect(side).to_contain_text(str(there))
    assert "hello" in run_git(repo, "branch", "--list", "hello")
    assert run_git(there, "branch", "--list", "hello") == ""
    shot(page, "p6-pr-branch")
    side.get_by_label("Title").fill("Other words")  # what is not on the branch cannot be sent
    expect(push).to_have_count(0)
    side.get_by_label("Title").fill("Say hello")
    push.click()
    expect(side).to_contain_text("Pushed.")
    assert "Say hello" in run_git(there, "log", "-1", "--format=%s", "hello")
    says(page, "pr", "Pushed")
    shot(page, "p6-pr-pushed")

    # A comment on it opens the step it is about.
    side.get_by_role("button", name="Paste a review comment").click()
    side.get_by_label("Paste a review comment").fill("shout.py: too loud, nothing else")
    side.get_by_role("button", name="Send to the agent").click()
    expect(side.get_by_role("heading", name="Add a shout")).to_be_visible()


def test_the_review_command_is_set_in_settings_and_run_only_when_pressed(
    page: Page, repo: Path, tmp_path: Path
) -> None:
    there = tmp_path / "there.git"
    run_git(tmp_path, "init", "-q", "--bare", "-b", "main", str(there))
    run_git(repo, "remote", "add", "origin", str(there))
    run_git(repo, "config", "user.name", "Ann Example")
    run_git(repo, "config", "user.email", "ann@localhost")
    run_git(repo, "push", "-q", "origin", "main")
    marker = tmp_path / "ran.txt"
    tool = tmp_path / "tool.py"
    tool.write_text(
        f"import sys\nopen({str(marker)!r}, 'a').write('x')\n"
        "print('posted https://review.example/reviews/7')\nsys.exit(0)\n"
    )

    page.get_by_role("button", name="Settings").click()
    command = page.get_by_label("Review command, one argument per line", exact=True)
    command.fill("{nope}")
    command.blur()
    expect(page.get_by_role("alert")).to_contain_text("{nope}")  # a refusal is shown, per field
    command.fill(f"{sys.executable}\n{tool}\n{{branch}}")
    command.blur()
    expect(page.get_by_text("Saved.", exact=True)).to_be_visible()
    page.get_by_label("Review button label", exact=True).fill("Send for review")
    page.get_by_label("Review button label", exact=True).blur()
    page.get_by_label("Review command timeout, in seconds", exact=True).fill("60")
    page.get_by_label("Review command timeout, in seconds", exact=True).blur()
    page.keyboard.press("Escape")

    begin(page, repo, "Change the greeting to hello and add a shout")
    page.get_by_role("button", name="Start", exact=True).click()
    side = page.get_by_label("Step", exact=True)
    expect(side.get_by_role("heading", name="Change the greeting")).to_be_visible()
    side.get_by_role("button", name="Accept").click()
    expect(side.get_by_role("heading", name="Add a shout")).to_be_visible()
    side.get_by_role("button", name="Accept").click()
    box(page, "pr").click()
    expect(side.get_by_role("button", name="Send for review")).to_have_count(0)  # no branch yet
    side.get_by_label("Branch").fill("hello")
    side.get_by_role("button", name="Make the branch").click()
    button = side.get_by_role("button", name="Send for review")
    expect(button).to_be_visible()
    assert not marker.exists()  # nothing ran by itself
    button.click()
    expect(side).to_contain_text("Exit code 0")
    expect(side.get_by_role("link", name="https://review.example/reviews/7")).to_be_visible()
    assert marker.read_text() == "x"
    side.get_by_text("Output", exact=True).click()
    expect(side.locator("pre.output")).to_contain_text("posted")


@pytest.mark.parametrize("word", ["moin", "broken"])
def test_an_edited_decision_is_accepted_or_undone_where_it_was_edited(
    page: Page, repo: Path, word: str
) -> None:
    begin(page, repo, "Change the greeting to hello and add a shout")
    page.get_by_role("button", name="Start", exact=True).click()
    side = page.get_by_label("Step", exact=True)
    expect(side.get_by_role("heading", name="Change the greeting")).to_be_visible()
    side.get_by_role("button", name="Accept").click()
    expect(side.get_by_role("heading", name="Add a shout")).to_be_visible()
    page.get_by_role("button", name="Decision: Say hello").click()
    side.get_by_role("button", name="Change this decision").click()
    side.get_by_label("Your own answer").fill(word)
    side.get_by_role("button", name="Change the answer").click()
    page.get_by_role("button", name="1 step needs you").click()
    expect(box(page, "word")).to_have_class(re.compile(r"\bn-turn\b"))
    accept = side.get_by_role("button", name="Accept edit and 2 changes")
    expect(accept).to_be_enabled()
    expect(side).to_contain_text(f"'{word}'")
    shot(page, f"p6-decision-edit-{word}")
    accept.click()
    if word == "moin":
        expect(page.locator("#saved")).to_have_text("Safe copy passes its check")
        expect(box(page, "word")).to_have_class(re.compile("decided"))
        return
    expect(side).to_contain_text("Why")
    expect(side.locator(".output").first).to_contain_text("broken")
    side.get_by_role("button", name="Undo all").click()
    expect(box(page, "word")).to_have_attribute("title", re.compile("hello"))
    expect(page.locator("#saved")).to_have_text("Safe copy passes its check")


def test_settings_open_from_home_and_by_shortcut(page: Page) -> None:
    page.get_by_role("button", name="Settings").click()
    expect(page.get_by_role("heading", name="Settings", level=1)).to_be_visible()
    shot(page, "settings")
    page.keyboard.press("Escape")
    expect(page.get_by_role("heading", name="Choose a repo")).to_be_visible()
    page.keyboard.press("ControlOrMeta+,")
    expect(page.get_by_role("heading", name="Settings", level=1)).to_be_visible()
    page.keyboard.press("ControlOrMeta+,")  # the same keys close it again
    expect(page.get_by_role("heading", name="Choose a repo")).to_be_visible()


def test_the_theme_is_changed_at_once_and_kept(page: Page) -> None:
    page.get_by_role("button", name="Settings").click()
    theme = page.get_by_role("group", name="Theme", exact=True)
    theme.get_by_role("button", name="Light").click()
    expect(page.locator("html")).to_have_attribute("data-theme", "light")
    expect(page.get_by_text("Saved.", exact=True)).to_be_visible()
    page.reload()
    expect(page.locator("html")).to_have_attribute("data-theme", "light")
    expect(page.get_by_role("heading", name="Settings", level=1)).to_be_visible()  # stays here
    theme.get_by_role("button", name="Dark").click()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")


def test_a_field_is_saved_and_a_refusal_is_shown(page: Page) -> None:
    page.get_by_role("button", name="Settings").click()
    model = page.get_by_label("Model", exact=True)
    model.fill("some-model")
    model.blur()
    expect(page.get_by_text("Saved.", exact=True)).to_be_visible()
    page.reload()
    expect(page.get_by_role("heading", name="Settings", level=1)).to_be_visible()  # stays here
    expect(page.get_by_label("Model", exact=True)).to_have_value("some-model")
    page.get_by_role("button", name="Reset to default for model").click()
    expect(page.get_by_label("Model", exact=True)).to_have_value("")

    args = page.get_by_label("Extra command-line arguments, one per line", exact=True)
    args.fill("--dangerously-skip-permissions")
    args.blur()
    expect(page.get_by_role("alert")).not_to_have_text("")  # what the server said, whatever it is
    expect(args).to_have_value("--dangerously-skip-permissions")  # kept, so it can be fixed


def test_the_log_is_shown(page: Page) -> None:
    page.get_by_role("button", name="Settings").click()
    page.get_by_label("How much to log", exact=True).select_option("DEBUG")
    expect(page.get_by_text("Saved.", exact=True)).to_be_visible()
    log = page.get_by_role("log", name="Log")
    page.get_by_label("Show only this level and up", exact=True).select_option("DEBUG")
    expect(log.locator(".entry").first).to_be_visible()
    page.get_by_label("Show only this level and up", exact=True).select_option("ERROR")
    expect(page.get_by_role("button", name="Copy all")).to_be_visible()


def test_a_diagnostics_file_is_made_and_named(page: Page) -> None:
    page.get_by_role("button", name="Settings").click()
    page.get_by_label("Include the full task history").check()
    page.get_by_role("button", name="Make a diagnostics file").click()
    made = page.get_by_role("status").filter(has_text="Made")
    expect(made).to_contain_text("diagnostics")
    expect(made.get_by_role("button", name="Open folder")).to_be_visible()


def waiting(tmp_path: Path) -> list[str]:
    folder = tmp_path / "home" / "inbox"
    return sorted(entry.name for entry in folder.iterdir()) if folder.exists() else []


def test_a_task_from_the_command_line_fills_the_form(
    page: Page, repo: Path, tmp_path: Path
) -> None:
    inbox.write(tmp_path / "home", repo, "Change the greeting to hello", False)
    # The repo's commands have not been confirmed yet, and that step stays.
    note = page.get_by_role("status")
    expect(note).to_contain_text("A task arrived from the command line. Confirm these commands")
    page.get_by_label("Build and test").fill(CHECK)
    page.get_by_role("button", name="Use these").click()
    expect(page.get_by_label("What do you want to change?")).to_have_value(
        "Change the greeting to hello"
    )
    expect(note).to_have_text(
        "Nothing has run. stepwise new only filled this in. Read it, change it if you like, then"
        " press Plan it."
    )
    shot(page, "from-the-command-line")
    assert len(waiting(tmp_path)) == 1  # nothing started, and it is still there
    page.get_by_role("button", name="Plan it").click()
    expect(box(page, "goal")).to_be_visible()
    for _ in range(50):  # the page tells Stepwise as it goes on to the task
        if not waiting(tmp_path):
            break
        page.wait_for_timeout(100)
    assert waiting(tmp_path) == []  # starting it finished the request


def test_a_plan_from_the_command_line(page: Page, repo: Path, tmp_path: Path) -> None:
    plan = "## Plan\n1. Change the greeting in app.py\n2. Add a shout in shout.py, after step 1"
    inbox.write(tmp_path / "home", repo, plan, True)
    page.get_by_label("Build and test").fill(CHECK)
    page.get_by_role("button", name="Use these").click()
    expect(page.get_by_role("group", name="Your plan")).to_contain_text("2 steps")
    expect(page.get_by_role("status")).to_have_text(
        "Nothing has run. stepwise new only filled this in. Read the plan, change it if you like,"
        " then press Use this plan."
    )

    # Choosing another repo does not throw the request away: it waits as the banner.
    page.get_by_role("button", name="Other repo").click()
    banner = page.get_by_role("group", name="A task is waiting")
    expect(banner).to_contain_text(repo.name)
    assert len(waiting(tmp_path)) == 1


def test_a_task_does_not_replace_what_is_being_typed(
    page: Page, repo: Path, tmp_path: Path
) -> None:
    open_repo(page, repo)
    page.get_by_label("Build and test").fill(CHECK)
    page.get_by_role("button", name="Use these").click()
    words = page.get_by_label("What do you want to change?")
    words.fill("My own half-written task")
    inbox.write(tmp_path / "home", repo, "From the agent", False)
    banner = page.get_by_role("group", name="A task is waiting")
    expect(banner).to_contain_text("A task is waiting from the command line")
    expect(words).to_have_value("My own half-written task")
    assert len(waiting(tmp_path)) == 1
    banner.get_by_role("button", name="Dismiss").click()
    expect(banner).to_have_count(0)
    page.wait_for_timeout(2_500)  # a look or two later, it does not come back
    assert waiting(tmp_path) == []
    expect(banner).to_have_count(0)
    expect(words).to_have_value("My own half-written task")

    # Use it does replace, when the person says so.
    inbox.write(tmp_path / "home", repo, "From the agent again", False)
    banner.get_by_role("button", name="Use it").click()
    expect(page.get_by_label("What do you want to change?")).to_have_value("From the agent again")
    expect(page.get_by_role("heading", name="A task arrived from the command line")).to_be_visible()
    expect(page.get_by_role("status")).to_contain_text("Nothing has run.")


def test_commands_from_the_command_line_still_need_use_these(
    page: Page, repo: Path, tmp_path: Path
) -> None:
    inbox.write(
        tmp_path / "home",
        repo,
        "Change the greeting to hello",
        False,
        setup="",
        check=CHECK,
        mode="automatic",
    )
    check = page.get_by_label("Build and test")
    expect(check).to_have_value(CHECK)  # not the guess, python -m pytest
    expect(page.get_by_label("Set up")).to_have_value("")
    expect(page.get_by_text("From the command line", exact=True)).to_have_count(2)
    expect(page.get_by_role("status")).to_contain_text("The command line filled them in")
    shot(page, "commands-from-the-command-line")
    page.wait_for_timeout(2_500)  # a look or two later, it still waits for the person
    expect(page.get_by_role("button", name="Use these")).to_be_visible()
    expect(page.get_by_label("What do you want to change?")).to_have_count(0)
    check.fill(CHECK + " ")
    expect(page.get_by_text("From the command line", exact=True)).to_have_count(1)  # now yours
    check.fill(CHECK)
    page.get_by_role("button", name="Use these").click()
    note = page.get_by_role("status")
    expect(note).to_contain_text("It starts in Automatic")
    page.get_by_role("button", name="Plan it").click()
    expect(box(page, "goal")).to_be_visible()
    group = page.get_by_role("group", name="How code is accepted")
    expect(group.get_by_role("button", name="Automatic")).to_have_attribute("aria-pressed", "true")


def test_commands_that_differ_from_the_confirmed_ones_are_asked_again(
    page: Page, repo: Path, tmp_path: Path
) -> None:
    open_repo(page, repo)
    page.get_by_label("Build and test").fill(CHECK)
    page.get_by_role("button", name="Use these").click()
    expect(page.get_by_label("What do you want to change?")).to_be_visible()
    page.get_by_role("button", name="Other repo").click()
    inbox.write(tmp_path / "home", repo, "Same commands", False, check=CHECK, mode="approve")
    # The same commands as confirmed: straight to the task, and the mode is said.
    expect(page.get_by_label("What do you want to change?")).to_have_value("Same commands")
    expect(page.get_by_role("status")).to_contain_text("It starts in Approve each step")
    page.get_by_role("button", name="Discard it").click()
    inbox.write(tmp_path / "home", repo, "Other commands", False, check="make test")
    expect(page.get_by_label("Build and test")).to_have_value("make test")
    expect(page.get_by_role("button", name="Use these")).to_be_visible()


def test_a_request_waits_while_a_chat_message_is_half_written(
    page: Page, repo: Path, tmp_path: Path
) -> None:
    begin(page, repo, "Change the greeting to hello and add a shout")
    expect(box(page, "goal")).to_be_visible()
    chat = page.get_by_role("region", name="Chat").get_by_role("textbox")
    chat.fill("half a thought")
    inbox.write(tmp_path / "home", repo, "From the agent", False)
    page.wait_for_timeout(4500)  # two looks at the inbox
    expect(chat).to_have_value("half a thought")
    chat.fill("")
    expect(page.get_by_label("What do you want to change?")).to_have_value("From the agent")


def test_a_request_brings_the_person_home_from_anywhere(
    page: Page, repo: Path, tmp_path: Path
) -> None:
    begin(page, repo, "Change the greeting to hello and add a shout")
    expect(box(page, "goal")).to_be_visible()
    inbox.write(tmp_path / "home", repo, "From the agent, while a task was open", False)
    words = page.get_by_label("What do you want to change?")
    expect(words).to_have_value("From the agent, while a task was open")
    expect(page.get_by_role("status")).to_contain_text("Nothing has run.")
    assert len(waiting(tmp_path)) == 1

    page.keyboard.press("ControlOrMeta+,")
    expect(page.get_by_role("heading", name="Settings")).to_be_visible()
    inbox.write(tmp_path / "home", repo, "From the agent, while Settings was open", False)
    # Home shows the oldest that waits, which is the first one, still there.
    expect(words).to_have_value("From the agent, while a task was open")
    page.get_by_role("button", name="Discard it").click()
    expect(words).to_have_value("From the agent, while Settings was open")
