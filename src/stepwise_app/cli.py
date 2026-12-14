"""The command line: open the app, or run an agent by itself and show what it does, live."""

import argparse
import asyncio
import io
import logging
import math
import signal
import subprocess
import sys
import uuid
from collections.abc import Sequence
from contextlib import aclosing
from pathlib import Path
from typing import Any

from stepwise_app import __version__, inbox, logs, skills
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
    new = commands.add_parser(
        "new",
        help="send a task to Stepwise to check and start (nothing runs until you press Start)",
    )
    new.add_argument("--repo", type=_folder, required=True, metavar="DIR")
    new.add_argument("--plan", action="store_true", help="the task is a step-by-step plan")
    new.add_argument("--file", type=Path, metavar="PATH", help="read the task from a file")
    new.add_argument("task", nargs="?", metavar="TASK", help="the task, or - to read it from stdin")
    skill = commands.add_parser(
        "install-skill", help="teach Claude Code and Kiro to hand a plan to Stepwise"
    )
    skill.add_argument("--claude", action="store_true", help="write ~/.claude/skills/stepwise")
    skill.add_argument("--kiro", action="store_true", help="write ~/.kiro/steering/stepwise.md")
    skill.add_argument("--force", action="store_true", help="replace a file that is not ours")
    skill.add_argument("--print", choices=["claude", "kiro"], help="print the text, write nothing")
    args = parser.parse_args(argv)
    if args.command == "new" and (args.task is None) == (args.file is None):
        parser.error("give the task, or --file, but not both")
    return args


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
    if args.command == "install-skill":
        return _install_skill(args)
    if args.command == "new":
        return _new(args.repo, args.task, args.file, args.plan)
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


def _install_skill(args: argparse.Namespace) -> int:
    if args.print:
        sys.stdout.write(skills.text(args.print))
        return 0
    names = [name for name in skills.TARGETS if getattr(args, name)] or skills.present()
    if not names:
        print(
            "stepwise-app: no ~/.claude or ~/.kiro folder found. "
            "Use --claude or --kiro to write the file anyway.",
            file=sys.stderr,
        )
        return 1
    out: list[str] = []
    failed = skills.install(names, args.force, out)
    print("\n".join(out))
    return failed


_BIGGEST = 400_000
"""Bytes of a task that are read before it is called too long."""


def _text(task: str | None, file: Path | None) -> str:
    if file is not None:
        if file.stat().st_size > _BIGGEST:
            raise inbox.Refusal("The task is too long (50,000 letters at most).")
        return file.read_text("utf-8")
    if task == "-":
        return sys.stdin.read(_BIGGEST)
    assert task is not None
    return task


def _new(repo: Path, task: str | None, file: Path | None, plan: bool) -> int:
    """Leaves the task in Stepwise's inbox and makes sure Stepwise is there to show it."""
    try:
        try:
            text = _text(task, file)
        except (OSError, UnicodeDecodeError) as error:
            raise inbox.Refusal(f"Could not read the task from {file}: {error}") from error
        inbox.check_message(text)
    except inbox.Refusal as error:
        print(f"stepwise-app: {error}", file=sys.stderr)
        return 2
    try:
        inbox.write(home(), repo, text, plan)
    except inbox.Refusal as error:
        print(f"stepwise-app: {error}", file=sys.stderr)
        return 1
    if is_open():
        print("Sent to Stepwise. Check it and press Start.")
        return 0
    try:
        start_app()
    except OSError as error:
        print(f"stepwise-app: could not start Stepwise: {error}", file=sys.stderr)
        return 1
    print("Starting Stepwise with your task. Check it and press Start.")
    return 0


def is_open() -> bool:
    """Whether Stepwise is running, by taking its lock for a moment."""
    from stepwise_app.window import AlreadyOpen, lock

    try:
        lock(home()).close()
    except AlreadyOpen:
        return True
    return False


def app_command() -> list[str]:
    """How this program starts the app, as a person's computer would."""
    me = Path(sys.executable)
    if sys.platform == "darwin":
        for folder in me.parents:
            if folder.suffix == ".app":  # …/Stepwise.app/Contents/MacOS/stepwise-app
                return ["open", str(folder)]
    if "__compiled__" in globals():
        return [str(me), "open"]
    return [str(me), "-m", "stepwise_app", "open"]


def start_app() -> None:
    """Starts the app apart from this program, which does not wait for it."""
    command = app_command()
    other: dict[str, Any] = {}
    if sys.platform == "win32":
        other["creationflags"] = (
            subprocess.DETACHED_PROCESS
            | subprocess.CREATE_NEW_PROCESS_GROUP
            | subprocess.CREATE_NO_WINDOW
        )
    else:
        other["start_new_session"] = True
    subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **other,
    )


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
