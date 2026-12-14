"""What every part of a task's work shares: its state, saving, and the lanes."""

import asyncio
import contextlib
import difflib
import re
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from stepwise_app import agent as agents
from stepwise_app import pasted
from stepwise_app.agent import AgentError, Run
from stepwise_app.agent_tools import AgentTools, Reply
from stepwise_app.git import GitError
from stepwise_app.models import (
    FileChange,
    Found,
    Line,
    Outcome,
    Step,
    Task,
    Wake,
)
from stepwise_app.programs import Command
from stepwise_app.safe_copy import (
    PathRefused,
    SafeCopy,
)
from stepwise_app.store import Store

type Job = Callable[[], Awaitable[None]]


class Refused(Exception):
    """The person asked for something that cannot be done now, and why."""


def read_plan(text: str) -> pasted.Pasted:
    plan = pasted.read(text)
    if not plan.is_plan:
        raise Refused("No steps were found in that text.")
    if len(plan.steps) > pasted.MAX_STEPS:
        raise Refused(f"A plan can have {pasted.MAX_STEPS} steps. This one has {len(plan.steps)}.")
    return plan


class Outside(Exception):
    """Somebody else changed files in the safe copy."""


@dataclass(frozen=True)
class Accepted:
    """What an accept can be taken back to."""

    id: str
    head: str
    good: str
    until: float


class WorkBase:
    """One task and what is being done for it right now."""

    def __init__(
        self,
        task: Task,
        store: Store,
        agent: agents.Agent,
        tools_url: Callable[[], str],
        show: Callable[[], None],
    ) -> None:
        self.task = task
        self.copy = SafeCopy(Path(task.repo), Path(task.copy_path), task.branch)
        self._store = store
        self._agent = agent
        self._tools_url = tools_url
        self._show = show
        self.tools = AgentTools(
            task, self.copy, self._tool_used, self._tool_said, self._draft, self._reach
        )
        self.token = ""
        """Lets the running agent use our tools. Empty while none runs."""
        self.doing = ""
        """What the agent is doing, in a few words."""
        self.output = ""
        """What the running command has printed so far."""
        self.building = ""
        """What the build lane is doing, in a few words."""
        self._run: Run | None = None
        self._command: Command | None = None
        self._lanes: dict[str, asyncio.Task[None]] = {}
        self._grace: asyncio.TimerHandle | None = None
        self._graced = False
        self._number: int = 0
        """Counts runs and interruptions, so that a late call can be told apart."""
        self._held = 0
        self._lock = asyncio.Lock()
        """Held while the safe copy is being written."""
        self._last: Accepted | None = None
        self._pr_lock = asyncio.Lock()
        self._reviewing = False
        self._checking = False
        """What runs is the check, which an edit may stop."""

    # Saving and showing

    def save(self, kind: str, **body: Any) -> None:
        self._refresh_check()
        self._refresh_pr()
        self._store.save(self.task, kind, **body)
        self._show()

    def _refresh_check(self) -> None:
        """Keep the one Build box for the whole change in step with the code boxes."""
        task = self.task
        code = task.code()
        box = task.step("check")
        if not code:
            if box is not None:
                task.steps.remove(box)
            return
        if box is None:
            box = Step(id="check", type="check", phase="build", title="Build and test everything")
            task.steps.append(box)
            box.line = task.lines[-1].id if task.lines else 0
        needed = {need for step in code for need in step.needs}
        box.needs = [step.id for step in code if step.id not in needed]
        box.command = task.check
        box.note = "" if task.check else "No check command is set for this repo."
        last = next((s.outcome for s in reversed(code) if s.outcome is not None), None)
        box.outcome = last
        if any(step.status not in ("done", "later") for step in code):
            box.status = "working" if self._checking else "planned"
        elif not task.check or task.head == task.good:
            box.status = "done"
        else:
            box.status = "failed"

    def _refresh_pr(self) -> None:
        """Keep the one box for the pull request in step."""
        task = self.task
        box = task.step("pr")
        if not task.code():
            if box is not None:
                task.steps.remove(box)
            return
        if box is None:
            box = Step(id="pr", type="pr", phase="build", title="Pull request", needs=["check"])
            box.line = task.lines[-1].id if task.lines else 0
            task.steps.append(box)
        pr = task.pr
        if not self._pr_ready():
            box.status = "planned"
        elif pr is not None and pr.source == task.head and pr.commit in (pr.pushed, *self._local()):
            box.status = "done"
        elif task.remotes and (pr is not None or task.applied != task.head):
            box.status = "waiting"
        else:
            box.status = "planned"  # nobody has to: there is nowhere to send it

    def _local(self) -> list[str]:
        """The commit that is enough when there is no remote."""
        return [self.task.pr.commit] if self.task.pr and not self.task.pr.remote else []

    def _pr_ready(self) -> bool:
        """Every step is accepted and through its check."""
        task = self.task
        code = [step for step in task.code() if step.status != "later"]
        return (
            task.head != task.base
            and not task.redoing
            and bool(code)
            and all(step.status == "done" for step in code)
        )

    def _tool_used(self, kind: str, body: dict[str, Any]) -> None:
        self.save(kind, **body)
        self.kick()

    def _tool_said(self, reply: Reply) -> None:
        if reply.over:
            self._start_grace()
        elif self.task.to_draft():
            self._stop_grace()

    def say(self, who: Literal["you", "agent", "app"], text: str, step: str = "") -> int:
        number = self.task.lines[-1].id + 1 if self.task.lines else 1
        self.task.lines.append(Line(id=number, who=who, text=text, at=time.time(), step=step))
        return number

    def _wake(self, text: str, now: bool, edit: bool = False) -> None:
        self.task.inbox.append(Wake(text=text, now=now, edit=edit))

    # The lanes

    def kick(self) -> None:
        """Start whatever can be done now. Calling it again does no harm."""
        for name, find in (("build", self._next_build), ("agent", self._next_agent)):
            lane = self._lanes.get(name)
            if (lane is None or lane.done()) and find() is not None:
                self._lanes[name] = asyncio.create_task(self._work(name, find))

    async def _work(self, name: str, find: Callable[[], Job | None]) -> None:
        while (job := find()) is not None:
            try:
                await job()
            except Outside:
                self._pause("Files in the safe copy were changed outside Stepwise.")
            except (GitError, OSError, AgentError, PathRefused) as error:
                self._pause(str(error))
            except Exception as error:  # a bug of ours must not leave the person stuck
                self._pause(f"Stepwise hit a problem: {type(error).__name__}: {error}")
                raise
            finally:
                if name == "build":
                    self.building = self.output = ""
                self._show()
            other = "agent" if name == "build" else "build"
            lane = self._lanes.get(other)
            if lane is None or lane.done():
                self.kick()

    def _pause(self, why: str) -> None:
        for step in self.task.steps:
            if step.status == "working" and step.type == "code":
                step.status = "accepted"
            elif step.status == "working" and step.type == "command":
                step.status, step.phase = "waiting", "code"  # it must be allowed again
        self.task.paused = why
        self.save("pause", why=why)

    @property
    def agent_alive(self) -> bool:
        return self._run is not None

    async def close(self) -> None:
        """Stop everything, so that the next start finds it where it was."""
        self._stop_running()
        for lane in self._lanes.values():
            lane.cancel()
        for lane in self._lanes.values():
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await lane

    def _stop_running(self) -> None:
        if self._run is not None:
            self._run.stop()
        if self._command is not None:
            self._command.stop()

    # Defined by the parts (stepwise_app.work.*), which Work puts together.

    @contextlib.asynccontextmanager
    async def _change(self) -> AsyncGenerator[None]:
        raise NotImplementedError
        yield

    def _changes(
        self, edits: dict[str, tuple[str | None, str]], known: dict[str, FileChange]
    ) -> list[FileChange]:
        raise NotImplementedError

    def _current(self, step: Step) -> list[FileChange]:
        raise NotImplementedError

    def _interrupt(self) -> None:
        raise NotImplementedError

    async def _look_for_remotes(self) -> None:
        raise NotImplementedError

    def _next_agent(self) -> Job | None:
        raise NotImplementedError

    def _next_build(self) -> Job | None:
        raise NotImplementedError

    async def _reach(self, step: Step, files: list[FileChange]) -> list[Found]:
        raise NotImplementedError

    def _redo_complete(self) -> bool:
        raise NotImplementedError

    async def _refuse_outside(self) -> None:
        raise NotImplementedError

    async def _run_check(self) -> Outcome | None:
        raise NotImplementedError

    def _settle_redo(self) -> None:
        raise NotImplementedError

    def _start_grace(self) -> None:
        raise NotImplementedError

    def _stop_grace(self) -> None:
        raise NotImplementedError

    def go(self) -> None:
        raise NotImplementedError

    def message(self, text: str, about: str = "") -> None:
        raise NotImplementedError

    async def reopen(self, id: str, note: str) -> None:
        raise NotImplementedError

    async def _draft(self, step: Step, files: list[FileChange]) -> None:
        raise NotImplementedError

    async def _do_redo_check(self) -> None:
        raise NotImplementedError


def mentions(path: str, text: str) -> bool:
    return re.search(rf"(?<![\w/.-]){re.escape(path)}(?![\w/])", text) is not None


def unified_diff(files: list[FileChange]) -> str:
    """The change in the usual form, for the agent."""
    parts: list[str] = []
    for file in files:
        old, new = (text.splitlines() if text else [] for text in (file.old, file.new))
        parts += difflib.unified_diff(old, new, file.path, file.path, lineterm="", n=2)
    return "\n".join(parts)[:12_000]


def doing_label(tools: tuple[str, ...]) -> str:
    if not tools:
        return "Thinking"
    words = {"Read": "Reading", "Glob": "Looking for files", "Grep": "Searching"}
    return words.get(tools[-1], "Writing")
