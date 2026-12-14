"""What the person can do to the plan itself. Only to steps that have no code yet."""

import re
from typing import Literal

from stepwise_app.models import Step, Task

type Others = Literal["with", "unlink"]
"""Steps that need the one that goes: they go too, or keep what that one needed."""


class PlanRefused(Exception):
    pass


def _open(task: Task, id: str, *statuses: str) -> Step:
    step = task.step(id)
    if step is None or step.type != "code" or step.status not in statuses:
        raise PlanRefused("That step cannot be taken out of the plan any more.")
    return step


def users(task: Task, id: str) -> list[Step]:
    """Planned steps that need this one, also by way of others."""
    reached = {id}
    size = 0
    while size != len(reached):
        size = len(reached)
        reached |= {step.id for step in task.code() if reached & set(step.needs)}
    return [s for s in task.code() if s.id in reached - {id} and s.status == "planned"]


def _remember(task: Task) -> None:
    task.plan_before = [step.model_copy(deep=True) for step in task.steps]


def _unlink(task: Task, step: Step) -> None:
    for other in task.steps:
        if step.id in other.needs:
            rest = [need for need in other.needs if need != step.id]
            other.needs = list(dict.fromkeys([*rest, *step.needs]))


def _going(task: Task, id: str, others: Others) -> list[Step]:
    step = _open(task, id, "planned")
    return [step, *(users(task, id) if others == "with" else [])]


def remove(task: Task, id: str, others: Others) -> list[Step]:
    going = _going(task, id, others)
    _remember(task)
    for step in going:
        _unlink(task, step)
        task.dropped.append(step.id)
    task.steps = [step for step in task.steps if step not in going]
    return going


def put_off(task: Task, id: str, others: Others) -> list[Step]:
    going = _going(task, id, others)
    _remember(task)
    for step in going:
        step.status = "later"
    for step in task.steps:
        if step.status != "later":
            for gone in going:
                if gone.id in step.needs:
                    rest = [need for need in step.needs if need != gone.id]
                    kept = [n for n in gone.needs if n not in {g.id for g in going}]
                    step.needs = list(dict.fromkeys([*rest, *kept]))
    return going


def bring_back(task: Task, id: str) -> list[Step]:
    """Back into the plan, with the put-off steps it needs."""
    coming = [_open(task, id, "later")]
    _remember(task)
    for step in coming:
        needed = (task.step(need) for need in step.needs)
        coming += [s for s in needed if s is not None and s.status == "later" and s not in coming]
    for step in coming:
        step.status = "planned"
    return coming


def add(task: Task, title: str, note: str, path: str, needs: list[str]) -> Step:
    for need in needs:
        if (step := task.step(need)) is None or step.type in ("goal", "check", "pr"):
            raise PlanRefused("It needs a box that is not there any more.")
    _remember(task)
    base = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:24] or "step"
    number = 1
    while task.step(f"my-{base}-{number}") is not None:
        number += 1
    step = Step(
        id=f"my-{base}-{number}",
        type="code",
        title=title,
        note=note,
        needs=needs,
        paths=[path] if path else [],
        mine=True,
        line=task.lines[-1].id if task.lines else 0,
    )
    task.steps.append(step)
    return step


def undo(task: Task) -> None:
    """Take back the last edit of the plan. What has moved on since then stays as it is."""
    before = task.plan_before
    if before is None:
        raise PlanRefused("There is no plan edit to undo.")
    known = {step.id for step in before}
    task.steps = [
        step for step in task.steps if step.id in known or not (step.mine and not step.files)
    ]
    for index, was in enumerate(before):
        step = task.step(was.id)
        if step is None:
            task.steps.insert(min(index, len(task.steps)), was)
        elif step.status in ("planned", "later") and was.status in ("planned", "later"):
            step.status, step.needs = was.status, was.needs
    ids = {step.id for step in task.steps}
    for step in task.steps:
        step.needs = [need for need in step.needs if need in ids]
    task.dropped = [id for id in task.dropped if id not in ids]
    task.plan_before = None
