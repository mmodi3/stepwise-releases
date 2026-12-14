"""The agent lane: runs the agent, and gives it a grace period to end its turn."""

import asyncio
import secrets
import uuid
from contextlib import aclosing

from stepwise_app import agent as agents
from stepwise_app import logs
from stepwise_app.agent import ToolServer
from stepwise_app.agent_tools import describe
from stepwise_app.events import Ended, ErrorLine, Message, Result, Started
from stepwise_app.prompts import INSTRUCTIONS, recap
from stepwise_app.work import limits
from stepwise_app.work.base import (
    Job,
    WorkBase,
    doing_label,
)


class AgentLane(WorkBase):
    """The agent lane: runs the agent, and gives it a grace period to end its turn."""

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
            time_limit=limits.RUN_LIMIT,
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
                            self.doing = doing_label(tools)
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
            self._grace = asyncio.get_running_loop().call_later(limits.GRACE, self._end_agent)

    def _stop_grace(self) -> None:
        if self._grace is not None:
            self._grace.cancel()
            self._grace = None

    def _end_agent(self) -> None:
        if self._run is not None:
            self._graced = True
            self._run.stop()
