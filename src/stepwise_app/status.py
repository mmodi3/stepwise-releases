"""Where tasks stand, read straight from the data folder for `stepwise-app status` and `tasks`.

Only reads: the database is opened read only, the window's lock is not taken, and nothing is
logged or written, so this works the same whether or not the app is open.
"""

import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from stepwise_app.models import Step, Task

OUTPUT_LINES = 20
"""Lines of a failed check's output that are shown."""

_WHY = {
    "code": "review",
    "command": "command",
    "pr": "pull request",
}
_WORDS = {
    "review": "needs your review",
    "decision": "needs your answer",
    "question": "needs your answer",
    "command": "needs your go-ahead to run",
    "pull request": "is ready for you to make the branch",
    "failed check": "failed its check",
    "failed command": "failed",
}


class NotFound(Exception):
    """No task matches, with what to tell the person."""


def _connect(file: Path) -> sqlite3.Connection | None:
    """The database, read only, or None when there is none yet.

    The app keeps it in WAL mode. With the app closed there is no write-ahead file and the
    database is read as a file that does not change, which makes no side files. With the app
    open, its side files are there and are read with it, so the latest saves are seen.
    """
    if not file.is_file():
        return None
    wal = file.with_name(file.name + "-wal")
    how = "mode=ro" if wal.exists() else "immutable=1"
    return sqlite3.connect(f"{file.as_uri()}?{how}", uri=True)


def load(home: Path) -> list[tuple[Task, float]]:
    """Every task, with when it last changed, newest first."""
    db = _connect(home / "stepwise.db")
    if db is None:
        return []
    with closing(db):
        try:
            bodies = db.execute("select body from tasks").fetchall()
            rows = db.execute("select task, max(at), max(number) from events group by task")
            last = {task: (float(at), number) for task, at, number in rows.fetchall()}
        except sqlite3.Error:
            return []
    found: list[tuple[Task, float, int]] = []
    for (body,) in bodies:
        try:
            task = Task.model_validate_json(body)
        except ValidationError:
            continue
        at, number = last.get(task.id, (task.created, 0))
        found.append((task, at, number))
    # The event numbers say which changed last also within one millisecond.
    found.sort(key=lambda row: (row[2], row[1]), reverse=True)
    return [(task, at) for task, at, _ in found]


def _within(folder: Path, repo: str) -> bool:
    return folder == Path(repo) or folder.is_relative_to(repo)


def choose(
    found: list[tuple[Task, float]], id: str | None = None, repo: Path | None = None
) -> tuple[Task, float]:
    """The task with that id (or the only one it begins), the newest for the repo, or the
    newest of all."""
    if id is not None:
        same = [pair for pair in found if pair[0].id == id] or [
            pair for pair in found if pair[0].id.startswith(id)
        ]
        if len(same) != 1:
            raise NotFound(f"No task {id!r}." if not same else f"More than one task begins {id!r}.")
        return same[0]
    if repo is not None:
        folder = repo.resolve()
        mine = [pair for pair in found if _within(folder, pair[0].repo)]
        if not mine:
            raise NotFound(f"No task for {folder}.")
        return mine[0]
    if not found:
        raise NotFound("No tasks yet.")
    return found[0]


def _numbers(task: Task) -> dict[str, int]:
    return {step.id: number for number, step in enumerate(task.code(), 1)}


def _result(step: Step) -> str | None:
    return step.outcome.result if step.outcome else None


def _tail(text: str) -> list[str]:
    return text.rstrip().splitlines()[-OUTPUT_LINES:]


def _needs_you(task: Task, numbers: dict[str, int]) -> list[dict[str, Any]]:
    """The steps only the person can move on, in plan order, with why."""
    found: list[dict[str, Any]] = []
    for step in task.steps:
        if step.status == "waiting":
            if step.type == "decision":
                why = "decision" if step.options else "question"
            else:
                why = _WHY.get(step.type, "review")
        elif step.status == "failed":
            why = "failed command" if step.type == "command" else "failed check"
        else:
            continue
        found.append(
            {
                "step": step.id,
                "number": numbers.get(step.id),
                "kind": step.type,
                "title": step.title,
                "why": why,
                "question": step.question,
                "options": step.options,
                "command": step.command,
                "output": _tail(step.outcome.output)
                if why.startswith("failed") and step.outcome
                else [],
            }
        )
    return found


def _count(task: Task) -> dict[str, int]:
    """The code steps: passed their check, kept (done without a passing check), waiting for
    the person, planned (not done yet), failed, and taken out (declined or later)."""
    counts: dict[str, int] = dict.fromkeys(
        ("passed", "kept", "waiting", "planned", "failed", "out"), 0
    )
    for step in task.code():
        if step.status == "done":
            counts["passed" if _result(step) == "passed" else "kept"] += 1
        elif step.status == "waiting":
            counts["waiting"] += 1
        elif step.status == "failed":
            counts["failed"] += 1
        elif step.status in ("declined", "later"):
            counts["out"] += 1
        else:
            counts["planned"] += 1
    return counts


def report(task: Task, updated: float) -> dict[str, Any]:
    """Where one task stands. The shape is kept stable for agents that read it."""
    numbers = _numbers(task)
    by_id = {step.id: step for step in task.steps}
    goal = task.step("goal")
    pr = task.pr
    baseline = task.baseline
    return {
        "id": task.id,
        "repo": task.repo,
        "title": task.title,
        "goal": goal.note if goal else task.title,
        "created": task.created,
        "updated": updated,
        "mode": "automatic" if task.auto else "approve",
        "started": task.started,
        "finished": task.finished,
        "paused": task.paused,
        "commands": {"setup": task.setup, "check": task.check},
        "baseline_failed": bool(
            baseline and baseline.result == "failed" and task.head == task.base
        ),
        "needs_you": _needs_you(task, numbers),
        "counts": _count(task),
        "steps": [
            {
                "id": step.id,
                "number": numbers.get(step.id),
                "kind": step.type,
                "title": step.title,
                "status": step.status,
                "result": _result(step),
                "needs": [need for need in step.needs if need in by_id],
                "paths": step.paths,
            }
            for step in task.steps
            if step.type != "goal"
        ],
        "decisions": [
            {"id": step.id, "title": step.title, "question": step.question, "answer": step.answer}
            for step in task.steps
            if step.type == "decision"
        ],
        "applied": bool(task.applied),
        "applied_latest": bool(task.applied) and task.applied == task.head,
        "branch": pr.branch if pr and pr.commit else None,
        "pushed": bool(pr and pr.pushed),
    }


def listing(found: list[tuple[Task, float]], repo: Path | None = None) -> list[dict[str, Any]]:
    folder = repo.resolve() if repo is not None else None
    return [
        {
            "id": task.id,
            "repo": task.repo,
            "title": task.title,
            "done": sum(step.status == "done" for step in task.code()),
            "steps": len(task.code()),
            "waiting": len(task.waiting()),
            "updated": updated,
        }
        for task, updated in found
        if folder is None or _within(folder, task.repo)
    ]


# In words, for a person


def _name(step: dict[str, Any]) -> str:
    number = step["number"]
    label = f"Step {number}" if number else step["kind"].capitalize()
    return f'{label} "{step["title"]}"'


def words(shown: dict[str, Any]) -> str:
    out = [shown["title"], f"Task {shown['id']} in {shown['repo']}"]
    mode = "Automatic" if shown["mode"] == "automatic" else "Approve each step"
    state = "not started" if not shown["started"] else "finished" if shown["finished"] else "going"
    out.append(f"Mode: {mode}. Planning: {state}.")
    if shown["paused"]:
        out.append(f"Paused: {shown['paused']}")
    if shown["baseline_failed"]:
        out.append("The check fails before any change.")
    if shown["needs_you"]:
        out.append("Needs you now:")
        for need in shown["needs_you"]:
            out.append(f"  {_name(need)} {_WORDS[need['why']]}")
            if need["question"]:
                out.append(f"    {need['question']}")
            out.extend(f"    | {line}" for line in need["output"])
    else:
        out.append("Nothing needs you now.")
    counts = shown["counts"]
    out.append(
        f"Code steps: {counts['passed']} passed, {counts['kept']} kept, "
        f"{counts['waiting']} waiting, {counts['planned']} planned, {counts['failed']} failed"
        + (f", {counts['out']} taken out" if counts["out"] else "")
    )
    numbers = {step["id"]: step["number"] for step in shown["steps"]}
    for step in shown["steps"]:
        after = [f"step {numbers[need]}" for need in step["needs"] if numbers.get(need)]
        needs = f" (needs {', '.join(after)})" if after else ""
        label = f"{step['number']}." if step["number"] else f"[{step['kind']}]"
        result = f", check {step['result']}" if step["result"] else ""
        out.append(f"  {label} {step['title']}: {step['status']}{result}{needs}")
    if shown["decisions"]:
        out.append("Decisions:")
        for decision in shown["decisions"]:
            answer = decision["answer"] or "(not answered)"
            out.append(f"  {decision['question'] or decision['title']}: {answer}")
    applied = (
        "yes, the latest"
        if shown["applied_latest"]
        else "yes, an earlier version"
        if shown["applied"]
        else "no"
    )
    branch = shown["branch"]
    made = f"{branch}, {'pushed' if shown['pushed'] else 'not pushed'}" if branch else "not made"
    out.append(f"Applied to your folder: {applied}. Branch: {made}.")
    return "\n".join(out)


def list_words(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "No tasks."
    return "\n".join(
        f"{row['id']}  {time.strftime('%Y-%m-%d %H:%M', time.localtime(row['updated']))}  "
        f"{row['done']}/{row['steps']} done"
        + (f", {row['waiting']} waiting" if row["waiting"] else "")
        + f"  {Path(row['repo']).name}  {row['title']}"
        for row in rows
    )
