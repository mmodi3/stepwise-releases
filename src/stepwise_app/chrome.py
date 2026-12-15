"""On a Mac the page's own toolbar is the title bar: no grey strip above it, the traffic lights
sit in the toolbar, and the toolbar moves the window. Anywhere else nothing changes.

Everything here is guarded: if AppKit is missing or says no, the normal title bar stays and the
reason goes to the log at INFO.
"""

import importlib
import logging
import sys
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)

TOOLBAR = 52
"""Height of the page's toolbar, in points: the traffic lights are centred in it."""
LIGHTS_X = 20
"""Where the first traffic light starts, from the window's left edge."""
LIGHTS_GAP = 20
"""From the start of one traffic light to the start of the next."""


def modules() -> tuple[Any, Any]:
    """AppKit and PyObjC's AppHelper, there only on a Mac."""
    return importlib.import_module("AppKit"), importlib.import_module("PyObjCTools.AppHelper")


def place_lights(window: Any, kit: Any) -> None:
    """Centres the close, minimise and zoom buttons in the toolbar's height."""
    buttons = [
        window.standardWindowButton_(kind)
        for kind in (kit.NSWindowCloseButton, kit.NSWindowMiniaturizeButton, kit.NSWindowZoomButton)
    ]
    if any(button is None for button in buttons):
        return
    close = buttons[0]
    container = close.superview().superview()  # the title bar's container view
    if container is None:
        return
    frame = container.frame()
    frame.size.height = TOOLBAR
    frame.origin.y = window.frame().size.height - TOOLBAR
    container.setFrame_(frame)
    top = (TOOLBAR - close.frame().size.height) / 2
    for index, button in enumerate(buttons):
        origin = button.frame().origin
        origin.x = LIGHTS_X + index * LIGHTS_GAP
        origin.y = top
        button.setFrameOrigin_(origin)


def unify(window: Any, later: Callable[[Callable[[], None]], None] | None = None) -> bool:
    """Makes the title bar part of the page, on a Mac. True when it was asked for.

    window is pywebview's window; its native NSWindow is set once the window exists.
    """
    if sys.platform != "darwin":
        return False
    native = getattr(window, "native", None)
    if native is None:
        log.info("the title bar is left as it is: the window is not made yet")
        return False
    try:
        kit, helper = modules()
    except Exception as error:
        log.info("the title bar is left as it is: %s", error)
        return False
    run = later or helper.callAfter

    def apply() -> None:
        try:
            native.setTitlebarAppearsTransparent_(True)
            native.setTitleVisibility_(kit.NSWindowTitleHidden)
            native.setStyleMask_(native.styleMask() | kit.NSWindowStyleMaskFullSizeContentView)
            place_lights(native, kit)
            # AppKit puts the buttons back after a resize and when leaving full screen.
            centre = kit.NSNotificationCenter.defaultCenter()
            moved = (kit.NSWindowDidResizeNotification, kit.NSWindowDidExitFullScreenNotification)

            def again(_note: object) -> None:
                _again(native, kit)

            for name in moved:
                centre.addObserverForName_object_queue_usingBlock_(name, native, None, again)
        except Exception as error:
            log.info("the title bar is left as it is: %s", error, exc_info=True)

    run(apply)
    return True


def _again(native: Any, kit: Any) -> None:
    try:
        place_lights(native, kit)
    except Exception as error:
        log.info("the traffic lights could not be placed: %s", error)


def with_chrome(address: str) -> str:
    """The page's address, telling the page that the toolbar is the title bar."""
    before, hash, after = address.partition("#")
    joined = f"{before}{'&' if '?' in before else '?'}chrome=mac"
    return f"{joined}{hash}{after}"
