"""However a run ends, the agent and the program it started must both be gone."""

import asyncio
import os
from pathlib import Path

import pytest

from conftest import child_pid, gone, is_alive
from stepwise_app.agent import Task
from stepwise_app.claude import ClaudeCode
from stepwise_app.events import Ended, Event, Message


async def play(prompt: str, repo: Path, limit: float | None = None, act: str = "") -> list[Event]:
    """Runs a scene; once the child is known, `act` stops, fails or quits."""
    run = await ClaudeCode().start("chat-1", Task(repo, prompt, limit))
    events = run.events()
    seen: list[Event] = []
    pids: list[int] = []
    try:
        async for event in events:
            seen.append(event)
            if isinstance(event, Message) and (pid := child_pid(event.text)):
                pids += [pid, run._transport.get_pid()]  # pyright: ignore[reportPrivateUsage]
                if act == "stop":
                    run.stop()
                if act == "fail":
                    raise RuntimeError("the caller broke")
                if act == "quit":
                    break
    finally:
        await events.aclose()
        assert len(pids) == 2
        assert all([gone(pid) for pid in pids])
    return seen


def test_the_check_itself() -> None:
    assert is_alive(os.getpid())


def test_stop(tmp_path: Path) -> None:
    assert asyncio.run(play("family", tmp_path, 60, "stop"))[-1] == Ended("stopped", None)


def test_time_limit(tmp_path: Path) -> None:
    assert asyncio.run(play("family", tmp_path, 3))[-1] == Ended("timed out", None)


def test_normal_end(tmp_path: Path) -> None:
    assert asyncio.run(play("family then end", tmp_path, 60))[-1] == Ended("exited", 0)


def test_caller_quits(tmp_path: Path) -> None:
    asyncio.run(play("family", tmp_path, 60, "quit"))


def test_caller_fails(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="the caller broke"):
        asyncio.run(play("family", tmp_path, 60, "fail"))
