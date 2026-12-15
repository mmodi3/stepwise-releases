"""What the window is sent about a task."""

import difflib
import time
from functools import lru_cache
from typing import Any, Literal

from stepwise_app import redo as redos
from stepwise_app.models import (
    Step,
)
from stepwise_app.work.base import (
    Refused,
    WorkBase,
)


@lru_cache(maxsize=512)
def _counted(old: str, new: str) -> tuple[int, int]:
    """Lines added and removed between two texts."""
    added = removed = 0
    for line in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0):
        if line.startswith("+") and not line.startswith("+++"):
            added += 1
        elif line.startswith("-") and not line.startswith("---"):
            removed += 1
    return added, removed


def counts(step: Step) -> tuple[int, int] | None:
    """What a written step adds and removes, for its card on the chart."""
    if not step.files:
        return None
    added = removed = 0
    for file in step.files:
        if file.source or file.size:
            continue  # not text
        plus, minus = _counted(file.old or "", file.new or "")
        added += plus
        removed += minus
    return added, removed


class WindowView(WorkBase):
    """What the window is sent about a task."""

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
        box["counts"] = counts(step)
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
