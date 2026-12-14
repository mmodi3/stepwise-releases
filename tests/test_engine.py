"""Whole tasks against the pretend agent, which uses the real tools over real HTTP."""

import asyncio
import json
import sys
from pathlib import Path

import pytest

from conftest import begin, is_alive, quiet, run_git, serving, until
from stepwise_app.engine import Refused, Work
from stepwise_app.models import Step
from stepwise_app.work import limits


def step(work: Work, id: str) -> Step:
    found = work.task.step(id)
    assert found is not None, f"no {id}"
    return found


def is_at(work: Work, id: str, status: str) -> bool:
    found = work.task.step(id)
    return found is not None and found.status == status


def test_chat_to_applied(tmp_path: Path, repo: Path) -> None:
    async def play() -> None:
        async with serving(tmp_path / "home") as service:
            work = begin(service, repo, "Change the greeting")
            await until(lambda: work.task.step("shout") and work.task.ready and quiet(work))
            assert [s.type for s in work.task.steps] == [
                "goal",
                "decision",
                "code",
                "code",
                "check",
                "pr",
            ]
            assert step(work, "word").line == 2  # pinned to what the agent had just said
            assert work.task.good == work.task.base
            with pytest.raises(Refused):
                await work.apply(anyway=False)

            work.start()
            await until(lambda: is_at(work, "greet", "waiting"))
            await until(lambda: quiet(work))
            assert (work.copy.folder / "app.py").read_text() == "def greet():\n    return 'hi'\n"
            work.accept("greet", 1, {})
            await until(lambda: is_at(work, "shout", "waiting"))
            assert step(work, "greet").status == "done"
            assert work.task.good == work.task.head != work.task.base
            assert work.saved_state() == "ready"

            work.accept("shout", 1, {"shout.py": (None, "def shout(text):\r\n    return text\r\n")})
            await until(lambda: is_at(work, "check", "done"))
            assert step(work, "shout").edited
            assert (work.copy.folder / "shout.py").read_bytes().replace(b"\r", b"") == (
                b"def shout(text):\n    return text\n"
            )
            # Nothing has touched the person's own folder so far.
            assert run_git(repo, "status", "--porcelain") == ""
            assert run_git(repo, "branch", "--show-current") == "main"
            assert not (repo / "shout.py").exists()

            assert sorted(await work.apply(anyway=False)) == ["app.py", "shout.py", "test_app.py"]
            assert "hello" in (repo / "app.py").read_text()
            with pytest.raises(Refused, match="nothing new"):
                await work.apply(anyway=False)

    asyncio.run(play())


def test_waiting_costs_nothing(tmp_path: Path, repo: Path) -> None:
    async def play() -> None:
        async with serving(tmp_path / "home") as service:
            work = begin(service, repo, "ask me")
            pids: list[int] = []
            await until(lambda: work.agent_alive)
            pids.append(work._run._transport.get_pid())  # pyright: ignore
            await until(lambda: is_at(work, "tone", "waiting") and quiet(work))
            assert not work.agent_alive
            assert not is_alive(pids[0])
            assert work.token == ""  # and nothing can use the tools
            starts = [kind for kind, _ in service.store.events(work.task.id)].count("agent_start")
            chat = work.task.chat
            await asyncio.sleep(1)
            events = service.store.events(work.task.id)
            assert [kind for kind, _ in events].count("agent_start") == starts == 1
            work.answer("tone", "Hey")
            await until(lambda: work.agent_alive)
            await until(lambda: quiet(work))
            assert work.task.chat == chat
            begun = [
                body for kind, body in service.store.events(work.task.id) if kind == "agent_start"
            ]
            assert begun[-1]["resumed"]

    asyncio.run(play())


def test_an_agent_that_will_not_leave_is_ended(
    tmp_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(limits, "GRACE", 0.5)

    async def play() -> None:
        async with serving(tmp_path / "home") as service:
            work = begin(service, repo, "ask me and linger")
            await until(lambda: is_at(work, "tone", "waiting"))
            await until(lambda: quiet(work), 15)
            assert work.task.paused == ""

    asyncio.run(play())


def test_failed_checks_go_back_twice(tmp_path: Path, repo: Path) -> None:
    async def play() -> None:
        async with serving(tmp_path / "home") as service:
            work = begin(service, repo, "break it")
            work.set_auto(True)
            await until(lambda: work.task.step("bad") and work.task.ready and quiet(work))
            work.start()
            await until(lambda: work.task.good != work.task.base, 60)
            assert step(work, "bad").revision == 3
            assert step(work, "bad").status == "done"
            assert "return 'hi'" in (work.copy.folder / "app.py").read_text()
            checks = [b["result"] for k, b in service.store.events(work.task.id) if k == "checked"]
            assert checks == ["failed", "failed", "passed"]

    asyncio.run(play())


def test_after_two_tries_the_person_decides(
    tmp_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(limits, "TRIES", 1)

    async def play() -> None:
        async with serving(tmp_path / "home") as service:
            work = begin(service, repo, "break it")
            work.set_auto(True)
            await until(lambda: work.task.step("bad") and work.task.ready and quiet(work))
            work.start()
            await until(lambda: step(work, "bad").status == "failed" and quiet(work), 60)
            assert work.task.good == work.task.base
            assert work.saved_state() == "failing"
            with pytest.raises(Refused):
                await work.apply(anyway=False)
            shown = work.details("bad")
            assert "worse 1" in shown["files"][0]["old"]
            fixed = "def greet():\n    return 'hi'  # mine\n"
            work.accept("bad", shown["revision"], {"app.py": ("", fixed)})
            await until(lambda: is_at(work, "bad", "done") and quiet(work))
            assert work.task.good == work.task.head

    asyncio.run(play())


def test_keep_a_failing_step(tmp_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(limits, "TRIES", 0)

    async def play() -> None:
        async with serving(tmp_path / "home") as service:
            work = begin(service, repo, "break it")
            work.set_auto(True)
            await until(lambda: work.task.step("bad") and work.task.ready and quiet(work))
            work.start()
            await until(lambda: step(work, "bad").status == "failed" and quiet(work), 60)
            work.keep("bad")
            assert step(work, "check").status == "failed"
            assert await work.apply(anyway=True) == ["app.py"]

    asyncio.run(play())


def test_reject_goes_back_with_the_note(tmp_path: Path, repo: Path) -> None:
    async def play() -> None:
        async with serving(tmp_path / "home") as service:
            work = begin(service, repo, "Change the greeting")
            await until(lambda: work.task.step("shout") and work.task.ready and quiet(work))
            work.start()
            await until(lambda: is_at(work, "greet", "waiting") and quiet(work))
            work.reject("greet", "Too short")
            assert step(work, "greet").status == "planned"
            await until(lambda: is_at(work, "greet", "waiting"))
            assert step(work, "greet").revision == 2
            with pytest.raises(Refused, match="Read it again"):
                work.accept("greet", 1, {})

    asyncio.run(play())


def test_a_restart_goes_on_where_it_was(tmp_path: Path, repo: Path) -> None:
    async def first() -> str:
        async with serving(tmp_path / "home") as service:
            work = begin(service, repo, "Change the greeting")
            await until(lambda: work.task.step("shout") and work.task.ready and quiet(work))
            work.start()
            await until(lambda: is_at(work, "greet", "waiting") and quiet(work))
            return work.task.id

    async def second(id: str) -> None:
        async with serving(tmp_path / "home") as service:
            work = service.work(id)
            assert work.task.paused == ""  # it was only waiting
            work.accept("greet", 1, {})
            await until(lambda: work.building == "Running the check")

    async def third(id: str) -> None:
        async with serving(tmp_path / "home") as service:
            work = service.work(id)
            assert "closed" in work.task.paused
            assert quiet(work)
            work.resume()
            await until(lambda: is_at(work, "shout", "waiting"))
            assert work.task.good == work.task.head
            assert len(work.task.commits) == 2

    id = asyncio.run(first())
    asyncio.run(second(id))
    asyncio.run(third(id))


def test_stop_and_continue(tmp_path: Path, repo: Path) -> None:
    async def play() -> None:
        async with serving(tmp_path / "home") as service:
            slow = f'"{sys.executable}" -c "import time; time.sleep(30)"'
            work = begin(service, repo, "Change the greeting", slow)
            await until(lambda: work.building.startswith("Running the check"))
            work.stop()
            await until(lambda: quiet(work), 10)
            assert work.task.paused
            assert not work.task.ready
            work.set_commands("", "")
            # Slow on a shared Mac runner: the rest of the plan is made again after the stop.
            await until(lambda: work.task.ready and work.task.step("shout") and quiet(work), 90)

    asyncio.run(play())


def test_a_usage_limit_pauses(tmp_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_SCENE", "limit")

    async def play() -> None:
        async with serving(tmp_path / "home") as service:
            work = begin(service, repo, "Change the greeting")
            await until(lambda: work.task.paused)
            assert "hit your limit" in work.task.paused
            monkeypatch.delenv("FAKE_SCENE")
            work.resume()
            await until(lambda: quiet(work))
            assert work.task.paused == ""

    asyncio.run(play())


def test_a_lost_chat_starts_again(
    tmp_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def play() -> None:
        async with serving(tmp_path / "home") as service:
            work = begin(service, repo, "Change the greeting")
            await until(lambda: work.task.step("shout") and work.task.ready and quiet(work))
            chat = work.task.chat
            monkeypatch.setenv("FAKE_SCENE", "forget")
            work.start()
            await until(lambda: is_at(work, "greet", "waiting") and quiet(work))
            assert work.task.chat != chat
            assert work.task.paused == ""

    asyncio.run(play())


def test_a_command_waits_and_its_files_are_reviewed(
    tmp_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "make.py"
    script.write_text("open('made.txt', 'w').write('made')\nopen('b.bin', 'wb').write(b'\\0\\xff')")
    monkeypatch.setenv("PATH_TO_COMMAND", f'"{sys.executable}" "{script}"')

    async def play() -> None:
        async with serving(tmp_path / "home") as service:
            work = begin(service, repo, "run a command", "")
            work.set_auto(True)
            await until(lambda: work.task.step("shout") and work.task.ready and quiet(work))
            work.start()
            await until(lambda: is_at(work, "make", "waiting") and quiet(work))
            assert not (work.copy.folder / "made.txt").exists()
            work.set_auto(False)
            work.allow("make")
            await until(lambda: is_at(work, "files-make", "waiting"))
            assert step(work, "make").status == "done"
            assert step(work, "files-make").paths == ["b.bin", "made.txt"]
            assert not (work.copy.folder / "made.txt").exists()
            work.accept("files-make", 1, {})
            await until(lambda: is_at(work, "files-make", "done"))
            assert work.saved_state() == "unchecked"
            assert (work.copy.folder / "made.txt").read_text() == "made"
            assert (work.copy.folder / "b.bin").read_bytes() == b"\0\xff"

    asyncio.run(play())


def test_a_path_outside_is_refused(tmp_path: Path, repo: Path) -> None:
    async def play() -> None:
        async with serving(tmp_path / "home") as service:
            work = begin(service, repo, "attack", "")
            await until(lambda: work.task.step("evil") and work.task.ready and quiet(work))
            work.start()
            await until(lambda: any("not a plain path" in line.text for line in work.task.lines))
            await until(lambda: work.task.paused)  # it never proposed the step, even when asked
            assert step(work, "evil").files == []
            assert not (work.copy.folder.parent / "evil.py").exists()

    asyncio.run(play())


def test_a_stale_proposal_is_not_written(tmp_path: Path, repo: Path) -> None:
    async def play() -> None:
        async with serving(tmp_path / "home") as service:
            work = begin(service, repo, "Change the greeting", "")
            await until(lambda: work.task.step("shout") and work.task.ready and quiet(work))
            work.start()
            await until(lambda: is_at(work, "greet", "waiting") and quiet(work))
            step(work, "greet").files[0].old = "something else"
            work.accept("greet", 1, {})
            await until(lambda: is_at(work, "greet", "waiting"))
            assert step(work, "greet").revision == 3
            assert work.task.head == work.task.base

    asyncio.run(play())


def test_the_log_is_complete(tmp_path: Path, repo: Path) -> None:
    async def play() -> None:
        async with serving(tmp_path / "home") as service:
            work = begin(service, repo, "ask me", "")
            await until(lambda: is_at(work, "tone", "waiting") and quiet(work))
            kinds = [kind for kind, _ in service.store.events(work.task.id)]
            assert kinds[0] == "new"
            assert "decision" in kinds
            assert len(kinds) == work.task.seq
            kept = next(t for t in service.store.tasks() if t.id == work.task.id)
            assert json.loads(kept.model_dump_json()) == json.loads(work.task.model_dump_json())

    asyncio.run(play())


def test_a_write_that_fails_waits_for_the_person(
    tmp_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_: object) -> str:
        raise OSError("disk full")

    async def play() -> None:
        async with serving(tmp_path / "home") as service:
            work = begin(service, repo, "Change the greeting", "")
            work.set_auto(True)
            await until(lambda: work.task.step("shout") and work.task.ready and quiet(work))
            with monkeypatch.context() as broken:
                broken.setattr(work.copy, "write", fail)
                work.start()
                await until(lambda: is_at(work, "greet", "waiting") and quiet(work))
            assert "disk full" in work.task.lines[-1].text
            work.accept("greet", 1, {})
            await until(lambda: is_at(work, "check", "done"))

    asyncio.run(play())


def test_an_accept_can_be_undone(tmp_path: Path, repo: Path) -> None:
    async def play() -> None:
        async with serving(tmp_path / "home") as service:
            work = begin(service, repo, "Change the greeting")
            await until(lambda: work.task.step("shout") and work.task.ready and quiet(work))
            work.start()
            await until(lambda: is_at(work, "greet", "waiting") and quiet(work))
            for wait_for in ("written", "done", "next"):
                work.accept("greet", step(work, "greet").revision, {})
                await until(
                    lambda w=wait_for: {
                        "written": step(work, "greet").written,
                        "done": step(work, "greet").status == "done",
                        "next": step(work, "shout").status == "waiting",
                    }[w]
                )
                await work.undo_accept("greet")
                assert step(work, "greet").status == "waiting"
                assert step(work, "shout").status == "planned"
                await until(lambda: quiet(work))
                assert step(work, "greet").status == "waiting"
                assert work.task.head == work.task.base == work.copy.head() == work.task.good
            with pytest.raises(Refused, match="too late"):
                await work.undo_accept("greet")

    asyncio.run(play())
