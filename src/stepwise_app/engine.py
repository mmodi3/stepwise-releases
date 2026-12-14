"""Moves one task on: runs the agent, writes accepted code, checks it, and knows when to wait.

Two lanes work side by side. The agent lane reads and proposes. The build lane writes to the safe
copy and runs the person's commands there. When neither has anything to do, nothing runs at all.
"""

import time
import uuid
from pathlib import Path

from stepwise_app import pasted
from stepwise_app.models import (
    Line,
    Repo,
    Step,
    Task,
    Wake,
)
from stepwise_app.safe_copy import (
    RepoInfo,
)
from stepwise_app.work.actions import PersonActions
from stepwise_app.work.agent_lane import AgentLane
from stepwise_app.work.base import Refused, read_plan
from stepwise_app.work.build import BuildLane
from stepwise_app.work.pull_requests import PullRequests
from stepwise_app.work.redo import CarryEdits
from stepwise_app.work.view import WindowView

__all__ = ["Refused", "Work", "new_task", "read_plan"]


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


class Work(BuildLane, CarryEdits, AgentLane, PersonActions, PullRequests, WindowView):
    """One task and what is being done for it right now. Each part is in stepwise_app.work."""
