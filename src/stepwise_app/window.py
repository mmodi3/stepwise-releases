"""Opens the app: the local server on its own thread, and a window, or else the browser."""

import asyncio
import io
import logging
import socket
import sys
import threading
import time
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import Any

import uvicorn

from stepwise_app import __version__, chrome, inbox, logs
from stepwise_app.claude import ClaudeCode
from stepwise_app.safe_copy import home
from stepwise_app.server import Service, make_app
from stepwise_app.settings import Settings, effective_debug, effective_level

log = logging.getLogger(__name__)

_IDLE = 60
"""Seconds without a page after which the browser way of running ends by itself."""


class AlreadyOpen(Exception):
    pass


def lock(folder: Path) -> io.BufferedWriter:
    """Held while the app is open, so two of them never work on the same tasks."""
    folder.mkdir(parents=True, exist_ok=True)
    file = (folder / "lock").open("ab")
    try:
        if sys.platform == "win32":
            import msvcrt

            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        file.close()
        raise AlreadyOpen("Stepwise is already open.") from error
    return file


class Backend:
    """The server, on its own thread and its own event loop."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        self._socket = socket.socket()
        self._socket.bind(("127.0.0.1", 0))
        self._socket.listen()
        self._up = threading.Event()
        self._failed: BaseException | None = None
        self._server: uvicorn.Server | None = None
        self.service: Service | None = None
        self.pick: Callable[[bool], str | None] | None = None
        self._thread = threading.Thread(target=self._main, daemon=True)

    @property
    def folder(self) -> Path:
        return self._folder

    def start(self) -> str:
        """The address of the page, with its secret where servers never see it."""
        if not self._up.is_set():
            self._thread.start()
        self._up.wait()
        if self._failed is not None or self.service is None:
            raise RuntimeError("The local server did not start") from self._failed
        return f"{self.service.origin}/#{self.service.token}"

    def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        self._thread.join(15)

    def wait(self) -> None:
        while self._thread.is_alive():
            self._thread.join(0.5)

    def _main(self) -> None:
        try:
            asyncio.run(self._serve())
        except BaseException as error:
            log.exception("the local server stopped")
            self._failed = error
        finally:
            self._up.set()

    async def _pick(self, folder: bool) -> str | None:
        return await asyncio.to_thread(self.pick, folder) if self.pick is not None else None

    async def _serve(self) -> None:
        service = Service(self._folder, ClaudeCode(), self._pick if self.pick else None)
        service.port = self._socket.getsockname()[1]
        self.service = service
        config = uvicorn.Config(
            make_app(service),
            log_level="warning",
            access_log=False,
            server_header=False,
            timeout_graceful_shutdown=3,
            ws="websockets-sansio",
            log_config=None,  # our own log file gets what uvicorn says
        )
        self._server = server = uvicorn.Server(config)
        self._up.set()  # the socket already listens, so a page that is early just waits
        await server.serve([self._socket])

    def end_when_idle(self) -> None:
        """For the browser way of running, where closing the page is closing the app."""
        while self._thread.is_alive():
            time.sleep(0.5)
            service = self.service
            assert service is not None
            if service.pages == 0 and time.monotonic() - service.last_page > _IDLE:
                self.stop()


def watch_inbox(folder: Path, wake: Callable[[], None], stop: threading.Event) -> None:
    """Calls wake whenever a task request arrives that this had not seen, until stop is set."""
    seen: set[str] = set()
    while not stop.is_set():
        found = set(inbox.waiting(folder))
        if found - seen:
            try:
                wake()
            except Exception:
                log.warning("could not bring the window forward", exc_info=True)
        seen = found
        stop.wait(1)


def _bring_forward(window: Any) -> None:
    """The window in front of the others, also when it was minimized."""
    if sys.platform == "darwin":
        activate(window)
        return
    for step in ("restore", "show"):
        try:
            getattr(window, step)()
        except Exception:
            log.debug("window.%s did not work", step, exc_info=True)


def activate(window: Any, later: Callable[[Callable[[], None]], None] | None = None) -> bool:
    """On a Mac: the app made the active one and its window the key one, restored if it was
    minimized, all on the main thread as AppKit needs. True when it was asked for.

    pywebview's own show() does not say whether it worked, and AppKit is told directly here so
    that each part is tried and a refusal is logged.
    """
    native = getattr(window, "native", None)
    if native is None:
        log.info("could not bring the window forward: the window is not made yet")
        return False
    try:
        kit, helper = chrome.modules()
    except Exception as error:
        log.info("could not bring the window forward: %s", error)
        return False

    def act() -> None:
        app = kit.NSApplication.sharedApplication()
        steps: list[tuple[str, Callable[[], object]]] = [
            ("unhide", lambda: app.unhide_(None)),
            ("restore", lambda: native.isMiniaturized() and native.deminiaturize_(None)),
            ("order front", lambda: native.makeKeyAndOrderFront_(None)),
            ("activate", lambda: app.activateIgnoringOtherApps_(True)),
        ]
        for name, step in steps:
            try:
                step()
            except Exception as error:
                log.info("could not bring the window forward (%s): %s", name, error)

    try:
        (later or helper.callAfter)(act)
    except Exception as error:
        log.info("could not bring the window forward: %s", error)
        return False
    return True


def open_app(browser: bool, serve: bool) -> int:
    try:
        held = lock(home())
    except AlreadyOpen as error:
        print(f"stepwise-app: {error}", file=sys.stderr)
        return 1
    settings = Settings(home())
    values = settings.current()
    logs.setup(home(), effective_level(values))
    logs.started(home(), settings.file, __version__)
    debug = effective_debug(values)
    backend = Backend(home())
    with held:
        try:
            if serve:
                print(backend.start(), flush=True)
                backend.wait()
            elif browser or not _open_window(backend, debug):
                webbrowser.open(backend.start())
                backend.end_when_idle()
        except KeyboardInterrupt:
            pass
        finally:
            backend.stop()
            log.info("Stepwise closed")
    return 0


def _open_window(backend: Backend, debug: bool = False) -> bool:
    """False when this computer cannot show a window of its own."""
    try:
        import webview

        # Any: the types of this package are incomplete.
        view: Any = webview
        window: Any = view.create_window(
            "Stepwise", html="", width=1440, height=920, min_size=(900, 600), text_select=True
        )

        def pick(folder: bool) -> str | None:
            kind = view.FileDialog.FOLDER if folder else view.FileDialog.OPEN
            chosen = window.create_file_dialog(kind)
            return str(chosen[0]) if chosen else None

        backend.pick = pick
        started: list[str] = []
        over = threading.Event()

        def begin() -> None:
            address = backend.start()
            for _ in range(100):  # the native window comes a moment after the loop starts
                if getattr(window, "native", None) is not None:
                    break
                time.sleep(0.05)
            if chrome.unify(window):
                address = chrome.with_chrome(address)
            started.append(address)
            window.load_url(started[0])
            log.info("window open")
            threading.Thread(
                target=watch_inbox,
                args=(backend.folder, lambda: _bring_forward(window), over),
                daemon=True,
            ).start()

        # private_mode: the page keeps nothing on disk.
        try:
            view.start(begin, gui="edgechromium" if sys.platform == "win32" else None, debug=debug)
        finally:
            over.set()
        return True
    except Exception as error:
        log.warning("no window (%s); using the browser", error, exc_info=True)
        print(f"stepwise-app: no window ({error}); using the browser", file=sys.stderr)
        backend.pick = None
        return False
