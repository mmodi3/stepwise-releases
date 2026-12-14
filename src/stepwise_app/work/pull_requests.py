"""The pull request, and the person's own review command."""

import asyncio
import time
from collections.abc import Callable
from typing import Any

from stepwise_app import pull_request, review_command
from stepwise_app.git import git
from stepwise_app.models import (
    PullRequest,
    ReviewRun,
)
from stepwise_app.work.base import (
    Refused,
    WorkBase,
    mentions,
)


class PullRequests(WorkBase):
    """The pull request, and the person's own review command."""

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
            about = any(mentions(path.casefold(), named) for path in paths)
            if about and step.written and step.status in ("done", "redo", "drafted"):
                await self.reopen(step.id, f"A review of the pull request says: {text}")
                return step.id
        self.message(f"A review of the pull request says: {text}")
        return ""
