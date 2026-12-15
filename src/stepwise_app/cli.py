"""The command line: open the app, or run an agent by itself and show what it does, live."""

import argparse
import asyncio
import io
import json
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

from stepwise_app import __version__, inbox, logs, skills, status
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
        help="send a task to Stepwise to check and start (nothing runs until you press its button)",
        description="Fill in Stepwise's start screen and bring its window forward. Everything "
        "given here is only filled in: the person confirms the commands and presses the button "
        "before anything runs.",
    )
    new.add_argument("--repo", type=_folder, required=True, metavar="DIR", help="the repo's folder")
    new.add_argument("--plan", action="store_true", help="the task is a step-by-step plan")
    new.add_argument("--file", type=Path, metavar="PATH", help="read the task from a file")
    setup = new.add_mutually_exclusive_group()
    setup.add_argument(
        "--setup", metavar="CMD", help="the repo's set up command, run once per task"
    )
    setup.add_argument(
        "--no-setup", dest="setup", action="store_const", const="", help="the repo needs no set up"
    )
    check = new.add_mutually_exclusive_group()
    check.add_argument(
        "--check", metavar="CMD", help="the repo's build and test command, run after each step"
    )
    check.add_argument(
        "--no-check",
        dest="check",
        action="store_const",
        const="",
        help="no build and test: steps are saved but not checked",
    )
    new.add_argument(
        "--mode",
        choices=inbox.MODES,
        help="approve each step (the usual), or automatic: new code is accepted without asking "
        "(commands still ask)",
    )
    new.add_argument(
        "--json", action="store_true", help="print what was sent as JSON, for an agent to read"
    )
    new.add_argument("task", nargs="?", metavar="TASK", help="the task, or - to read it from stdin")
    look = commands.add_parser(
        "status",
        help="where a task stands (only reads; works with or without the app open)",
        description="Where a task stands: what needs the person now and why, its steps, its "
        "decisions, and whether it was applied. Only reads: nothing is accepted, answered or "
        "changed. Without --task or --repo, the task changed last.",
    )
    which = look.add_mutually_exclusive_group()
    which.add_argument("--task", metavar="ID", help="this task (or the only one its id begins)")
    which.add_argument("--repo", type=_folder, metavar="DIR", help="the newest task for this repo")
    look.add_argument("--json", action="store_true", help="print it as JSON, for an agent to read")
    listed = commands.add_parser(
        "tasks",
        help="list the tasks, newest first (only reads)",
        description="The tasks, changed last first. Only reads.",
    )
    listed.add_argument("--repo", type=_folder, metavar="DIR", help="only this repo's tasks")
    listed.add_argument("--json", action="store_true", help="print them as JSON")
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
        return _new(args)
    if args.command in ("status", "tasks"):
        return _look(args)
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


def _look(args: argparse.Namespace) -> int:
    """status and tasks: read the data folder, change nothing."""
    found = status.load(home())
    if args.command == "tasks":
        rows = status.listing(found, args.repo)
        print(json.dumps(rows, ensure_ascii=False) if args.json else status.list_words(rows))
        return 0
    try:
        task, updated = status.choose(found, args.task, args.repo)
    except status.NotFound as error:
        print(f"stepwise-app: {error}", file=sys.stderr)
        return 1
    shown = status.report(task, updated)
    text = json.dumps(shown, ensure_ascii=False) if args.json else status.words(shown)
    print(text.translate(_CONTROLS))
    return 0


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


_SAID = {"setup": "set up", "check": "build and test", "mode": "mode"}


def _filled(request: inbox.Request) -> str:
    """What was filled in besides the task, in one line, or nothing."""
    parts = [f"{_SAID[name]}: {value or 'nothing'}" for name, value in request.prefilled().items()]
    return f"Filled in {'; '.join(parts)}. You still confirm them." if parts else ""


def _new(args: argparse.Namespace) -> int:
    """Leaves the task in Stepwise's inbox and makes sure Stepwise is there to show it."""
    file: Path | None = args.file
    try:
        try:
            text = _text(args.task, file)
        except (OSError, UnicodeDecodeError) as error:
            raise inbox.Refusal(f"Could not read the task from {file}: {error}") from error
        inbox.check_message(text)
        setup = None if args.setup is None else inbox.check_command(args.setup, "set up")
        check = None if args.check is None else inbox.check_command(args.check, "build and test")
    except inbox.Refusal as error:
        print(f"stepwise-app: {error}", file=sys.stderr)
        return 2
    try:
        id = inbox.write(
            home(), args.repo, text, args.plan, setup=setup, check=check, mode=args.mode
        )
    except inbox.Refusal as error:
        print(f"stepwise-app: {error}", file=sys.stderr)
        return 1
    request = inbox.Request(
        id, str(Path(args.repo).resolve()), text, args.plan, setup, check, args.mode
    )
    button = "Use this plan" if args.plan else "Plan it"
    if is_open():
        _forward()
        _said(args.json, request, "sent", f"Sent to Stepwise. Check it and press {button}.")
        return 0
    try:
        start_app()
    except OSError as error:
        print(f"stepwise-app: could not start Stepwise: {error}", file=sys.stderr)
        return 1
    _said(
        args.json,
        request,
        "started",
        f"Starting Stepwise with your task. Check it and press {button}.",
    )
    return 0


def _said(as_json: bool, request: inbox.Request, app: str, line: str) -> None:
    if as_json:
        found = {
            "id": request.id,
            "repo": request.path,
            "plan": request.plan,
            "prefilled": request.prefilled(),
            "app": app,
        }
        print(json.dumps(found, ensure_ascii=False))
        return
    print(line)
    if more := _filled(request):
        print(more.translate(_CONTROLS))


def _forward() -> None:
    """On a Mac, asks macOS to bring the open app forward. The window asks too, but macOS lets
    the app in front (the terminal this runs in) hand over the front more readily than it lets
    an app in the back take it. Opening an app that is already open only brings it forward."""
    command = app_command()
    if sys.platform != "darwin" or command[0] != "open":
        return
    try:
        start_app()
    except OSError as error:
        log.info("could not ask macOS to bring Stepwise forward: %s", error)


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
