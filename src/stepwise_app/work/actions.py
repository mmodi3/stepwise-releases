"""What the person can do: answer, accept, reject, edit the plan, apply."""

import asyncio
import contextlib
import time
from collections.abc import Callable

from stepwise_app import pasted, plan_edits, pull_request
from stepwise_app import redo as redos
from stepwise_app.git import GitError
from stepwise_app.models import (
    FileChange,
    Step,
)
from stepwise_app.safe_copy import (
    Conflict,
    PathRefused,
    read_text,
    safe_path,
)
from stepwise_app.work import limits
from stepwise_app.work.base import (
    Accepted,
    Refused,
    WorkBase,
    read_plan,
)


class PersonActions(WorkBase):
    """What the person can do: answer, accept, reject, edit the plan, apply."""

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
            until = time.monotonic() + limits.UNDO
            self._last = Accepted(id, self.task.head, self.task.good, until)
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
