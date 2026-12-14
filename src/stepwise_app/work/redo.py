"""Carrying an edit through later steps, and checking the result."""

import asyncio
import contextlib
from collections.abc import AsyncGenerator

from stepwise_app import reach
from stepwise_app import redo as redos
from stepwise_app.mcp import ToolError
from stepwise_app.models import (
    FileChange,
    Found,
    Outcome,
    Step,
)
from stepwise_app.safe_copy import (
    Conflict,
)
from stepwise_app.work import limits
from stepwise_app.work.base import (
    Outside,
    Refused,
    WorkBase,
    unified_diff,
)


class CarryEdits(WorkBase):
    """Carrying an edit through later steps, and checking the result."""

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
        self._wake(
            self._told(step, "The person edited its code:\n" + unified_diff(files)), False, True
        )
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
            if redo.tries < limits.TRIES:
                redo.tries += 1
                names = ", ".join(step.id for step in drafted)
                told += f"\nPropose a fix in one or more of these steps: {names}. "
                told += f"This is try {redo.tries} of {limits.TRIES}."
                self._wake(told, now=True)
            else:
                self._wake(told, now=False)
                self.say(
                    "app",
                    f"The check still fails after the edit and {limits.TRIES} tries. Edit the "
                    "code, tell the agent what to try, keep it and go on, or undo the edit.",
                )
        self.building = ""
        self.save("redo_checked", result=outcome.result)

    def _finish_redo(self, outcome: Outcome) -> None:
        assert self.task.redo is not None
        for step in self.task.steps:
            if step.status == "drafted":
                step.status, step.phase, step.outcome, step.tries = "done", "build", outcome, 0
        self.task.redo.state, self.task.redo.before = "done", {}
