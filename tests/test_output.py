"""Output arrives live and whole, prompts arrive unchanged, failures are reported."""

import asyncio
import json
import time
from pathlib import Path

import pytest

from conftest import collect
from stepwise_app.agent import AgentError, Task
from stepwise_app.claude import ClaudeCode
from stepwise_app.events import Ended, ErrorLine, Event, Message, Other, Result, Started


def play(prompt: str, repo: Path) -> list[Event]:
    async def go() -> list[Event]:
        run = await ClaudeCode().start("chat-1", Task(repo, prompt, 30))
        return await collect(run.events())

    return asyncio.run(go())


def test_lines_arrive_before_the_agent_ends(tmp_path: Path) -> None:
    async def go() -> float:
        began = time.monotonic()
        run = await ClaudeCode().start("chat-1", Task(tmp_path, "slow", 30))
        events = run.events()
        async for event in events:
            if event == Message("first"):
                break
        took = time.monotonic() - began
        await events.aclose()
        return took

    assert asyncio.run(go()) < 20


@pytest.mark.parametrize(
    "prompt", ["\"quoted\" 'too'", "a\nb", "& | > %PATH% $(x) `y`", "é 日本 🎉"]
)
def test_odd_prompts_arrive_unchanged(prompt: str, tmp_path: Path) -> None:
    events = play(prompt, tmp_path)
    message = next(event for event in events if isinstance(event, Message))
    assert json.loads(message.text)["prompt"] == prompt


def test_the_limits_are_really_passed(tmp_path: Path) -> None:
    message = next(event for event in play("hello", tmp_path) if isinstance(event, Message))
    args = json.loads(message.text)["args"]
    assert args[args.index("--tools") + 1] == "Read,Glob,Grep"
    assert args[args.index("--permission-prompts") + 1] == "none"
    assert {"--restricted", "--strict-mcp-config", "--disable-slash-commands"} <= set(args)
    assert args[-2:] == ["--session-id", "chat-1"]


def test_a_failing_agent(tmp_path: Path) -> None:
    events = play("fail", tmp_path)
    assert events[0] == Started("chat-1")
    assert ErrorLine("it broke") in events
    assert Result(False, "no luck") in events
    assert events[-1] == Ended("exited", 3)


def test_long_lines_and_full_error_output(tmp_path: Path) -> None:
    assert Message("y" * 5_000_000) in play("long", tmp_path)
    assert ErrorLine("x" * 3_000_000) in play("noise", tmp_path)


def test_broken_and_partial_lines_are_kept(tmp_path: Path) -> None:
    events = play("broken", tmp_path)
    assert events[1:] == [
        Other('{"type": "result"'),
        Other(chr(0xFFFD) * 2),
        Other("no ending"),
        Ended("exited", 0),
    ]


def test_a_missing_program(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STEPWISE_CLAUDE", str(tmp_path / "nothing.exe"))
    with pytest.raises(AgentError, match="Could not start"):
        play("hello", tmp_path)
    monkeypatch.delenv("STEPWISE_CLAUDE")
    monkeypatch.setattr("stepwise_app.claude.candidates", lambda: iter(()))
    with pytest.raises(AgentError, match="not found"):
        ClaudeCode().find()
