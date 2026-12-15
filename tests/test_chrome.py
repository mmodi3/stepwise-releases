"""The Mac title bar, with a pretend AppKit: what is asked of the window, and that a refusal is
only logged. The real thing can only be seen on a Mac."""

import logging
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest

from stepwise_app import chrome


class Rect:
    def __init__(self, x: float, y: float, w: float, h: float) -> None:
        self.origin = SimpleNamespace(x=x, y=y)
        self.size = SimpleNamespace(width=w, height=h)


class View:
    def __init__(self, frame: Rect, parent: "View | None" = None) -> None:
        self._frame = frame
        self._parent = parent

    def frame(self) -> Rect:
        return self._frame

    def superview(self) -> "View | None":
        return self._parent

    def setFrame_(self, frame: Rect) -> None:
        self._frame = frame

    def setFrameOrigin_(self, origin: Any) -> None:
        self._frame.origin = origin


class Window:
    def __init__(self) -> None:
        self.asked: list[tuple[str, object]] = []
        container = View(Rect(0, 892, 1440, 28))
        bar = View(Rect(0, 0, 1440, 28), container)
        self.buttons = [View(Rect(7 + 20 * n, 6, 14, 16), bar) for n in range(3)]
        self.container = container

    def setTitlebarAppearsTransparent_(self, value: bool) -> None:
        self.asked.append(("transparent", value))

    def setTitleVisibility_(self, value: int) -> None:
        self.asked.append(("title", value))

    def styleMask(self) -> int:
        return 0b1111

    def setStyleMask_(self, value: int) -> None:
        self.asked.append(("mask", value))

    def standardWindowButton_(self, kind: int) -> View:
        return self.buttons[kind]

    def frame(self) -> Rect:
        return Rect(0, 0, 1440, 920)


class Centre:
    def __init__(self) -> None:
        self.watched: list[tuple[str, Callable[[object], None]]] = []

    def addObserverForName_object_queue_usingBlock_(
        self, name: str, _on: object, _queue: object, block: Callable[[object], None]
    ) -> None:
        self.watched.append((name, block))


def fake_kit(centre: Centre) -> Any:
    return SimpleNamespace(
        NSWindowTitleHidden=1,
        NSWindowStyleMaskFullSizeContentView=1 << 15,
        NSWindowCloseButton=0,
        NSWindowMiniaturizeButton=1,
        NSWindowZoomButton=2,
        NSWindowDidResizeNotification="resize",
        NSWindowDidExitFullScreenNotification="full screen ended",
        NSNotificationCenter=SimpleNamespace(defaultCenter=lambda: centre),
    )


@pytest.fixture
def mac(monkeypatch: pytest.MonkeyPatch) -> Centre:
    centre = Centre()
    monkeypatch.setattr(chrome.sys, "platform", "darwin")
    monkeypatch.setattr(chrome, "modules", lambda: (fake_kit(centre), SimpleNamespace()))
    return centre


def now(work: Callable[[], None]) -> None:
    work()


def test_nothing_changes_off_a_mac(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(chrome.sys, "platform", "linux")
    asked = Window()
    assert not chrome.unify(SimpleNamespace(native=asked), now)
    assert asked.asked == []


def test_the_toolbar_becomes_the_title_bar(mac: Centre) -> None:
    window = Window()
    assert chrome.unify(SimpleNamespace(native=window), now)
    assert ("transparent", True) in window.asked
    assert ("title", 1) in window.asked
    assert ("mask", 0b1111 | 1 << 15) in window.asked
    # The traffic lights are centred in the 52 point toolbar, 20 points apart.
    assert window.container.frame().size.height == chrome.TOOLBAR
    assert [button.frame().origin.x for button in window.buttons] == [20, 40, 60]
    assert {button.frame().origin.y for button in window.buttons} == {(52 - 16) / 2}
    # AppKit moves them back after a resize, so they are placed again.
    assert [name for name, _ in mac.watched] == ["resize", "full screen ended"]
    window.buttons[0].setFrameOrigin_(SimpleNamespace(x=7, y=6))
    mac.watched[0][1](None)
    assert window.buttons[0].frame().origin.x == 20


def test_a_refusal_leaves_the_title_bar_and_is_logged(
    mac: Centre, caplog: pytest.LogCaptureFixture
) -> None:
    window = Window()

    def no(_value: bool) -> None:
        raise RuntimeError("not today")

    window.setTitlebarAppearsTransparent_ = no  # pyright: ignore[reportAttributeAccessIssue]
    with caplog.at_level(logging.INFO, logger="stepwise_app.chrome"):
        assert chrome.unify(SimpleNamespace(native=window), now)
    assert "the title bar is left as it is: not today" in caplog.text
    assert window.asked == []


def test_without_appkit_nothing_is_asked(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(chrome.sys, "platform", "darwin")

    def missing() -> tuple[Any, Any]:
        raise ImportError("No module named 'AppKit'")

    monkeypatch.setattr(chrome, "modules", missing)
    with caplog.at_level(logging.INFO, logger="stepwise_app.chrome"):
        assert not chrome.unify(SimpleNamespace(native=Window()), now)
        assert not chrome.unify(SimpleNamespace(native=None), now)
    assert "No module named 'AppKit'" in caplog.text
    assert "the window is not made yet" in caplog.text


@pytest.mark.parametrize(
    ("given", "wanted"),
    [
        ("http://127.0.0.1:5000/#secret", "http://127.0.0.1:5000/?chrome=mac#secret"),
        ("http://127.0.0.1:5000/?a=1#secret", "http://127.0.0.1:5000/?a=1&chrome=mac#secret"),
        ("http://127.0.0.1:5000/", "http://127.0.0.1:5000/?chrome=mac"),
    ],
)
def test_the_page_is_told(given: str, wanted: str) -> None:
    assert chrome.with_chrome(given) == wanted


# Bringing the window forward (stepwise_app.window.activate), with the same pretend AppKit.


class Front:
    """A pretend NSApplication and NSWindow, saying what was asked of them, in order."""

    def __init__(self, minimized: bool) -> None:
        self.asked: list[str] = []
        self.minimized = minimized

    # NSApplication
    def unhide_(self, _sender: object) -> None:
        self.asked.append("unhide")

    def activateIgnoringOtherApps_(self, value: bool) -> None:
        self.asked.append(f"activate {value}")

    # NSWindow
    def isMiniaturized(self) -> bool:
        return self.minimized

    def deminiaturize_(self, _sender: object) -> None:
        self.asked.append("restore")
        self.minimized = False

    def makeKeyAndOrderFront_(self, _sender: object) -> None:
        self.asked.append("key and front")


def front_kit(front: Front) -> Any:
    return SimpleNamespace(NSApplication=SimpleNamespace(sharedApplication=lambda: front))


@pytest.mark.parametrize("minimized", [True, False])
def test_the_window_is_brought_forward_on_the_main_thread(
    monkeypatch: pytest.MonkeyPatch, minimized: bool
) -> None:
    from stepwise_app import window

    front = Front(minimized)
    later: list[Callable[[], None]] = []
    helper = SimpleNamespace(callAfter=later.append)
    monkeypatch.setattr(chrome, "modules", lambda: (front_kit(front), helper))
    assert window.activate(SimpleNamespace(native=front))
    assert front.asked == []  # nothing until the main thread runs it
    [work] = later
    work()
    restored = ["restore"] if minimized else []
    assert front.asked == ["unhide", *restored, "key and front", "activate True"]


def test_on_a_mac_bring_forward_uses_appkit(monkeypatch: pytest.MonkeyPatch) -> None:
    from stepwise_app import window

    front = Front(False)
    monkeypatch.setattr(window.sys, "platform", "darwin")
    monkeypatch.setattr(
        chrome, "modules", lambda: (front_kit(front), SimpleNamespace(callAfter=now))
    )
    pywebview = SimpleNamespace(native=front, restore=lambda: front.asked.append("pywebview"))
    window._bring_forward(pywebview)  # pyright: ignore[reportPrivateUsage]
    assert front.asked == ["unhide", "key and front", "activate True"]


def test_a_refusal_to_come_forward_is_logged_and_the_rest_tried(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from stepwise_app import window

    front = Front(False)

    def no(_sender: object) -> None:
        raise RuntimeError("not now")

    front.makeKeyAndOrderFront_ = no  # pyright: ignore[reportAttributeAccessIssue]
    monkeypatch.setattr(chrome, "modules", lambda: (front_kit(front), SimpleNamespace()))
    with caplog.at_level(logging.INFO, logger="stepwise_app.window"):
        assert window.activate(SimpleNamespace(native=front), now)
    assert "could not bring the window forward (order front): not now" in caplog.text
    assert front.asked == ["unhide", "activate True"]


def test_without_appkit_or_a_window_nothing_is_asked(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from stepwise_app import window

    def missing() -> tuple[Any, Any]:
        raise ImportError("No module named 'AppKit'")

    monkeypatch.setattr(chrome, "modules", missing)
    with caplog.at_level(logging.INFO, logger="stepwise_app.window"):
        assert not window.activate(SimpleNamespace(native=Front(False)), now)
        assert not window.activate(SimpleNamespace(native=None), now)
    assert "No module named 'AppKit'" in caplog.text
    assert "the window is not made yet" in caplog.text


def test_off_a_mac_pywebview_restores_and_shows(monkeypatch: pytest.MonkeyPatch) -> None:
    from stepwise_app import window

    asked: list[str] = []
    monkeypatch.setattr(window.sys, "platform", "win32")
    window._bring_forward(  # pyright: ignore[reportPrivateUsage]
        SimpleNamespace(restore=lambda: asked.append("restore"), show=lambda: asked.append("show"))
    )
    assert asked == ["restore", "show"]
