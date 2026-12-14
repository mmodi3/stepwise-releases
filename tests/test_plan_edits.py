"""What the person can do to the plan, and to the safe copy, themselves."""

import asyncio
from pathlib import Path

import pytest

from conftest import begin, quiet, serving, until
from stepwise_app import plan_edits
from stepwise_app.engine import Refused, Work
from stepwise_app.models import Step, Task
from stepwise_app.plan_edits import PlanRefused


def step(work: Work, id: str) -> Step:
    found = work.task.step(id)
    assert found is not None, f"no {id}"
    return found


@pytest.fixture
def task() -> Task:
    """a <- b <- c, and d on its own."""
    needs = {"a": [], "b": ["a"], "c": ["b"], "d": list[str]()}
    steps = [Step(id=id, type="code", title=id, needs=needs[id]) for id in needs]
    return Task(
        id="t",
        repo="",
        title="",
        created=0,
        base="x",
        commits=["x"],
        branch="",
        copy_path="",
        steps=steps,
    )


def shape(task: Task) -> dict[str, tuple[str, list[str]]]:
    return {step.id: (step.status, step.needs) for step in task.steps}


def test_take_out_with_what_needs_it(task: Task) -> None:
    before = shape(task)
    plan_edits.remove(task, "b", "with")
    assert list(shape(task)) == ["a", "d"]
    assert task.dropped == ["b", "c"]
    plan_edits.undo(task)
    assert shape(task) == before
    assert task.dropped == []
    with pytest.raises(PlanRefused):
        plan_edits.undo(task)


def test_take_out_and_keep_the_rest(task: Task) -> None:
    plan_edits.remove(task, "b", "unlink")
    assert shape(task)["c"] == ("planned", ["a"])


def test_later_and_back(task: Task) -> None:
    plan_edits.put_off(task, "b", "with")
    assert shape(task)["c"] == ("later", ["b"])
    plan_edits.bring_back(task, "c")  # with what it needs
    assert shape(task)["b"] == ("planned", ["a"])
    plan_edits.put_off(task, "b", "unlink")
    assert shape(task)["c"] == ("planned", ["a"])


def test_only_steps_without_code(task: Task) -> None:
    task.steps[0].status = "waiting"
    with pytest.raises(PlanRefused):
        plan_edits.remove(task, "a", "with")
    with pytest.raises(PlanRefused):
        plan_edits.add(task, "x", "", "", ["nothing"])


def test_undo_keeps_what_has_moved_on(task: Task) -> None:
    added = plan_edits.add(task, "New one!", "why", "n.py", ["a"])
    task.steps[0].status = "waiting"
    plan_edits.undo(task)
    assert task.step(added.id) is None
    assert task.steps[0].status == "waiting"


def test_a_step_of_the_persons_own(tmp_path: Path, repo: Path) -> None:
    async def play() -> None:
        async with serving(tmp_path / "home") as service:
            work = begin(service, repo, "ask me")
            await until(lambda: work.task.ready and work.task.step("tone") and quiet(work))
            old = "def greet():\n    return 'hi'\n"
            id = await work.propose_own("Mine", "", {"app.py": (old, old + "# mine\n")})
            await until(lambda: step(work, id).status == "done" and quiet(work))
            assert work.task.good == work.task.head != work.task.base
            id = await work.propose_own("New file", "", {"sub/new.py": (None, "x = 1\n")})
            await until(lambda: step(work, id).status == "done" and quiet(work))
            assert (work.copy.folder / "sub" / "new.py").read_text() == "x = 1\n"
            with pytest.raises(Refused, match="same place"):
                await work.propose_own("Old text", "", {"app.py": (old, old + "# other\n")})
            with pytest.raises(Refused, match="ignored"):
                await work.propose_own("Ignored", "", {"__pycache__/x.py": (None, "x")})
            # Later, it is edited and carried through like any other step.
            await work.edit(id, {"sub/new.py": ("x = 1\n", "x = 2\n")})
            await until(lambda: not work.task.redoing and quiet(work))
            assert work.task.good == work.task.head

    asyncio.run(play())


def test_files_changed_outside_are_never_dropped_unasked(tmp_path: Path, repo: Path) -> None:
    async def play() -> None:
        async with serving(tmp_path / "home") as service:
            work = begin(service, repo, "Change the greeting")
            await until(lambda: work.task.step("shout") and work.task.ready and quiet(work))
            work.start()
            await until(lambda: step(work, "greet").status == "waiting" and quiet(work))
            (work.copy.folder / "extra.py").write_text("y = 1\n")
            work.accept("greet", 1, {})
            await until(lambda: work.task.outside and quiet(work))
            assert work.task.outside == ["extra.py"]
            assert (work.copy.folder / "extra.py").exists()
            work.resume()  # is not an answer to what happens with the file
            assert work.task.paused
            await work.keep_outside()
            await until(lambda: step(work, "greet").status == "done" and quiet(work))
            assert step(work, "own-1").status == "done"
            assert (work.copy.folder / "extra.py").read_text() == "y = 1\n"
            (work.copy.folder / "app.py").write_text("oops")
            with pytest.raises(Refused, match="outside"):
                await work.edit("greet", {"app.py": ("", "x")})
            await work.drop_outside()
            assert "hello" in (work.copy.folder / "app.py").read_text()

    asyncio.run(play())


def test_accept_the_rest_until_a_reject(tmp_path: Path, repo: Path) -> None:
    async def play() -> None:
        async with serving(tmp_path / "home") as service:
            work = begin(service, repo, "Change the greeting")
            await until(lambda: work.task.step("shout") and work.task.ready and quiet(work))
            work.start()
            await until(lambda: step(work, "greet").status == "waiting" and quiet(work))
            work.accept_rest()
            await until(lambda: step(work, "shout").status == "done" and quiet(work))
            assert any("Accepted together" in line.text for line in work.task.lines)
            files = {file.path: file for file in work.whole()}
            assert set(files) == {"app.py", "test_app.py", "shout.py"}
            assert files["shout.py"].old is None
            work.task.auto = True
            step(work, "shout").status = "waiting"
            work.reject("shout", "no")
            assert not work.task.auto

    asyncio.run(play())


def test_a_question_about_a_step_decides_nothing(tmp_path: Path, repo: Path) -> None:
    async def play() -> None:
        async with serving(tmp_path / "home") as service:
            work = begin(service, repo, "Change the greeting")
            await until(lambda: work.task.step("shout") and work.task.ready and quiet(work))
            work.start()
            await until(lambda: step(work, "greet").status == "waiting" and quiet(work))
            work.message("Why?", "greet")
            await until(lambda: quiet(work))
            assert step(work, "greet").status == "waiting"
            assert any(line.step == "greet" and line.text == "Why?" for line in work.task.lines)

    asyncio.run(play())
