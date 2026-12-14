"""The log file: written as the app runs, and read back for the window and for diagnostics.

A record is one line `time | LEVEL | logger | message`. Every further line of a message (a
traceback, say) starts with a tab, so a record can always be told from the rest.
"""

import asyncio
import logging
import logging.handlers
import re
import sys
import threading
import time
from pathlib import Path
from types import TracebackType
from typing import Any

from stepwise_app.settings import LEVELS

NAME = "stepwise.log"
KEEP = 5
SIZE = 2 * 1024 * 1024
ROOT = "stepwise_app"
"""The logger that all of our own modules log under."""

_HEADER = re.compile(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}) \| (\w+) \| (\S+) \| (.*)")
_BEARER = re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}")
_secrets: set[str] = set()
_mine = "stepwise"
_state: dict[str, Any] = {"hooks": None}


def add_secret(secret: str) -> None:
    """Something that must never be written down, whatever is being logged or bundled."""
    if len(secret) >= 8:
        _secrets.add(secret)


def scrub(text: str) -> str:
    for secret in _secrets:
        text = text.replace(secret, "<secret>")
    return _BEARER.sub(r"\1<secret>", text)


class _Format(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        message = record.getMessage()
        if record.exc_info:
            message += "\n" + self.formatException(record.exc_info)
        if record.stack_info:
            message += "\n" + record.stack_info
        message = scrub(message).replace("\r\n", "\n").replace("\r", "\n")
        when = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(record.created))
        stamp = f"{when}.{int(record.msecs):03d}"
        return f"{stamp} | {record.levelname} | {record.name} | " + message.replace("\n", "\n\t")


def _folder(home: Path) -> Path:
    return home / "logs"


def files(home: Path) -> list[Path]:
    """The log files that exist, oldest first."""
    folder = _folder(home)
    found = [folder / f"{NAME}.{n}" for n in range(KEEP, 0, -1)] + [folder / NAME]
    return [file for file in found if file.is_file()]


def setup(home: Path, level: str = "INFO") -> None:
    """Start writing the log. Safe to call again; the old handlers are replaced."""
    teardown()
    root = logging.getLogger()
    handlers: list[logging.Handler] = []
    try:
        _folder(home).mkdir(parents=True, exist_ok=True)
        handlers.append(
            logging.handlers.RotatingFileHandler(
                _folder(home) / NAME, maxBytes=SIZE, backupCount=KEEP, encoding="utf-8", delay=True
            )
        )
        handlers[0].setFormatter(_Format())
    except OSError as error:
        print(f"stepwise-app: no log file ({error})", file=sys.stderr)
    screen = logging.StreamHandler(sys.stderr)
    screen.setLevel(logging.WARNING)
    screen.setFormatter(logging.Formatter("stepwise-app: %(levelname)s: %(message)s"))
    handlers.append(screen)
    for handler in handlers:
        setattr(handler, _mine, True)
        root.addHandler(handler)
    set_level(level)
    _hook()


def teardown() -> None:
    """Stop writing, and put back what was there before (for tests)."""
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, _mine, False):
            root.removeHandler(handler)
            handler.close()
    hooks = _state["hooks"]
    if hooks is not None:
        sys.excepthook, threading.excepthook = hooks
        _state["hooks"] = None


def set_level(level: str) -> None:
    """Our own modules log at `level`; the libraries only when they have a problem."""
    number = logging.getLevelNamesMapping().get(level.upper(), logging.INFO)
    logging.getLogger(ROOT).setLevel(number)
    logging.getLogger().setLevel(max(number, logging.WARNING))


def _hook() -> None:
    """Whatever nothing else catches ends up in the log."""
    if _state["hooks"] is not None:
        return
    before = sys.excepthook, threading.excepthook
    _state["hooks"] = before
    log = logging.getLogger(f"{ROOT}.uncaught")

    def main(kind: type[BaseException], error: BaseException, trace: TracebackType | None) -> None:
        if not issubclass(kind, KeyboardInterrupt):
            log.critical("uncaught exception", exc_info=(kind, error, trace))
        before[0](kind, error, trace)

    def thread(args: threading.ExceptHookArgs) -> None:
        if args.exc_type is not SystemExit and args.exc_value is not None:
            name = args.thread.name if args.thread else "?"
            log.critical(
                "uncaught exception in thread %s",
                name,
                exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
            )
        before[1](args)

    sys.excepthook, threading.excepthook = main, thread


def watch(loop: asyncio.AbstractEventLoop) -> None:
    """Problems that a task of this event loop never handled."""
    log = logging.getLogger(f"{ROOT}.asyncio")

    def handle(_: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
        error = context.get("exception")
        message = str(context.get("message", "asyncio problem"))
        if isinstance(error, BaseException):
            log.error(message, exc_info=(type(error), error, error.__traceback__))
        else:
            log.error(message)

    loop.set_exception_handler(handle)


def started(home: Path, file: Path, version: str) -> None:
    import platform

    log = logging.getLogger(f"{ROOT}.app")
    log.info(
        "Stepwise %s starting: %s, Python %s, data folder %s, settings %s",
        version,
        platform.platform(),
        platform.python_version(),
        home,
        file,
    )


def apply(values: dict[str, Any]) -> None:
    """What the settings say about logging, now."""
    from stepwise_app.settings import effective_level

    level = effective_level(values)
    if logging.getLogger(ROOT).level != logging.getLevelNamesMapping()[level]:
        logging.getLogger(f"{ROOT}.settings").info("log level is now %s", level)
    set_level(level)


def number(level: str) -> int:
    return logging.getLevelNamesMapping()[level]


def parse(text: str) -> list[dict[str, str]]:
    """The records in a piece of a log file, with the lines of each message kept together."""
    records: list[dict[str, str]] = []
    for line in text.replace("\r\n", "\n").split("\n"):
        if found := _HEADER.fullmatch(line):
            time_, level, name, message = found.groups()
            records.append({"time": time_, "level": level, "logger": name, "message": message})
        elif records and line.startswith("\t"):
            records[-1]["message"] += "\n" + line[1:]
        elif records and line:
            records[-1]["message"] += "\n" + line  # not ours, but it belongs to what came before
    return records


def read(home: Path, lines: int = 500, level: str = "INFO") -> list[dict[str, str]]:
    """The newest `lines` records at `level` and above, newest last."""
    if level not in LEVELS:
        raise ValueError(f"level must be one of {', '.join(LEVELS)}")
    wanted = number(level)
    kept: list[dict[str, str]] = []
    for file in reversed(files(home)):  # newest first, so that we can stop early
        text = file.read_text("utf-8", errors="replace")
        found = [r for r in parse(text) if number(_level(r["level"])) >= wanted]
        kept = found + kept
        if len(kept) >= lines:
            break
    return kept[-lines:]


def _level(name: str) -> str:
    return name if name in logging.getLevelNamesMapping() else "INFO"
