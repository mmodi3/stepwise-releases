"""What the agent may send, and what it is told when it may not."""

import asyncio
from collections.abc import Awaitable
from pathlib import Path
from typing import Any

import pytest

from conftest import run_git
from stepwise_app import redo
from stepwise_app.agent_tools import AgentTools, Reply
from stepwise_app.mcp import ToolError
from stepwise_app.models import FileChange, Found, Step, Task
from stepwise_app.safe_copy import SafeCopy


async def run(call: Awaitable[str]) -> str:
    return await call


class Desk:
    """The tools of one task, without an engine."""

    def __init__(self, repo: Path, folder: Path) -> None:
        copy = SafeCopy(repo, folder, "stepwise/one")
        copy.create("HEAD")
        base = copy.head()
        self.task = Task(
            id="one",
            repo=str(repo),
            title="x",
            created=0,
            base=base,
            commits=[base],
            branch="stepwise/one",
            copy_path=str(folder),
        )
        self.said: list[Reply] = []
        self.found: list[Found] = []
        self.tools = AgentTools(
            self.task, copy, lambda kind, body: None, self.said.append, self._draft, self._reach
        )

    async def _draft(self, step: Step, files: list[FileChange]) -> None:
        redo.drafted(step, files)

    async def _reach(self, step: Step, files: list[FileChange]) -> list[Found]:
        step.found = self.found
        return self.found

    def use(self, name: str, **arguments: Any) -> str:
        tool = next(tool for tool in self.tools.all() if tool.name == name)
        return asyncio.run(run(tool.call(arguments)))

    def refused(self, name: str, **arguments: Any) -> str:
        before = self.task.model_dump_json()
        with pytest.raises(ToolError) as error:
            self.use(name, **arguments)
        assert self.task.model_dump_json() == before  # a refusal changes nothing
        return str(error.value)


@pytest.fixture
def desk(tmp_path: Path, repo: Path) -> Desk:
    return Desk(repo, tmp_path / "copies" / "one")


def plan(id: str, *needs: str) -> dict[str, Any]:
    return {"id": id, "title": id, "sketch": "...", "needs": list(needs)}


def edit(path: str, old: str, new: str) -> dict[str, Any]:
    return {"path": path, "edits": [{"old": old, "new": new}]}


def test_a_plan(desk: Desk) -> None:
    assert "presses Start" in desk.use("plan", steps=[plan("b", "a"), plan("a")])
    assert desk.said[-1].over
    desk.use("plan", steps=[plan("b")], remove=["a"])
    assert [step.id for step in desk.task.steps] == ["b"]


def test_plans_that_are_refused(desk: Desk) -> None:
    desk.use("plan", steps=[plan("a"), plan("b", "a")])
    assert "need each other" in desk.refused("plan", steps=[plan("a", "b")])
    assert "not another box" in desk.refused("plan", steps=[plan("c", "nothing")])
    assert "not another box" in desk.refused("plan", steps=[plan("c", "check")])
    assert "not another box" in desk.refused("plan", remove=["a"])
    assert "no step" in desk.refused("plan", remove=["zzz"])
    assert "Use another id" in desk.refused("plan", steps=[plan("goal")])
    assert "pattern" in desk.refused("plan", steps=[plan("Bad Id")])
    assert "Extra" in desk.refused("plan", steps=[], other=1)


def test_nothing_before_start(desk: Desk) -> None:
    desk.use("plan", steps=[plan("a")])
    files = [edit("app.py", "'hi'", "'x'")]
    assert "not pressed Start" in desk.use("propose_code", step="a", note="", files=files)
    assert desk.task.steps[0].files == []
    assert "not pressed Start" in desk.use(
        "propose_command", id="c", title="c", command="echo", why=""
    )
    assert len(desk.task.steps) == 1


def _case_insensitive(folder: Path) -> bool:
    """Whether this file system treats app.py and APP.PY as one file."""
    return (folder / "app.py").exists() and (folder / "APP.PY").exists()


def test_code(desk: Desk) -> None:
    desk.use("plan", steps=[plan("a"), plan("b"), plan("c", "a")])
    desk.task.started = True
    said = desk.use("propose_code", step="a", note="n", files=[edit("app.py", "'hi'", "'x'")])
    assert "now for: b" in said
    assert desk.task.steps[0].status == "waiting"
    # The same file under another case: one file on Windows and a Mac, two on Linux.
    other_case = desk.refused(
        "propose_code", step="b", note="n", files=[edit("APP.py", "'hi'", "'y'")]
    )
    if _case_insensitive(Path(desk.task.copy_path)):
        assert "a also changes app.py" in other_case
    else:
        assert "APP.py does not exist" in other_case
    assert "needs a step" in desk.refused(
        "propose_code", step="c", note="n", files=[edit("app.py", "'hi'", "'y'")]
    )
    desk.use("propose_code", step="b", note="n", files=[{"path": "b.py", "content": "b = 1\n"}])
    assert desk.said[-1].over
    assert "Replaced" not in desk.use(
        "propose_code", step="a", note="n", files=[edit("app.py", "'hi'", "'z'")]
    )
    assert desk.task.steps[0].revision == 2


def test_automatic_accepts_code_but_not_commands(desk: Desk) -> None:
    desk.use("plan", steps=[plan("a")])
    desk.task.started = desk.task.auto = True
    desk.use("propose_code", step="a", note="n", files=[edit("app.py", "'hi'", "'x'")])
    desk.use("propose_command", id="c", title="c", command="del *", why="")
    assert [step.status for step in desk.task.steps] == ["accepted", "waiting"]
    assert "one plain line" in desk.refused(
        "propose_command", id="d", title="d", command="a\nb", why=""
    )


def test_commands_cannot_hide_what_they_do(desk: Desk) -> None:
    desk.task.started = True
    for command in ("echo \u202e hi", "echo\u200b hi", "echo\rdel", "a\u2028b"):
        assert "plain line" in desk.refused(
            "propose_command", id="d", title="d", command=command, why=""
        )


@pytest.mark.parametrize(
    ("file", "why"),
    [
        (edit("app.py", "nowhere", "x"), "found 0 times"),
        (edit("test_app.py", "greet", "x"), "found 3 times"),
        (edit("none.py", "a", "b"), "does not exist"),
        (edit("app.py", "'hi'", "'hi'"), "would not change"),
        ({"path": "app.py"}, "give one of"),
        ({"path": "app.py", "content": "x", "delete": True}, "give one of"),
        ({"path": "../x", "content": "x"}, "plain path"),
        ({"path": ".git/hooks/pre-commit", "content": "x"}, "git's own"),
        ({"path": "__pycache__/x.py", "content": "x"}, "ignored by git"),
        ({"path": "x.py", "content": "a\0b"}, "not text"),
    ],
)
def test_code_that_is_refused(desk: Desk, file: dict[str, Any], why: str) -> None:
    desk.use("plan", steps=[plan("a")])
    desk.task.started = True
    assert why in desk.refused("propose_code", step="a", note="n", files=[file])


def test_binary_files_are_refused(desk: Desk, repo: Path) -> None:
    (repo / "pic.png").write_bytes(b"\x89PNG\xff\0")
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-q", "-m", "pic")
    run_git(Path(desk.task.copy_path), "merge", "-q", "main")
    desk.use("plan", steps=[plan("a")])
    desk.task.started = True
    files = [{"path": "pic.png", "content": "x"}]
    assert "not a text file" in desk.refused("propose_code", step="a", note="n", files=files)


def test_decisions(desk: Desk) -> None:
    assert "either" in desk.refused("decision", id="d", title="d")
    desk.use("decision", id="d", title="d", ask="Which?", options=["a", "b"])
    assert desk.said[-1].over
    assert desk.task.steps[0].status == "waiting"
    desk.use("decision", id="e", title="e", choice="a")
    assert desk.task.steps[1].status == "done"
    assert "Use another id" in desk.refused("decision", id="check", title="d", choice="a")
    assert "already decided" in desk.refused("decision", id="e", title="e", ask="Again?")


def test_a_fix_does_not_forget_the_other_files(desk: Desk) -> None:
    desk.use("plan", steps=[plan("a")])
    desk.task.started = True
    desk.use("propose_code", step="a", note="n", files=[edit("app.py", "'hi'", "'x'")])
    step = desk.task.steps[0]
    step.written, step.status = True, "failed"
    desk.use("propose_code", step="a", note="n", files=[edit("test_app.py", "'hi'", "'x'")])
    assert step.paths == ["app.py", "test_app.py"]
    assert [file.path for file in step.files] == ["test_app.py"]
