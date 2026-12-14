"""Claude Code as an agent: where it is, and the limits it always runs under."""

import asyncio
import json
import logging
import os
import re
import subprocess
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from stepwise_app.agent import AgentError, Task
from stepwise_app.programs import clean_env, find_programs
from stepwise_app.run import AgentRun
from stepwise_app.settings import BadSetting, check_args

log = logging.getLogger(__name__)

_OUTPUT = ("-p", "--output-format", "stream-json", "--verbose")
_LIMITS = (
    "--restricted",  # no settings files, so a repo cannot run its own hooks
    "--strict-mcp-config",  # no outside tool servers
    "--disable-slash-commands",
    "--permission-prompts",
    "none",  # nobody is there to answer, so anything that would ask is refused
    "--tools",
    "Read,Glob,Grep",  # no shell and no editing
)
_OVERRIDE = "STEPWISE_CLAUDE"
_TOKEN = "STEPWISE_TOOLS_TOKEN"


@dataclass(frozen=True)
class Tuning:
    """What the person's settings add to Claude Code's command line."""

    model: str = ""
    extra_args: tuple[str, ...] = ()


def _shown(command: list[str]) -> str:
    """A command line for the log: arguments only, and not the whole of a long one."""
    return " ".join(w if len(w) <= 300 else w[:300] + "..." for w in command)


def candidates() -> Iterator[Path]:
    """Every place on this computer where Claude Code can be."""
    yield from find_programs("claude")
    name = "claude.exe" if sys.platform == "win32" else "claude"
    yield from (p for p in [Path.home() / ".claude" / "local" / name] if p.is_file())
    if appdata := os.environ.get("APPDATA"):  # installed with npm
        package = Path(appdata) / "npm" / "node_modules" / "@anthropic-ai" / "claude-code"
        yield from package.glob(f"**/{name}")


def version_of(program: Path) -> str:
    """The version, or empty when this program is not Claude Code or cannot run."""
    try:
        done = subprocess.run(
            [str(program), "--version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=20,
            env=clean_env(),
            cwd=program.parent,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    found = re.match(r"(\S+) \(Claude Code\)", done.stdout.decode("utf-8", "replace").strip())
    return found[1] if found and done.returncode == 0 else ""


class ClaudeCode:
    def __init__(self, chosen: str = "") -> None:
        self.chosen = chosen
        """The program to use, when the person or the app picked one."""
        self.unsure = False
        """There are several, and the person has not picked one."""
        self.tune: Callable[[], Tuning] = Tuning
        """Asked at the start of every run, so a change of settings counts at once."""

    def find(self) -> Path:
        return Path(self._program()[0])

    async def start(self, chat: str, task: Task) -> AgentRun:
        return await self._run(task, "--session-id", chat)

    async def resume(self, chat: str, task: Task) -> AgentRun:
        return await self._run(task, "--resume", chat)

    async def problem(self) -> str:
        try:
            program = self._program()
        except AgentError as error:
            return str(error)
        return await asyncio.to_thread(_sign_in_problem, program)

    async def _run(self, task: Task, *chat: str) -> AgentRun:
        tuning = self.tune()
        try:
            extra = check_args(list(tuning.extra_args))  # also when a file was edited by hand
        except BadSetting as error:
            raise AgentError(f"The extra_args setting cannot be used: {error}") from error
        model = ["--model", tuning.model] if tuning.model else []
        # The limits come last, so that nothing before them can take them back.
        command = [*self._program(), *_OUTPUT, *model, *extra, *_LIMITS]
        env = clean_env()
        if task.instructions:
            command += ["--append-system-prompt", task.instructions]
        if task.tools is not None:
            server = {
                "type": "http",
                "url": task.tools.url,
                # Claude Code fills this in from its environment, so the secret is never on a
                # command line or in a file.
                "headers": {"Authorization": f"Bearer ${{{_TOKEN}}}"},
            }
            command += ["--mcp-config", json.dumps({"mcpServers": {"stepwise": server}})]
            command += ["--allowedTools", "mcp__stepwise"]
            env[_TOKEN] = task.tools.token
            env["NO_PROXY"] = ",".join(filter(None, [env.get("NO_PROXY"), "127.0.0.1"]))
        command += chat
        log.info("starting Claude Code in %s", task.repo)
        log.debug("command line: %s", _shown(command))
        return await AgentRun.start(command, task, env)

    def _program(self) -> list[str]:
        """The program, then anything it must be given first."""
        if override := os.environ.get(_OVERRIDE):
            return override.split(os.pathsep)
        if self.unsure:
            raise AgentError("Several agents were found. Choose the one to use.")
        if self.chosen:
            if not Path(self.chosen).is_file():
                raise AgentError(f"Claude Code is not at {self.chosen} any more. Check again.")
            return [self.chosen]
        if program := next(candidates(), None):
            return [str(program)]
        raise AgentError("Claude Code was not found. Install it, or choose its program.")


def _sign_in_problem(program: list[str]) -> str:
    try:
        done = subprocess.run(
            [*program, "auth", "status"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=30,
            env=clean_env(),
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"Claude Code did not start: {error}"
    try:
        match json.loads(done.stdout):
            case {"loggedIn": False}:
                return "Claude Code is not signed in. Run `claude` in a terminal and sign in."
            case _:
                return ""  # an answer we do not know must not lock the person out
    except ValueError:
        return ""
