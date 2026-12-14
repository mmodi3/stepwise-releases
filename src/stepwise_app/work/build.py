"""The build lane: writes accepted code to the safe copy and runs the person's commands."""

import asyncio
from functools import partial

from stepwise_app import pull_request
from stepwise_app.git import GitError
from stepwise_app.models import (
    FileChange,
    Outcome,
    Step,
)
from stepwise_app.programs import Command
from stepwise_app.safe_copy import (
    MAX_FILE,
    Conflict,
    PathRefused,
    merge,
    read_text,
    safe_path,
)
from stepwise_app.work import limits
from stepwise_app.work.base import (
    Job,
    Outside,
    Refused,
    WorkBase,
    unified_diff,
)


class BuildLane(WorkBase):
    """The build lane: writes accepted code to the safe copy and runs the person's commands."""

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
        command = self._command = Command(line, self.copy.folder, limits.COMMAND_LIMIT)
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
            if step.tries < limits.TRIES:
                step.tries += 1
                tries = f"try {step.tries} of {limits.TRIES}"
                told += f"\nPropose a fix for step {step.id}. This is {tries}."
                self._wake(told, now=True)
            else:
                self._wake(told, now=False)
                self.say(
                    "app",
                    f"{step.title}: the check still fails after {limits.TRIES} tries. "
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
        self._wake(
            f"The person made a step of their own, {step.id}:\n{unified_diff(files)}", now=False
        )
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
