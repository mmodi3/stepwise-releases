"""Editing something earlier, and code the plan missed, against the pretend agent."""

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest

from conftest import begin, quiet, run_git, serving, until
from stepwise_app.engine import Refused, Work
from stepwise_app.models import Step, Task
from stepwise_app.redo import later
from stepwise_app.work import limits

CHECK_NOW = "from limit import LIMIT\n\n\ndef can(amount):\n    return amount <= LIMIT\n"
CHECK_NEW = CHECK_NOW.replace("<= LIMIT", "<= LIMIT, 'Too big'")


def step(work: Work, id: str) -> Step:
    found = work.task.step(id)
    assert found is not None, f"no {id}"
    return found


def play(tmp_path: Path, shop: Path, scene: Callable[[Work], Awaitable[None]]) -> None:
    """Brings a task to where four steps are written and checked, then plays the scene."""

    async def go() -> None:
        async with serving(tmp_path / "home") as service:
            work = begin(service, shop, "Add a refund limit")
            work.set_auto(True)
            await until(lambda: work.task.step("note") and work.task.ready and quiet(work))
            work.start()
            # payout.py already uses what `check` makes, but the plan came first.
            await until(lambda: step(work, "note").status == "done" and quiet(work), 90)
            assert work.task.good == work.task.head
            work.set_auto(False)
            await scene(work)

    asyncio.run(go())


def test_an_edit_is_carried_through(tmp_path: Path, shop: Path) -> None:
    async def scene(work: Work) -> None:
        good = work.task.good
        await work.edit("rule", {"check.py": (CHECK_NOW, CHECK_NEW)})
        assert step(work, "rule").status == "drafted"
        assert step(work, "limit").status == "done"  # what is earlier is left alone
        await until(lambda: work.view()["redo"]["complete"] and quiet(work))

        causes = {s.id: (s.cause, s.status) for s in work.task.code()}
        assert causes["rule"] == ("edited", "drafted")
        assert causes["api"] == ("changed", "drafted")
        assert causes["note"] == ("same", "done")
        assert causes["payout"] == ("added", "drafted")
        assert step(work, "payout").label in ("Found in code", "Maybe")
        assert work.saved_state() == "updating"
        assert work.task.good == good  # nothing unapproved has run
        shown = work.details("rule")
        assert {c["id"]: c["was_accepted"] for c in shown["caused"]} == {
            "api": True,
            "payout": False,
        }
        assert [f["path"] for f in shown["caused"][0]["files"]] == ["api.py", "test_api.py"]
        with pytest.raises(Refused):
            await work.apply(anyway=True)

        work.accept_redo()
        await until(lambda: work.task.good == work.task.head and quiet(work))
        assert work.task.good != good
        assert all(s.status == "done" for s in work.task.code())
        assert "why" in (work.copy.folder / "api.py").read_text()

    play(tmp_path, shop, scene)


def test_undo_all(tmp_path: Path, shop: Path) -> None:
    async def scene(work: Work) -> None:
        before = {s.id: s.model_dump(exclude={"found"}) for s in work.task.steps}
        head = work.task.head
        await work.edit("rule", {"check.py": (CHECK_NOW, CHECK_NEW)})
        await until(lambda: work.view()["redo"]["complete"] and quiet(work))
        await work.undo_redo()
        await until(lambda: quiet(work))
        assert {s.id: s.model_dump(exclude={"found"}) for s in work.task.steps} == before
        assert work.task.head == work.copy.head() == head == work.task.good
        assert (work.copy.folder / "check.py").read_text() == CHECK_NOW
        with pytest.raises(Refused):
            await work.undo_redo()

    play(tmp_path, shop, scene)


def test_undo_while_the_agent_works(tmp_path: Path, shop: Path) -> None:
    async def scene(work: Work) -> None:
        await work.edit("rule", {"check.py": (CHECK_NOW, CHECK_NEW)})
        await work.undo_redo()
        await until(lambda: quiet(work))
        assert all(s.status == "done" for s in work.task.code())
        assert work.copy.head() == work.task.head == work.task.good

    play(tmp_path, shop, scene)


def test_a_second_edit_joins_the_first(tmp_path: Path, shop: Path) -> None:
    async def scene(work: Work) -> None:
        since = work.task.head
        await work.edit("rule", {"check.py": (CHECK_NOW, CHECK_NEW)})
        await until(lambda: work.agent_alive)
        # While the agent works on the first: another step, then the same step again.
        await work.edit("limit", {"limit.py": ("LIMIT = 500\n", "LIMIT = 400\n")})
        await work.edit("rule", {"check.py": (CHECK_NEW, CHECK_NEW + "# mine\n")})
        await until(lambda: work.view()["redo"]["complete"] and quiet(work), 60)
        assert work.task.redo is not None
        assert work.task.redo.since == since
        assert sorted(work.task.redo.roots) == ["limit", "rule"]
        assert (work.copy.folder / "check.py").read_text() == CHECK_NEW + "# mine\n"
        assert (work.copy.folder / "limit.py").read_text() == "LIMIT = 400\n"
        assert work.copy.head() == work.task.head
        work.accept_redo()
        await until(lambda: work.task.good == work.task.head and quiet(work))
        assert not work.task.redoing

    play(tmp_path, shop, scene)


def test_an_edit_made_on_older_text_is_merged_or_refused(tmp_path: Path, shop: Path) -> None:
    async def scene(work: Work) -> None:
        await work.edit("rule", {"check.py": (CHECK_NOW, CHECK_NOW + "# one\n")})
        await work.edit("rule", {"check.py": (CHECK_NOW, "# top\n" + CHECK_NOW)})
        assert (work.copy.folder / "check.py").read_text() == "# top\n" + CHECK_NOW + "# one\n"
        with pytest.raises(Refused, match="Your text is still here"):
            await work.edit("rule", {"check.py": (CHECK_NOW, "# other\n" + CHECK_NOW)})

    play(tmp_path, shop, scene)


def test_an_edit_that_changes_nothing_else_needs_no_second_click(
    tmp_path: Path, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scene(work: Work) -> None:
        good = work.task.good
        now = (work.copy.folder / "note.py").read_text()
        await work.edit("note", {"note.py": (now, now + "# mine\n")})
        await until(lambda: work.task.good != good and quiet(work))
        assert not work.task.redoing
        assert step(work, "note").cause == "edited"

    play(tmp_path, shop, scene)


def test_later_steps_that_fit_stay_accepted(
    tmp_path: Path, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scene(work: Work) -> None:
        monkeypatch.setenv("FAKE_SCENE", "same")
        await work.edit("limit", {"limit.py": ("LIMIT = 500\n", "LIMIT = 450\n")})
        # The agent had nothing to change, so the person has nothing more to accept.
        await until(lambda: work.task.good == work.task.head and not work.task.redoing, 60)
        for id in ("rule", "api", "note"):
            assert step(work, id).cause == "same"
            assert step(work, id).why

    play(tmp_path, shop, scene)


def test_reopen_with_a_note(tmp_path: Path, shop: Path) -> None:
    async def scene(work: Work) -> None:
        await work.reopen("rule", "Say why it is refused")
        assert step(work, "rule").status == "redo"
        await until(lambda: work.view()["redo"]["complete"] and quiet(work))
        assert (work.copy.folder / "check.py").read_text() == CHECK_NEW
        assert step(work, "rule").cause == "edited"
        assert step(work, "api").cause == "changed"
        work.accept_redo()
        await until(lambda: work.task.good == work.task.head and quiet(work))

    play(tmp_path, shop, scene)


def test_a_failed_check_after_an_edit(
    tmp_path: Path, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(limits, "TRIES", 0)

    async def scene(work: Work) -> None:
        good = work.task.good
        monkeypatch.setenv("FAKE_SCENE", "same")  # the agent does not fix api.py
        await work.edit("rule", {"check.py": (CHECK_NOW, CHECK_NEW)})
        await until(lambda: work.task.redo and work.task.redo.state == "failed" and quiet(work), 60)
        assert work.task.good == good
        assert work.saved_state() == "failing"
        # A new edit of the person's is one way out of it.
        await work.edit("rule", {"check.py": (CHECK_NEW, CHECK_NOW + "# fine\n")})
        await until(lambda: work.task.good == work.task.head != good and quiet(work), 60)

    play(tmp_path, shop, scene)


def test_keep_a_failing_edit(tmp_path: Path, shop: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(limits, "TRIES", 0)

    async def scene(work: Work) -> None:
        good = work.task.good
        monkeypatch.setenv("FAKE_SCENE", "same")
        await work.edit("rule", {"check.py": (CHECK_NOW, CHECK_NEW)})
        await until(lambda: work.task.redo and work.task.redo.state == "failed" and quiet(work), 60)
        work.keep_redo()
        assert work.task.good == good
        assert not work.task.redoing
        assert work.task.head != good

    play(tmp_path, shop, scene)


def test_a_changed_answer(tmp_path: Path, repo: Path) -> None:
    async def go() -> None:
        async with serving(tmp_path / "home") as service:
            work = begin(service, repo, "Change the greeting")
            await until(lambda: work.task.step("shout") and work.task.ready and quiet(work))
            work.start()
            await until(lambda: step(work, "greet").status == "waiting" and quiet(work))
            work.accept("greet", 1, {})
            await until(lambda: step(work, "shout").status == "waiting" and quiet(work))
            await work.change_answer("word", "howdy")
            assert step(work, "greet").status == "redo"
            assert step(work, "shout").status == "planned"  # not written, so simply drafted again
            await until(lambda: not work.task.redoing and quiet(work), 60)
            await until(lambda: step(work, "shout").status == "waiting", 60)
            assert step(work, "word").answer == "howdy"
            with pytest.raises(Refused):
                await work.change_answer("word", "howdy")

    asyncio.run(go())


def test_automatic_accepts_the_edit(tmp_path: Path, shop: Path) -> None:
    async def scene(work: Work) -> None:
        good = work.task.good
        work.set_auto(True)
        await work.edit("rule", {"check.py": (CHECK_NOW, CHECK_NEW)})
        await until(lambda: work.task.good == work.task.head != good and not work.task.redoing, 60)

    play(tmp_path, shop, scene)


def test_an_edit_stops_a_running_check(tmp_path: Path, shop: Path) -> None:
    async def scene(work: Work) -> None:
        good = work.task.good
        now = (work.copy.folder / "note.py").read_text()
        await work.edit("note", {"note.py": (now, now + "# one\n")})
        await until(lambda: work.building == "Running the check")
        await work.edit("note", {"note.py": (now + "# one\n", now + "# two\n")})
        assert work.task.good == good
        await until(lambda: work.task.good == work.task.head and quiet(work))
        assert (work.copy.folder / "note.py").read_text().endswith("# two\n")

    play(tmp_path, shop, scene)


def test_a_restart_in_the_middle_of_an_edit(tmp_path: Path, shop: Path) -> None:
    ids: list[str] = []

    async def scene(work: Work) -> None:
        ids.append(work.task.id)
        await work.edit("rule", {"check.py": (CHECK_NOW, CHECK_NEW)})
        await until(lambda: work.agent_alive)

    async def again() -> None:
        async with serving(tmp_path / "home") as service:
            work = service.work(ids[0])
            assert work.task.paused
            assert work.copy.head() == work.task.head
            work.resume()
            await until(lambda: work.view()["redo"]["complete"] and quiet(work), 60)
            work.accept_redo()
            await until(lambda: work.task.good == work.task.head and quiet(work))

    play(tmp_path, shop, scene)
    asyncio.run(again())


def test_a_late_call_of_an_interrupted_agent_is_refused(tmp_path: Path, shop: Path) -> None:
    async def scene(work: Work) -> None:
        await work.edit("rule", {"check.py": (CHECK_NOW, CHECK_NEW)})
        await until(lambda: work.view()["redo"]["complete"] and quiet(work))
        head = work.task.head
        files = [f.model_copy() for f in step(work, "api").redo_files]
        for file in files:
            file.old, file.new = file.new, "late"
        async with work._lock:  # pyright: ignore[reportPrivateUsage]
            call = asyncio.create_task(work._draft(step(work, "api"), files))  # pyright: ignore
            await asyncio.sleep(0.05)
            work._interrupt()  # pyright: ignore[reportPrivateUsage]
        with pytest.raises(Exception, match="edited again"):
            await call
        assert work.task.head == head == work.copy.head()

    play(tmp_path, shop, scene)


def test_found_code_gets_a_step_by_itself(tmp_path: Path, shop: Path) -> None:
    """Without an edit: the proposal itself reaches code the plan does not cover."""
    (shop / "check.py").write_text("def can(amount):\n    return True\n", newline="\n")
    run_git(shop, "add", "-A")
    run_git(shop, "commit", "-q", "-m", "check")

    async def go() -> None:
        async with serving(tmp_path / "home") as service:
            work = begin(service, shop, "Add a refund limit", "")
            work.set_auto(True)
            await until(lambda: work.task.step("note") and work.task.ready and quiet(work))
            work.start()
            await until(lambda: work.task.step("payout") is not None, 60)
            found = {f.path: f for f in step(work, "rule").found}
            await until(lambda: found["payout.py"].fix is not None)
            assert found["payout.py"].fix
            assert "mail.py" not in found
            assert step(work, "payout").label in ("Found in code", "Maybe")

    asyncio.run(go())


def test_chat_answers_a_question(tmp_path: Path, repo: Path) -> None:
    async def go() -> None:
        async with serving(tmp_path / "home") as service:
            for said, expected in (("hey!", "Hey"), ("answer by chat: howdy please", "Howdy")):
                work = begin(service, repo, "ask me", "")
                await until(lambda w=work: w.task.waiting() and quiet(w))
                work.message(said)
                await until(lambda w=work: step(w, "tone").status == "done" and quiet(w))
                assert step(work, "tone").answer == expected

    asyncio.run(go())


def test_delete_a_task(tmp_path: Path, repo: Path) -> None:
    async def go() -> None:
        async with serving(tmp_path / "home") as service:
            work = begin(service, repo, "ask me and linger")
            await until(lambda: work.agent_alive and work.copy.exists())
            folder = work.copy.folder
            await service.delete(work.task.id)
            assert not folder.exists()
            assert service.store.tasks() == []
            assert (repo / "app.py").exists()
            with pytest.raises(Refused):
                service.work(work.task.id)

    asyncio.run(go())


def test_later_follows_the_plan_and_shared_files() -> None:
    def code(id: str, *needs: str, path: str = "") -> Step:
        return Step(id=id, type="code", title=id, needs=list(needs), paths=[path or f"{id}.py"])

    steps = [code("z", "b"), code("a"), code("b", "a"), code("c", path="a.py"), code("d")]
    task = Task(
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
    assert [s.id for s in later(task, steps[1])] == ["z", "b", "c"]
