"""Moves one task on: runs the agent, writes accepted code, checks it, and knows when to wait.

Two lanes work side by side. The agent lane reads and proposes. The build lane writes to the safe
copy and runs the person's commands there. When neither has anything to do, nothing runs at all.
"""

import asyncio
import contextlib
import difflib
import re
import secrets
import time
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import aclosing
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any, Literal

from stepwise_app import agent as agents
from stepwise_app import logs, pasted, plan_edits, pull_request, reach, review_command
from stepwise_app import redo as redos
from stepwise_app.agent import AgentError, Run, ToolServer
from stepwise_app.agent_tools import AgentTools, Reply, describe
from stepwise_app.events import Ended, ErrorLine, Message, Result, Started
from stepwise_app.git import GitError, git
from stepwise_app.mcp import ToolError
from stepwise_app.models import (
    FileChange,
    Found,
    Line,
    Outcome,
    PullRequest,
    Repo,
    ReviewRun,
    Step,
    Task,
    Wake,
)
from stepwise_app.programs import Command
from stepwise_app.prompts import INSTRUCTIONS, recap
from stepwise_app.safe_copy import (
    MAX_FILE,
    Conflict,
    PathRefused,
    RepoInfo,
    SafeCopy,
    merge,
    read_text,
    safe_path,
)
from stepwise_app.store import Store

GRACE = 45.0
"""Seconds the agent has to end its turn once only the person can move things on."""
RUN_LIMIT = 30 * 60.0
COMMAND_LIMIT = 15 * 60.0
TRIES = 2

UNDO = 10.0
"""Seconds in which an accept can be taken back."""

type Job = Callable[[], Awaitable[None]]


class Refused(Exception):
    """The person asked for something that cannot be done now, and why."""


def new_task(
    home: Path, info: RepoInfo, repo: Repo, message: str, plan: pasted.Pasted | None = None
) -> Task:
    """With a plan, its boxes are there before any agent runs."""
    id = uuid.uuid4().hex[:12]
    first = message.strip().splitlines()[0].lstrip("# ") if plan else message
    title = " ".join(first.split()) or "A plan"
    title = title if len(title) <= 70 else title[:67] + "..."
    task = Task(
        id=id,
        repo=str(info.root),
        title=title,
        created=time.time(),
        base=info.head,
        commits=[info.head],
        branch=f"stepwise/{id}",
        copy_path=str(home / "copies" / id),
        setup=repo.setup,
        check=repo.check,
    )
    goal = Step(id="goal", type="goal", status="done", title=title, note=message, line=1)
    task.steps.append(goal)
    task.lines.append(Line(id=1, who="you", text=message, at=time.time()))
    task.inbox.append(Wake(text=message, now=True))
    if plan is not None:
        task.inbox.append(Wake(text=pasted.told(pasted.add(task, plan)), now=True))
    return task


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
class _Accepted:
    """What an accept can be taken back to."""

    id: str
    head: str
    good: str
    until: float


class Work:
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
        self._number = 0
        """Counts runs and interruptions, so that a late call can be told apart."""
        self._held = 0
        self._lock = asyncio.Lock()
        """Held while the safe copy is being written."""
        self._last: _Accepted | None = None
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

    # The build lane

    def _next_build(self) -> Job | None:
        task = self.task
        if task.paused:
            return None
        if not self.copy.exists():
            return self._make_copy
        if not task.ready:
            return self._prepare
        if task.redo is not None and task.redoing:  # an edit is carried through before all else
            return self._do_redo_check if task.redo.state == "checking" else None
        for step in task.steps:
            if step.type == "command" and step.status == "accepted" and task.is_open(step):
                return partial(self._do_command, step)
        # A failed step is put right before anything is written on top of it.
        broken = [s for s in task.code() if s.status == "failed" or self._is_fix(s)]
        for step in broken or task.code():
            if step.status == "accepted":
                return partial(self._do_code, step)
        return None

    @staticmethod
    def _is_fix(step: Step) -> bool:
        return step.tries > 0 and step.status in ("waiting", "accepted")

    async def _make_copy(self) -> None:
        self.building = "Making the safe copy"
        self._show()
        await asyncio.to_thread(self.copy.create, self.task.base)
        await self._look_for_remotes()
        self.task.ready = False
        self.save("copy", path=self.task.copy_path)

    async def _look_for_remotes(self) -> None:
        found = await asyncio.to_thread(pull_request.remotes, self.copy.repo)
        self.task.remotes = [remote.name for remote in found]

    async def _prepare(self) -> None:
        """Install what the repo needs, and see if its check passes before any change."""
        task = self.task
        await asyncio.to_thread(self.copy.clean)
        before: Outcome | None = None
        if task.setup:
            self.building = "Setting up"
            before = await self._run_command(task.setup)
            if before is None:
                return
        if task.check and (before is None or before.result == "passed"):
            self.building = "Running the check before any change"
            before = await self._run_command(task.check)
            if before is None:
                return
            if before.result == "passed":
                task.good = task.head
        await asyncio.to_thread(self.copy.clean)
        task.baseline = before or Outcome(result="not run")
        task.ready = True
        if task.baseline.result == "failed":
            self.say(
                "app",
                "The setup or check command fails before anything new is written. "
                "You can change the commands, or go on without a passing check.",
            )
            self._wake("The project's check fails already.", now=False)
        self.save("baseline", result=task.baseline.result)

    async def _run_command(self, line: str) -> Outcome | None:
        """None when it was stopped, which is neither passed nor failed."""

        def show(text: str) -> None:
            self.output = text
            self._show()

        show("")
        command = self._command = Command(line, self.copy.folder, COMMAND_LIMIT)
        try:
            outcome = await command.run(show)
        finally:
            self._command = None
        return None if command.stopped else outcome

    async def _do_command(self, step: Step) -> None:
        await self._refuse_outside()
        self.building = f"Running {step.command}"
        step.status, step.phase = "working", "build"
        self.save("command_start", step=step.id)
        outcome = await self._run_command(step.command)
        if outcome is None:
            step.status, step.phase = "waiting", "code"  # it must be allowed again
            await asyncio.to_thread(self.copy.clean)
            self.save("command_stopped", step=step.id)
            return
        step.outcome = outcome
        files, left_out = await asyncio.to_thread(self.copy.changed_files, step.id)
        await asyncio.to_thread(self.copy.clean)
        step.status = "done" if outcome.result == "passed" else "failed"
        told = f"The command {step.command!r} {outcome.result}. Output:\n{outcome.output[-4000:]}"
        if left_out:
            told += f"\nThese changed files could not be kept, so they were dropped: {left_out}"
            self.say("app", f"Too big or oddly named, so not kept: {', '.join(left_out)}")
        if files:
            found = Step(
                id=f"files-{step.id}",
                type="code",
                phase="code",
                status="accepted" if self.task.auto else "waiting",
                title=f"Files changed by: {step.title}",
                note=f"Running `{step.command}` changed these files.",
                needs=[step.id],
                line=step.line,
                paths=[file.path for file in files],
                files=files,
                revision=1,
            )
            self.task.steps.append(found)
            told += f"\nThe person is reviewing the files it changed as step {found.id}."
        self._wake(told, now=True)
        self.save("command_end", step=step.id, result=outcome.result)

    async def _do_code(self, step: Step) -> None:
        task = self.task
        step.status, step.phase = "working", "build"
        self.building = f"Writing {step.title}"
        self.save("write", step=step.id, revision=step.revision)
        try:
            async with self._lock:
                if step.status != "working":  # undone before it was written
                    return
                if task.redoing:  # an edit came first
                    step.status, step.phase = "accepted", "code"
                    return
                try:
                    await self._refuse_outside()
                except Outside:
                    step.status, step.phase = "accepted", "code"
                    raise
                commit = await asyncio.to_thread(self.copy.write, step.files, step.title)
        except (Conflict, PathRefused) as error:
            step.status, step.phase = "planned", "plan"
            self._wake(f"{step.id} was accepted but not written: {error}. Propose it again.", True)
            self.say("app", f"{step.title} no longer fits. The agent writes it again.")
            self.save("stale", step=step.id)
            return
        except (OSError, GitError) as error:
            step.status, step.phase = "waiting", "code"
            self.say("app", f"{step.title} could not be written: {error}")
            self.save("not_written", step=step.id, why=str(error))
            return
        if commit != task.head:
            task.commits.append(commit)
        step.written = True
        if step.edited and step.id not in task.searching:
            task.searching.append(step.id)  # nobody has looked up what the person's edit reaches
        self.save("written", step=step.id, commit=commit)
        outcome = await self._run_check()
        if outcome is None or task.redoing or task.head != commit:
            if step.status == "working":
                step.status = "accepted"  # stopped, so it is checked again later
            self.save("check_stopped", step=step.id)
            return
        step.outcome = outcome
        edited = " The person edited the code before accepting it." if step.edited else ""
        if outcome.result != "failed":
            step.status, step.tries = "done", 0
            if outcome.result == "passed":
                task.good = commit
            self._wake(f"Step {step.id} is written and its check {outcome.result}.{edited}", False)
        elif task.baseline is not None and task.baseline.result == "failed":
            step.status = "done"
            self._wake(f"Step {step.id} is written. The check still fails.{edited}", False)
        else:
            step.status = "failed"
            told = (
                f"The check failed after step {step.id}.{edited} Output:\n{outcome.output[-6000:]}"
            )
            if step.tries < TRIES:
                step.tries += 1
                told += f"\nPropose a fix for step {step.id}. This is try {step.tries} of {TRIES}."
                self._wake(told, now=True)
            else:
                self._wake(told, now=False)
                self.say(
                    "app",
                    f"{step.title}: the check still fails after {TRIES} tries. "
                    "Edit the code, tell the agent what to try, or keep it and go on.",
                )
        self.building = ""
        self.save("checked", step=step.id, result=outcome.result)

    async def _refuse_outside(self) -> None:
        self.task.outside = await asyncio.to_thread(self.copy.outside)
        if self.task.outside:
            raise Outside

    async def keep_outside(self) -> None:
        """What somebody changed in the safe copy becomes a step of the person's own."""
        async with self._change():
            files, left_out = await asyncio.to_thread(self.copy.changed_files, "outside")
            self.task.outside = []
        if left_out:
            self.say("app", f"Too big or oddly named, so not kept: {', '.join(left_out)}")
        if files:
            self._add_own("Changed outside Stepwise", "", files)
        self.save("keep_outside", paths=[file.path for file in files])
        self.go()

    async def drop_outside(self) -> None:
        async with self._change():
            await asyncio.to_thread(self.copy.clean)
            self.task.outside = []
        self.save("drop_outside")
        self.go()

    def _add_own(self, title: str, note: str, files: list[FileChange]) -> Step:
        number = 1
        while self.task.step(f"own-{number}") is not None:
            number += 1
        step = Step(
            id=f"own-{number}",
            type="code",
            phase="code",
            status="accepted",
            title=title,
            note=note,
            mine=True,
            edited=True,
            revision=1,
            paths=[file.path for file in files],
            files=files,
            line=self.task.lines[-1].id if self.task.lines else 0,
        )
        self.task.steps.append(step)
        self._wake(f"The person made a step of their own, {step.id}:\n{_diff(files)}", now=False)
        return step

    async def propose_own(
        self, title: str, note: str, edits: dict[str, tuple[str | None, str]]
    ) -> str:
        """The person changes files themselves, as a step of their own."""
        if not self.copy.exists() or not self.task.ready:
            raise Refused("The safe copy is not ready yet.")
        if self.task.redoing:
            raise Refused("Accept or undo the open edit first.")
        files = self._changes(edits, {})
        if not files:
            raise Refused("Nothing would change.")
        step = self._add_own(title, note, files)
        self.save("own", step=step.id, files=[file.model_dump() for file in files])
        self.go()
        return step.id

    def _changes(
        self, edits: dict[str, tuple[str | None, str]], known: dict[str, FileChange]
    ) -> list[FileChange]:
        """What the person typed, as changes to the files as they are now."""
        files: list[FileChange] = []
        for path, (seen, new) in edits.items():
            new = new.replace("\r\n", "\n")
            if len(new) > MAX_FILE or "\0" in new:
                raise Refused(f"{path} would be too big or not text.")
            if path in known:
                continue
            now = read_text(safe_path(self.copy.folder, path))
            if now is None and self.copy.ignored(path):
                raise Refused(f"{path} is ignored by git, so it would never be saved.")
            if now != seen:
                joined = merge(seen or "", now or "", new, self.copy.folder.parent)
                if now is None or joined is None:
                    raise Refused(
                        f"{path} changed in the same place while you edited. "
                        "Your text is still here: copy it, then open the file again."
                    )
                new = joined
            if new != now:
                files.append(FileChange(path=path, old=now, new=new))
        return files

    async def _run_check(self) -> Outcome | None:
        if self._held:
            return None
        if not self.task.check:
            return Outcome(result="not run")
        self.building = "Running the check"
        self._checking = True
        self.save("check_start")
        try:
            outcome = await self._run_command(self.task.check)
        finally:
            self._checking = False
        async with self._lock:
            await asyncio.to_thread(self.copy.clean)
        return outcome

    # Carrying an edit through

    async def _write(self, files: list[FileChange], message: str) -> None:
        """Save files in the safe copy for an edit. Nothing runs them yet."""
        number = self._number
        async with self._lock:
            if number != self._number:
                raise ToolError("The person has edited again. End your turn now.")
            commit = await asyncio.to_thread(self.copy.write, files, message)
            if commit != self.task.head:
                self.task.commits.append(commit)

    async def _draft(self, step: Step, files: list[FileChange]) -> None:
        try:
            await self._write(files, step.title)
        except Conflict as error:
            raise ToolError(f"{error}. Read the files again.") from error
        redos.drafted(step, files)
        redo = self.task.redo
        if redo is not None:
            redo.by_agent = True
            redo.state = "open"

    async def _reach(self, step: Step, files: list[FileChange]) -> list[Found]:
        """What a change reaches. Steps of the plan it reaches join an open edit."""
        task = self.task
        seen = {found.path for found in step.found if found.fix is not None}
        mine = {path.casefold() for path in step.paths}
        before = task.redo.before if task.redo is not None and task.redoing else {}
        later: dict[str, Step] = {}
        for other in task.code():
            if other is step or (other.written and not task.redoing):
                continue  # what is done is not going to change by itself
            for path in other.paths:
                later.setdefault(path.casefold(), other)
        found = await reach.find(self.copy.folder, files, mine)
        if task.step(step.id) is not step:
            return []  # undone in the meantime
        new: list[Found] = []
        for place in found:
            other = later.get(place.path.casefold())
            if other is None:
                if place.path not in seen:
                    new.append(place)
            elif task.redoing and other.written and other.id not in before:
                redos.reach(task, other)
        kept = [known for known in step.found if known.fix is not None]
        step.found = [*kept, *new]
        self.save("found", step=step.id, found=[place.model_dump() for place in new])
        return new

    def _interrupt(self) -> None:
        """What the agent is doing no longer fits. It goes on at once, told why."""
        self._number += 1
        if self._run is not None:
            self._graced = True  # it did not fail
            self.token = ""
            self._wake(
                "You were interrupted, as the person edited something. Go on from there.", True
            )
            self._run.stop()

    def _hold(self) -> None:
        """Make room for a change to the safe copy."""
        if self._command is not None and not self._checking:
            raise Refused("A command is running in the safe copy. Wait for it, or press Stop.")
        if not self.copy.exists() or not self.task.ready:
            raise Refused("The safe copy is not ready yet.")
        self._interrupt()
        if self._command is not None:
            self._command.stop()

    @contextlib.asynccontextmanager
    async def _change(self) -> AsyncGenerator[None]:
        """The person changes what is already there. Nothing else starts until that is done."""
        self._hold()
        self._held += 1
        try:
            async with self._lock:
                yield
        finally:
            self._held -= 1
            self.kick()

    def _editable(self, id: str) -> Step:
        step = self.task.step(id)
        if step is None or step.type not in ("code", "decision"):
            raise Refused("That box is not there any more.")
        if step.type == "code" and not step.written:
            raise Refused("That step is not written yet.")
        if step.type == "decision" and step.status not in ("done", "redo"):
            raise Refused("That question is still open.")
        return step

    async def edit(self, id: str, edits: dict[str, tuple[str | None, str]]) -> None:
        """The person changes a step that is already written. Each file is (what they saw, new)."""
        step = self._editable(id)
        if step.status == "failed":
            raise Refused("Accept or reject this step first.")
        async with self._change():
            try:
                await self._refuse_outside()
            except Outside as error:
                self._pause("Files in the safe copy were changed outside Stepwise.")
                raise Refused("First say what to do with the files changed outside.") from error
            files = self._changes(edits, {})
            if not files:
                raise Refused("Nothing would change.")
            commit = await asyncio.to_thread(self.copy.write, files, f"Edit: {step.title}")
            redos.begin(self.task, step)
            self.task.commits.append(commit)
            redos.drafted(step, files)
            step.edited = True
        self.task.searching = [*(s for s in self.task.searching if s != id), id]
        self._wake(self._told(step, "The person edited its code:\n" + _diff(files)), False, True)
        self.save("edit", step=id, files=[file.model_dump() for file in files])
        self._carry_on()

    async def reopen(self, id: str, note: str) -> None:
        """The person wants a step that is already written to be different."""
        step = self._editable(id)
        if step.type != "code" or step.status == "failed":
            raise Refused("That step cannot be reopened now.")
        async with self._change():
            redos.begin(self.task, step)
            step.status, step.phase = "redo", "code"
        self.say("you", f"{step.title}: {note}")
        self._wake(
            self._told(step, f"The person asks for this: {note}\nPropose {id} again first."),
            now=True,
            edit=True,
        )
        self.save("reopen", step=id, note=note)
        self._carry_on()

    async def change_answer(self, id: str, answer: str) -> None:
        step = self._editable(id)
        if step.type != "decision" or step.answer == answer:
            raise Refused("Nothing would change.")
        async with self._change():
            redos.begin(self.task, step)
            was, step.answer, step.status = step.answer, answer, "done"
        self.say("you", f"{step.title}: {answer}")
        self._wake(
            self._told(step, f"The person changed the answer from {was!r} to: {answer}"),
            now=True,
            edit=True,
        )
        self.save("change_answer", step=id, answer=answer)
        self._carry_on()

    def _told(self, step: Step, what: str) -> str:
        planned = [s.id for s in redos.later(self.task, step) if s.status == "planned"]
        told = f"The box {step.id} ({step.title}) was edited. {what}"
        if planned:
            told += (
                f"\nIf the sketches no longer fit, update them with `plan`: {', '.join(planned)}."
            )
        return told

    def _carry_on(self) -> None:
        redo = self.task.redo
        if redo is not None and self.task.pending():
            self._wake("Carry the edit through.", now=True, edit=True)
        self.go()
        self._settle_redo()

    def _settle_redo(self) -> None:
        """Once nothing is left to look at, the edit waits for the person, or needs none."""
        task, redo = self.task, self.task.redo
        if redo is None or redo.state != "open" or self.agent_alive or task.paused:
            return
        if task.searching or any(wake.now for wake in task.inbox) or not self._redo_complete():
            return
        if not any(step.status == "drafted" for step in task.steps):
            redo.state, redo.before = "done", {}
            self._wake("The edit is carried through.", now=False)
            self.save("redo_done")
            self.kick()
        elif task.auto or not redo.by_agent:
            self._accept_redo()

    def _redo_complete(self) -> bool:
        redo = self.task.redo
        assert redo is not None
        asked = [step for step in self.task.waiting() if step.id in redo.before]
        return not self.task.pending() and not asked

    def _accept_redo(self) -> None:
        assert self.task.redo is not None
        self.task.redo.state = "checking"
        self.save("redo_accept")
        self.go()

    def accept_redo(self) -> None:
        redo = self.task.redo
        if redo is None or redo.state not in ("open", "failed"):
            raise Refused("There is no edit to accept.")
        if self.agent_alive or self.task.searching or not self._redo_complete():
            raise Refused("The edit is still being carried through.")
        self._accept_redo()

    def keep_redo(self) -> None:
        """Go on with the edit although the check fails."""
        redo = self.task.redo
        if redo is None or redo.state != "failed":
            raise Refused("There is no failed edit.")
        self._finish_redo(Outcome(result="failed"))
        self._wake("The person keeps the edit although the check fails. Go on.", now=False)
        self.save("redo_keep")
        self.go()

    async def undo_redo(self) -> None:
        redo = self.task.redo
        if redo is None or not self.task.redoing:
            raise Refused("There is no open edit to undo.")
        async with self._change():
            if self.task.redo is not redo or not self.task.redoing:
                raise Refused("There is no open edit to undo.")
            await asyncio.to_thread(self.copy.go_back, redo.since)
            redos.undo(self.task)
            self.task.inbox = [wake for wake in self.task.inbox if not wake.edit]
        self.say("app", "The edit and everything it caused is undone.")
        self._wake("The person undid the edit. Files and boxes are as they were before it.", False)
        self.save("redo_undo")
        self.go()

    async def _do_redo_check(self) -> None:
        task, redo = self.task, self.task.redo
        assert redo is not None
        commit = task.head
        outcome = await self._run_check()
        if outcome is None or task.redo is not redo or redo.state != "checking":
            return  # stopped, or edited again
        if outcome.result == "passed":
            task.good = commit
        fails_anyway = task.baseline is not None and task.baseline.result == "failed"
        if outcome.result != "failed" or fails_anyway:
            self._finish_redo(outcome)
            self._wake(f"The person accepted the edit, and its check {outcome.result}.", now=False)
        else:
            told = f"The check failed after the edit. Output:\n{outcome.output[-6000:]}"
            drafted = [step for step in task.steps if step.status == "drafted"]
            for step in drafted:
                step.outcome = outcome
            redo.state = "failed"
            if redo.tries < TRIES:
                redo.tries += 1
                names = ", ".join(step.id for step in drafted)
                told += f"\nPropose a fix in one or more of these steps: {names}. "
                told += f"This is try {redo.tries} of {TRIES}."
                self._wake(told, now=True)
            else:
                self._wake(told, now=False)
                self.say(
                    "app",
                    f"The check still fails after the edit and {TRIES} tries. Edit the code, tell "
                    "the agent what to try, keep it and go on, or undo the edit.",
                )
        self.building = ""
        self.save("redo_checked", result=outcome.result)

    def _finish_redo(self, outcome: Outcome) -> None:
        assert self.task.redo is not None
        for step in self.task.steps:
            if step.status == "drafted":
                step.status, step.phase, step.outcome, step.tries = "done", "build", outcome, 0
        self.task.redo.state, self.task.redo.before = "done", {}

    # The agent lane

    def _next_agent(self) -> Job | None:
        task = self.task
        if task.paused or self._held or not self.copy.exists():
            return None
        if task.searching:
            return self._do_search
        if any(wake.now for wake in task.inbox) or (task.inbox and task.to_draft()):
            return self._do_agent
        return None

    async def _do_search(self) -> None:
        """Look up what the person's own edit reaches, before the agent hears of it."""
        id = self.task.searching[0]
        step = self.task.step(id)
        if step is not None:
            self.doing = "Finding what your edit reaches"
            self._show()
            try:
                files = step.redo_files if self.task.redoing else step.files
                found = await self._reach(step, files)
            finally:
                self.doing = ""
            if found:
                self._wake(describe(step, found), now=True, edit=self.task.redoing)
            elif self.task.pending() and not any(wake.now for wake in self.task.inbox):
                self._wake("Carry the edit through.", now=True, edit=True)
        self.task.searching = [other for other in self.task.searching if other != id]
        self.save("searched", step=id)
        self._settle_redo()

    async def _do_agent(self) -> None:
        task = self.task
        told = list(task.inbox)
        prompt = "\n\n".join(wake.text for wake in told)
        if ready := task.to_draft():
            prompt += "\n\nYou can propose code now for: " + ", ".join(s.id for s in ready)
        if pending := task.pending():
            prompt += (
                "\n\nAn edit may change these. Take them in this order, and for each either call "
                "`propose_code` again (or `decision` with a new choice), or `no_change`: "
            ) + ", ".join(f"{step.id} ({step.title})" for step in pending)
        for step in task.waiting():
            if step.type == "decision":
                prompt += (
                    f"\n\nStill open is the question {step.id}: {step.question} If the person's "
                    "message answers it, record that with `decision` and `choice`."
                )
        if not task.chat and len(task.lines) > 1:
            prompt = recap(task) + "\n\n" + prompt
        chat = task.chat or str(uuid.uuid4())
        self.token = secrets.token_urlsafe(32)
        logs.add_secret(self.token)
        self._graced = False
        self._number += 1
        number = self._number
        order = agents.Task(
            repo=self.copy.folder,
            prompt=prompt,
            time_limit=RUN_LIMIT,
            tools=ToolServer(self._tools_url(), self.token),
            instructions=INSTRUCTIONS,
        )
        began = answered = False
        problem, errors = "", list[str]()
        how = Ended("exited", None)
        self.doing = "Starting"
        task.running = True
        self.save("agent_start", resumed=bool(task.chat))
        try:
            start = self._agent.resume if task.chat else self._agent.start
            self._run = await start(chat, order)
            if number != self._number:  # edited while it was starting
                self._interrupt()
            async with aclosing(self._run.events()) as events:
                async for event in events:
                    match event:
                        case Started(id):
                            began = True
                            task.chat = id
                            del task.inbox[: len(told)]
                            self.doing = "Thinking"
                            self.save("agent_began", chat=id)
                        case Message(text, tools):
                            if text.strip():
                                self.say("agent", text.strip())
                                self.save("said", text=text.strip())
                            self.doing = _doing(tools)
                            self._show()
                        case Result(ok, text):
                            answered = True
                            problem = "" if ok else text
                        case ErrorLine(text):
                            errors = [*errors[-20:], text]
                        case Ended():
                            how = event
                        case _:
                            pass
        finally:
            self._stop_grace()
            self._run = None
            self.token = self.doing = ""
            task.running = False
        self.save("agent_end", how=how.how)
        self._after_agent(began, answered, problem, "\n".join(errors), how)

    def _after_agent(
        self, began: bool, answered: bool, problem: str, errors: str, how: Ended
    ) -> None:
        task = self.task
        if task.paused:
            return
        lost = "no conversation found" in f"{problem} {errors}".lower()
        if lost and task.chat:
            task.chat = ""  # the next run begins a new chat, told where things stand
            if not any(wake.now for wake in task.inbox):
                self._wake("Go on.", now=True)
            self.save("chat_lost")
        elif how.how == "timed out":
            self._wake("You were stopped because you took too long. Go on.", now=True)
            self._pause("The agent took too long, so it was stopped.")
        elif problem or not began or not (answered or self._graced):
            if began:  # what it was told is gone from the inbox
                self._wake("You were interrupted. Go on.", now=True)
            self._pause(problem or errors[-500:] or "The agent ended without an answer.")
        elif (owed := task.pending() or task.to_draft()) and not task.inbox and not task.waiting():
            go_on = "Go on with what is ready."
            if task.nudged or task.finished:
                task.nudged = False
                self._wake(go_on, now=True)
                names = ", ".join(step.title for step in owed)
                self._pause(f"The agent stopped before it was done with: {names}.")
            else:
                task.nudged = True
                self._wake(go_on, now=True)
                self.save("nudge")
        elif task.unchecked() and not task.inbox and not task.nudged:
            task.nudged = True
            step, _ = task.unchecked()[0]
            self._wake(describe(step, [f for f in step.found if f.fix is None]), now=True)
            self.save("nudge")
        self._settle_redo()

    def _start_grace(self) -> None:
        if self._run is not None and self._grace is None:
            self._grace = asyncio.get_running_loop().call_later(GRACE, self._end_agent)

    def _stop_grace(self) -> None:
        if self._grace is not None:
            self._grace.cancel()
            self._grace = None

    def _end_agent(self) -> None:
        if self._run is not None:
            self._graced = True
            self._run.stop()

    # What the person can do

    def load(self) -> None:
        """After a restart: nothing runs until the person says so."""
        task = self.task
        interrupted = task.running
        with contextlib.suppress(GitError):
            task.remotes = [remote.name for remote in pull_request.remotes(self.copy.repo)]
        for step in task.code():  # kept by a version that did not note it
            step.written = step.written or step.status in ("done", "failed")
        if (task.redoing or interrupted) and self.copy.exists():
            with contextlib.suppress(GitError):
                if self.copy.head() != task.head:  # it closed between writing and noting it
                    self.copy.go_back(task.head)
        for step in task.steps:
            if step.status == "working" and step.type in ("code", "command"):
                interrupted = True
                step.status = "accepted" if step.type == "code" else "waiting"
        if task.running:
            task.running = False
            self._wake("Stepwise was closed while you worked. Go on.", now=True)
        if not task.paused and (interrupted or self._next_build() or self._next_agent()):
            self._pause("Stepwise was closed while this was running.")

    def paste(self, text: str) -> None:
        """A full plan, which becomes boxes at once."""
        plan = read_plan(text)
        if self.task.redoing:
            raise Refused("Accept or undo the open edit first.")
        self.say("you", text)
        made = pasted.add(self.task, plan)
        self._wake(text, now=True)
        self._wake(pasted.told(made), now=True)
        self.task.finished, self.task.plan_before = False, None
        self.save("paste", text=text, steps=[step.id for step in made])
        self.go()

    def message(self, text: str, about: str = "") -> None:
        step = self.task.step(about)
        if step is not None:
            self.say("you", text, about)
            self._wake(
                f"About the box {about} ({step.title}) the person says: {text}\n"
                "This is not a verdict. Answer, or propose the step again if they ask for that.",
                now=True,
            )
            self.task.finished = False
            self.save("message", text=text, step=about)
            self.go()
            return
        asked = [step for step in self.task.waiting() if step.type == "decision"]
        if len(asked) == 1:
            said = text.strip().rstrip(".!").casefold()
            for option in asked[0].options:
                if said == option.casefold():
                    self.answer(asked[0].id, option)
                    return
        self.say("you", text)
        self._wake(text, now=True)
        self.task.finished = False
        self.save("message", text=text)
        self.go()

    def go(self) -> None:
        """Carry on after a pause. Does nothing but start what is due."""
        if self.task.paused and not self.task.outside:
            self.task.paused = ""
            self.save("go")
        self.kick()

    def resume(self) -> None:
        """The person pressed Continue."""
        due = self._has_work_after_pause()
        if not due and self.task.paused:
            self._wake("Go on.", now=True)
        self.go()

    def _has_work_after_pause(self) -> bool:
        paused, self.task.paused = self.task.paused, ""
        due = self._next_build() is not None or self._next_agent() is not None
        self.task.paused = paused
        return due or bool(self.task.waiting())

    def stop(self) -> None:
        self.task.paused = "You stopped it."
        if self._run is not None:
            self._graced = True  # it did not fail
            self._wake("The person stopped you. Go on from there.", now=True)
        self._stop_running()
        self.save("stop")

    def start(self) -> None:
        if not self.task.started:
            self.task.started = True
            self._wake("The person pressed Start. Propose code for the steps that are ready.", True)
            self.save("start")
        self.go()

    def set_auto(self, auto: bool) -> None:
        self.task.auto = auto
        self.save("auto", auto=auto)

    def set_commands(self, setup: str, check: str) -> None:
        if self.building:
            raise Refused("A command is running. Wait for it, or press Stop.")
        task = self.task
        task.setup, task.check, task.ready = setup, check, False
        task.good, task.baseline = "", None
        self.save("commands", setup=setup, check=check)
        self.go()

    def _waiting(self, id: str, type: str) -> Step:
        step = self.task.step(id)
        if step is None or step.type != type:
            raise Refused("That box is not there any more.")
        if step.status != "waiting":
            raise Refused("That box is not waiting for you any more.")
        return step

    def answer(self, id: str, text: str) -> None:
        step = self._waiting(id, "decision")
        step.answer, step.status = text, "done"
        if self.task.redoing:
            step.cause = step.cause or "changed"
            for other in redos.later(self.task, step):
                redos.reach(self.task, other)
        self.say("you", f"{step.question}\n{text}")
        self._wake(f"The person decided {step.id}: {step.question} Answer: {text}", now=True)
        self.save("answer", step=id, answer=text)
        self.go()

    def accept(self, id: str, revision: int, edits: dict[str, tuple[str | None, str]]) -> None:
        """Take the code as it is, or as the person changed it."""
        step = self.task.step(id)
        if step is None or step.type != "code" or step.status not in ("waiting", "failed"):
            raise Refused("That step is not waiting for you any more.")
        if step.revision != revision:
            raise Refused("The agent changed this step while you read it. Read it again.")
        files = [file.model_copy() for file in step.files]
        if step.status == "failed":  # what was written already is what the edit starts from
            if not edits:
                raise Refused("Change the code first, or keep it and go on.")
            files = self._current(step)
        known = {file.path: file for file in files if file.new is not None}
        more = self._changes(edits, known)
        for path, (_, text) in edits.items():
            if path in known:
                known[path].new = text.replace("\r\n", "\n")
        files += more
        changed = [f for f in files if f.source or f.new != f.old]
        if not changed:
            raise Refused("Nothing would change. Reject the step instead.")
        step.edited = step.edited or any(
            f.new != g.new for f in files for g in step.files if f.path == g.path
        )
        step.edited = step.edited or bool(more)
        step.files = changed
        step.paths = list(dict.fromkeys([*step.paths, *(file.path for file in changed)]))
        step.revision += 1
        if step.status == "waiting" and not step.tries:
            until = time.monotonic() + UNDO
            self._last = _Accepted(id, self.task.head, self.task.good, until)
        step.status = "accepted"
        self.save("accept", step=id, edited=step.edited, files=[f.model_dump() for f in changed])
        self.go()

    def accept_all(self, ids: list[str]) -> None:
        """Several steps with one click: the boilerplate, or all that wait."""
        for id in ids:
            step = self.task.step(id)
            if step is not None and step.type == "code" and step.status == "waiting":
                step.status = "accepted"
        self.save("accept_all", steps=ids)
        self.go()

    def accept_rest(self) -> None:
        """What waits now and every step still to come, until the person rejects one."""
        waiting = [step for step in self.task.waiting() if step.type == "code"]
        self.task.auto = True
        if waiting:
            names = ", ".join(step.title for step in waiting)
            self.say("app", f"Accepted together: {names}")
        self.accept_all([step.id for step in waiting])
        self._settle_redo()

    async def undo_accept(self, id: str) -> None:
        last, step = self._last, self.task.step(id)
        if last is None or step is None or last.id != id or time.monotonic() > last.until + 2:
            raise Refused("It is too late to undo that. Use Reopen instead.")
        if self.task.redoing or len(self.task.commits) > self.task.commits.index(last.head) + 2:
            raise Refused("More has been written since. Use Reopen instead.")
        self._last = None
        if step.written or step.status == "working":
            async with self._change():
                await asyncio.to_thread(self.copy.go_back, last.head)
                del self.task.commits[self.task.commits.index(last.head) + 1 :]
                self.task.good = last.good
                step.written = False
                for other in redos.later(self.task, step):
                    if other.type == "code" and not other.written and other.files:
                        other.status, other.phase, other.files = "planned", "plan", []
        step.status, step.phase, step.outcome = "waiting", "code", None
        step.revision += 1
        self.task.searching = [other for other in self.task.searching if other != id]
        self._wake(f"The person took back their accept of {id}. It is not written.", now=False)
        self.save("undo_accept", step=id)
        self.go()

    def edit_plan(self, kind: str, act: Callable[[], object], told: str) -> None:
        """The person changes the plan on the map."""
        try:
            act()
        except plan_edits.PlanRefused as error:
            raise Refused(str(error)) from error
        self._wake(f"The person edited the plan: {told}", now=False)
        self.save(kind, told=told)
        self.kick()

    def whole(self) -> list[FileChange]:
        """The whole change by file, as it would be applied."""
        task = self.task
        until = task.good if task.check and task.good else task.head
        files: list[FileChange] = []
        for path in self.copy.changes(task.base, until):
            try:
                old, new = (self.copy.text_at(c, path) for c in (task.base, until))
                files.append(FileChange(path=path, old=old, new=new))
            except PathRefused:
                files.append(FileChange(path=path, old=None, new=None, source=until))
        return files

    def _current(self, step: Step) -> list[FileChange]:
        """The step's files as they are in the safe copy now."""
        kept = {file.path for file in step.files if file.source}  # not text, so not to be edited
        files: list[FileChange] = []
        for path in step.paths:
            if path in kept:
                continue
            with contextlib.suppress(PathRefused):
                if (now := read_text(safe_path(self.copy.folder, path))) is not None:
                    files.append(FileChange(path=path, old=now, new=now))
        return files

    def reject(self, id: str, note: str) -> None:
        step = self.task.step(id)
        if step is None or step.type != "code" or step.status not in ("waiting", "failed"):
            raise Refused("That step is not waiting for you any more.")
        self.task.auto = False  # whoever rejects wants to look
        said = "asked for a change to" if step.status == "failed" else "rejected"
        if step.status == "waiting":
            # Without a fix on its way, a step that is already written stays failed.
            step.status = "failed" if step.tries else "planned"
            step.phase = "build" if step.tries else "plan"
        else:
            step.tries = 1
        self.say("you", f"{step.title}: {note}")
        self._wake(f"The person {said} step {step.id}: {note}\nPropose it again.", now=True)
        self.save("reject", step=id, note=note)
        self.go()

    def keep(self, id: str) -> None:
        """Go on although the check fails."""
        step = self.task.step(id)
        if step is None or step.type != "code" or step.status != "failed":
            raise Refused("That step has no failed check any more.")
        step.status, step.tries = "done", 0
        self.task.inbox = [w for w in self.task.inbox if f"fix for step {id}." not in w.text]
        self._wake(f"The person keeps step {id} although its check fails. Go on.", now=False)
        self.save("keep", step=id)
        self.go()

    def allow(self, id: str) -> None:
        self._waiting(id, "command").status = "accepted"
        self.save("allow", step=id)
        self.go()

    def decline(self, id: str, note: str) -> None:
        step = self._waiting(id, "command")
        step.status = "declined"
        self._wake(f"The person declined the command {step.command!r}. {note}", now=True)
        self.save("decline", step=id, note=note)
        self.go()

    async def apply(self, anyway: bool) -> list[str]:
        """Bring the last good version into the person's own folder."""
        task = self.task
        if anyway and task.redoing:
            raise Refused("Accept or undo the edit first.")
        until = task.good if task.check and not anyway else task.head
        if not until:
            raise Refused("No version has passed its check yet.")
        since = task.applied or task.base
        if not task.is_newer(until, since):
            raise Refused("There is nothing new to apply.")
        try:
            paths = await asyncio.to_thread(self.copy.apply, since, until)
        except Conflict as error:
            self.save("apply_refused", why=str(error))
            raise Refused(
                "Your own files have changed in the same places, so nothing was changed.\n"
                f"{error}\nThe work is also on the branch {task.branch}."
            ) from error
        task.applied = until
        self.say("app", f"Applied to your folder: {', '.join(paths)}")
        self.save("apply", commit=until, paths=paths)
        return paths

    # The pull request

    async def pr_view(
        self, remote: str, base: str, prefer: tuple[str, str] = ("", "")
    ) -> dict[str, Any]:
        was = self.task.remotes
        await self._look_for_remotes()
        if self.task.remotes != was:
            self.save("remotes")
        seen = await asyncio.to_thread(
            pull_request.view, self.copy.repo, self.task, remote, base, prefer
        )
        return {**seen, "ready": self._pr_ready()}

    async def make_pr(self, pr: PullRequest) -> None:
        """Make the branch in the person's repo. Nothing leaves this computer."""
        async with self._pr_lock:
            if not self._pr_ready():
                raise Refused("First every step has to be accepted.")
            await self._look_for_remotes()
            known = self.task.remotes
            if pr.remote not in (known or [""]):
                raise Refused(f"There is no remote {pr.remote}.")
            made = await self._pull(pull_request.make, self.copy.repo, self.task, pr)
            self.task.pr = made
            self.say("app", f"The branch {made.branch} is in your repo. Nothing was sent.")
            self.save("pr", commit=made.commit, branch=made.branch)

    async def push_pr(self, commit: str, url: str) -> None:
        """Send the branch, as the person pressed for. The only thing here that leaves."""
        async with self._pr_lock:
            pr = self.task.pr
            if pr is None or not pr.remote or pr.commit != commit:
                raise Refused("The branch is not what you saw. Look at it again.")
            if pr.pushed == pr.commit:
                raise Refused("That is pushed already.")
            await self._pull(pull_request.push, self.copy.repo, pr, url)
            pr.pushed = pr.commit
            self.say("app", f"Pushed {pr.branch} to {url}")
            self.save("pr_pushed", commit=pr.commit, branch=pr.branch)

    async def run_review_command(
        self, commit: str, command: list[str], seconds: float
    ) -> dict[str, Any]:
        """Run the person's own review command for the branch, as they pressed for.

        Only once the branch is made and is the code as it is now. Nothing is checked out here.
        """
        async with self._pr_lock:
            pr = self.task.pr
            if pr is None:
                raise Refused("Make the branch first.")
            if pr.source != self.task.head:
                raise Refused("The code has changed since the branch was made. Update the branch.")
            if pr.commit != commit:
                raise Refused("The branch is not what you saw. Look at it again.")
            if not command:
                raise Refused("No review command is set. Set review_command in the settings.")
            ref = f"refs/heads/{pr.branch}"
            now = await asyncio.to_thread(
                git, self.copy.repo, "rev-parse", "-q", "--verify", ref, check=False
            )
            if now.decode().strip() != pr.commit:
                raise Refused(
                    f"The branch {pr.branch} was changed by someone else. Nothing was run."
                )
            if self._reviewing:
                raise Refused("The review command is running already.")
            self._reviewing = True
        try:
            ran = await review_command.run(command, self.copy.repo, pr, seconds)
        except review_command.ReviewRefused as error:
            raise Refused(str(error)) from error
        finally:
            self._reviewing = False
        if self.task.pr is not pr:
            return ran.shown()  # the branch was made again meanwhile; this is about the old one
        pr.review = ReviewRun(
            commit=pr.commit,
            code=ran.code,
            seconds=ran.seconds,
            url=ran.url,
            output=ran.output[-10_000:],
            timed_out=ran.timed_out,
            at=time.time(),
        )
        self.save("pr_review_command", commit=pr.commit, code=ran.code, seconds=ran.seconds)
        return ran.shown()

    async def _pull[**P, T](self, act: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
        try:
            return await asyncio.to_thread(act, *args, **kwargs)
        except pull_request.PullRefused as error:
            raise Refused(str(error)) from error

    async def review(self, text: str) -> str:
        """A comment on the pull request, or a failed check there. Opens the step it is about."""
        named = text.replace("\\", "/").casefold()
        for step in reversed(self.task.code()):
            paths = sorted(step.paths, key=len, reverse=True)
            about = any(_names(path.casefold(), named) for path in paths)
            if about and step.written and step.status in ("done", "redo", "drafted"):
                await self.reopen(step.id, f"A review of the pull request says: {text}")
                return step.id
        self.message(f"A review of the pull request says: {text}")
        return ""

    # For the window

    def saved_state(self) -> Literal["empty", "unchecked", "ready", "updating", "failing"]:
        task = self.task
        if task.head == task.base:
            return "empty"
        if not task.check:
            return "unchecked"
        if task.redoing and task.redo is not None and task.redo.state != "failed":
            return "updating"
        if task.head == task.good:
            return "ready"
        return "updating" if self.building or self.agent_alive else "failing"

    def view(self) -> dict[str, Any]:
        task = self.task
        seen = task.model_dump(
            exclude={
                "inbox",
                "chat",
                "steps",
                "baseline",
                "commits",
                "redo",
                "plan_before",
            }
        )
        redo = task.redo
        seen["redo"] = redo and {
            "state": redo.state,
            "roots": redo.roots,
            "caused": [step.id for step in redos.caused(task)],
            "pending": len(task.pending()),
            "complete": not self.agent_alive and not task.searching and self._redo_complete(),
        }
        seen["can_undo_plan"] = task.plan_before is not None
        seen["steps"] = [self._box(step) for step in task.steps]
        good = task.good or task.base
        since = task.applied or task.base
        return {
            **seen,
            "baseline": task.baseline.result if task.baseline else None,
            "doing": self.doing,
            "agent": self.agent_alive,
            "building": self.building,
            "saved": self.saved_state(),
            "undo": self._undo_left(),
            "head": task.head,
            "can_pull": self._pr_ready(),
            "baseline_output": self._baseline_output(),
            "queued": sum(wake.now for wake in task.inbox) if self.agent_alive else 0,
            "can_apply": task.is_newer(good if task.check else task.head, since),
            "can_apply_anyway": bool(task.check)
            and not task.redoing
            and task.head != task.good
            and task.is_newer(task.head, since),
        }

    def _undo_left(self) -> dict[str, Any] | None:
        last = self._last
        left = last.until - time.monotonic() if last else 0
        return {"id": last.id, "left": round(left, 1)} if last and left > 0 else None

    def _baseline_output(self) -> str:
        """Why the check fails although nothing has changed yet."""
        first = self.task.baseline
        if first is None or first.result != "failed" or self.task.head != self.task.base:
            return ""
        hint = ""
        if "tzdata" in first.output or "ZoneInfoNotFound" in first.output:
            hint = "Windows has no time zone data: the repo needs the tzdata package.\n\n"
        return hint + first.output[-6000:]

    def _box(self, step: Step) -> dict[str, Any]:
        box = step.model_dump(exclude={"files", "redo_files", "outcome"})
        box["open"] = self.task.is_open(step)
        box["result"] = step.outcome.result if step.outcome else None
        box["seconds"] = step.outcome.seconds if step.outcome else 0
        return box

    def details(self, id: str) -> dict[str, Any]:
        step = self.task.step(id)
        if step is None:
            raise Refused("That box is not there any more.")
        files = self._current(step) if step.status == "failed" else step.files
        redo = self.task.redo
        is_root = redo is not None and id in redo.roots
        others = redos.caused(self.task) if is_root else []
        was = redo.before if redo is not None else {}
        outcome = step.outcome  # an edited decision has none, but what it changed does
        if is_root and outcome is None:
            outcome = next((other.outcome for other in others if other.outcome), None)
        return {
            "id": step.id,
            "revision": step.revision,
            "status": step.status,
            "files": [file.model_dump() for file in files],
            "output": outcome.output if outcome else "",
            # What an edit starts from: the files as they are in the safe copy.
            "now": [f.model_dump() for f in self._current(step)] if step.written else [],
            "redo_files": [file.model_dump() for file in step.redo_files],
            "caused": [
                {
                    "id": other.id,
                    "title": other.title,
                    "cause": other.cause,
                    "label": other.label,
                    "was_accepted": (before := was.get(other.id)) is not None
                    and before.status == "done",
                    "files": [file.model_dump() for file in other.redo_files],
                }
                for other in others
            ],
        }


def _names(path: str, text: str) -> bool:
    return re.search(rf"(?<![\w/.-]){re.escape(path)}(?![\w/])", text) is not None


def _diff(files: list[FileChange]) -> str:
    """The change in the usual form, for the agent."""
    parts: list[str] = []
    for file in files:
        old, new = (text.splitlines() if text else [] for text in (file.old, file.new))
        parts += difflib.unified_diff(old, new, file.path, file.path, lineterm="", n=2)
    return "\n".join(parts)[:12_000]


def _doing(tools: tuple[str, ...]) -> str:
    if not tools:
        return "Thinking"
    words = {"Read": "Reading", "Glob": "Looking for files", "Grep": "Searching"}
    return words.get(tools[-1], "Writing")
