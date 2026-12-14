"""The command line: open the app, or run an agent by itself and show what it does, live."""

import argparse
import asyncio
import io
import logging
import math
import signal
import sys
import uuid
from collections.abc import Sequence
from contextlib import aclosing
from pathlib import Path

from stepwise_app import __version__, logs
from stepwise_app.agent import AgentError, Run, Task
from stepwise_app.claude import ClaudeCode, Tuning
from stepwise_app.events import Ended, ErrorLine, Event, Message, Other, Result, Started
from stepwise_app.safe_copy import home
from stepwise_app.settings import Settings, effective_level

log = logging.getLogger(__name__)


def _folder(text: str) -> Path:
    path = Path(text).resolve()
    if not path.is_dir():
        raise argparse.ArgumentTypeError(f"{text!r} is not a folder")
    return path


def _seconds(text: str) -> float:
    try:
        seconds = float(text)
    except ValueError:
        seconds = math.nan
    if not 0 < seconds < math.inf:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number of seconds above 0")
    return seconds


def _chat(text: str) -> str:
    try:
        return str(uuid.UUID(text))
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a chat id") from None


def _parse(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="stepwise-app", description=__doc__)
    commands = parser.add_subparsers(dest="command")
    window = commands.add_parser("open", help="open the app (what happens without a command)")
    how = window.add_mutually_exclusive_group()
    how.add_argument("--browser", action="store_true", help="use the browser, not a window")
    how.add_argument("--serve", action="store_true", help="only print the address of the page")
    run = commands.add_parser("run", help="start a new chat")
    resume = commands.add_parser("resume", help="continue a chat")
    resume.add_argument("chat", type=_chat, metavar="ID", help="printed when the chat started")
    for command in (run, resume):
        command.add_argument("--repo", type=_folder, required=True, metavar="DIR")
        command.add_argument("--time-limit", type=_seconds, metavar="SECONDS")
        command.add_argument("task", metavar="TASK", help="what the agent should do")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse(argv)
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="replace")
    if args.command in (None, "open"):
        from stepwise_app.window import open_app  # slow to load, and the rest does not need it

        return open_app(
            browser=getattr(args, "browser", False), serve=getattr(args, "serve", False)
        )
    task = Task(args.repo, args.task, args.time_limit)
    chat = args.chat if args.command == "resume" else None
    settings = Settings(home())
    logs.setup(home(), effective_level(settings.current()))
    logs.started(home(), settings.file, __version__)
    try:
        return asyncio.run(_run(chat, task, settings))
    except AgentError as error:
        print(f"stepwise-app: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:  # before the agent had started
        return 130


async def _run(chat: str | None, task: Task, settings: Settings) -> int:
    logs.watch(asyncio.get_running_loop())
    agent = ClaudeCode(settings.current()["claude_path"])

    def tune() -> Tuning:
        values = settings.current()
        return Tuning(values["model"], tuple(values["extra_args"]))

    agent.tune = tune
    if chat is None:
        run = await agent.start(str(uuid.uuid4()), task)
    else:
        run = await agent.resume(chat, task)
    _stop_on_ctrl_c(run)
    worked = False
    async with aclosing(run.events()) as events:
        async for event in events:
            _show(event)
            match event:
                case Result(ok):
                    worked = ok
                case Ended("stopped"):
                    return 130
                case Ended("timed out"):
                    return 124
                case Ended("exited", code):
                    return 0 if worked and code == 0 else 1
                case _:
                    pass
    return 1


def _stop_on_ctrl_c(run: Run) -> None:
    loop = asyncio.get_running_loop()

    def stop(*_: object) -> None:
        loop.call_soon_threadsafe(run.stop)

    signal.signal(signal.SIGINT, stop)
    if sys.platform == "win32":
        signal.signal(signal.SIGBREAK, stop)  # Ctrl+Break


# What an agent repeats from a repo must not be able to control the terminal.
_CONTROLS = {n: "?" for n in (*range(32), *range(127, 160)) if chr(n) not in "\n\t"}


def _show(event: Event) -> None:
    match event:
        case Started(chat):
            line = f"[chat {chat}]"
        case Message(text, tools):
            line = "\n".join([text] * bool(text) + [f"[uses {tool}]" for tool in tools])
        case Result(ok, text):
            line = "[worked]" if ok else f"[failed] {text}"
        case ErrorLine(text):
            line = f"[error] {text}"
        case Other(text):
            line = f"[other] {text[:200]}"
        case Ended(how, code):
            line = f"[{how}]" if code is None else f"[{how} {code}]"
    out = sys.stderr if isinstance(event, ErrorLine) else sys.stdout
    print(line.translate(_CONTROLS), file=out, flush=True)
