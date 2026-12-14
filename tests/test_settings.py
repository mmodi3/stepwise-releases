"""The settings file: its defaults, its checks, and that a hand edit counts while the app runs."""

import json
import logging
import os
from pathlib import Path
from typing import Any

import pytest

from stepwise_app import claude
from stepwise_app.agent import AgentError, Task
from stepwise_app.claude import ClaudeCode, Tuning
from stepwise_app.settings import (
    DEFAULTS,
    NAME,
    RESTART,
    BadSetting,
    Settings,
    check_args,
    effective_debug,
    effective_level,
)


def edit_by_hand(file: Path, text: str) -> None:
    """Write as an editor would, and make sure the file's time differs from before."""
    before = file.stat().st_mtime_ns if file.exists() else 0
    file.write_text(text, "utf-8")
    os.utime(file, ns=(before + 5_000_000_000, before + 5_000_000_000))


def test_defaults_when_there_is_no_file(tmp_path: Path) -> None:
    settings = Settings(tmp_path)
    assert settings.file == tmp_path / NAME
    assert settings.current() == DEFAULTS
    assert not settings.file.exists()  # reading does not make the file
    assert RESTART == ["debug"]
    assert DEFAULTS["pull_remote"] == "origin"
    assert DEFAULTS["update_repo"] == "mmodi3/stepwise-releases"


def test_a_partial_update_keeps_the_rest(tmp_path: Path) -> None:
    settings = Settings(tmp_path)
    kept = settings.update({"model": "opus", "theme": "dark"})
    assert kept == {**DEFAULTS, "model": "opus", "theme": "dark"}
    assert settings.update({"log_level": "ERROR"})["model"] == "opus"
    on_disk = json.loads(settings.file.read_text("utf-8"))
    assert on_disk == {**DEFAULTS, "model": "opus", "theme": "dark", "log_level": "ERROR"}
    assert Settings(tmp_path).current() == on_disk  # a new start reads the same
    assert [p.name for p in tmp_path.iterdir()] == [NAME]  # no half-written leftovers


BAD: list[dict[str, Any]] = [
    {"nothing": 1},
    {"theme": "purple"},
    {"theme": 3},
    {"log_level": "info"},
    {"log_level": "LOUD"},
    {"debug": "yes"},
    {"debug": 1},
    {"model": 5},
    {"model": "two words"},
    {"model": "--dangerous"},
    {"model": "line\nbreak"},
    {"claude_path": ["a"]},
    {"claude_path": "x" * 1001},
    {"pull_remote": "-x"},
    {"pull_base": "has space"},
    {"update_repo": "no-slash"},
    {"update_repo": "a/b/c"},
    {"update_repo": "../x"},
    {"update_repo": "owner/na me"},
    {"extra_args": "--verbose"},
    {"extra_args": [1]},
    {"extra_args": ["--verbose"] * 41},
]


@pytest.mark.parametrize("values", BAD)
def test_bad_values_are_refused_and_nothing_is_kept(tmp_path: Path, values: dict[str, Any]) -> None:
    settings = Settings(tmp_path)
    with pytest.raises(BadSetting):
        settings.update({"model": "fine", **values})
    assert settings.current()["model"] == ""
    assert not settings.file.exists()


def test_the_message_names_the_problem(tmp_path: Path) -> None:
    settings = Settings(tmp_path)
    with pytest.raises(BadSetting, match="'colour' is not a setting"):
        settings.update({"colour": "red"})
    with pytest.raises(BadSetting, match="theme must be one of system, light, dark"):
        settings.update({"theme": "x"})


def test_a_hand_edit_counts_at_once(tmp_path: Path) -> None:
    settings = Settings(tmp_path)
    heard: list[str] = []
    settings.subscribe(lambda values: heard.append(values["log_level"]))
    assert settings.current()["log_level"] == "INFO"
    edit_by_hand(settings.file, '{"log_level": "DEBUG", "model": "haiku"}')
    now = settings.current()
    assert (now["log_level"], now["model"], now["theme"]) == ("DEBUG", "haiku", "system")
    assert heard == ["INFO", "DEBUG"]
    edit_by_hand(settings.file, '{"log_level": "ERROR"}')
    assert settings.current()["model"] == ""  # a key taken out is its default again
    settings.file.unlink()
    assert settings.current() == DEFAULTS


def test_a_corrupt_file_means_defaults_and_a_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    settings = Settings(tmp_path)
    settings.update({"model": "opus"})
    caplog.set_level(logging.WARNING)
    edit_by_hand(settings.file, "{ not json")
    assert settings.current() == DEFAULTS
    assert "cannot be read" in caplog.text
    edit_by_hand(settings.file, "[1, 2]")
    assert settings.current() == DEFAULTS
    edit_by_hand(settings.file, '{"model": "back"}')
    assert settings.current()["model"] == "back"
    assert Settings(tmp_path).current()["model"] == "back"


def test_a_bad_value_in_the_file_costs_only_that_setting(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    settings = Settings(tmp_path)
    caplog.set_level(logging.WARNING)
    edit_by_hand(
        settings.file,
        json.dumps(
            {
                "model": "opus",
                "theme": "plaid",
                "colour": "red",
                "extra_args": ["--max-turns", "5", "--tools", "Bash"],
            }
        ),
    )
    now = settings.current()
    assert (now["model"], now["theme"], now["extra_args"]) == ("opus", "system", [])
    assert "theme must be one of" in caplog.text
    assert "'colour' is not a setting" in caplog.text
    assert "would loosen" in caplog.text


def test_writing_over_a_corrupt_file_repairs_it(tmp_path: Path) -> None:
    settings = Settings(tmp_path)
    settings.file.write_text("garbage", "utf-8")
    settings.update({"theme": "light"})
    assert json.loads(settings.file.read_text("utf-8"))["theme"] == "light"


def test_the_environment_wins_over_the_file(monkeypatch: pytest.MonkeyPatch) -> None:
    values = {**DEFAULTS, "log_level": "WARNING"}
    assert (effective_level(values), effective_debug(values)) == ("WARNING", False)
    assert effective_level({**values, "debug": True}) == "DEBUG"
    monkeypatch.setenv("STEPWISE_DEBUG", "1")
    assert (effective_level(values), effective_debug(values)) == ("DEBUG", True)
    monkeypatch.setenv("STEPWISE_DEBUG", "0")
    assert effective_debug({**values, "debug": True}) is False
    monkeypatch.setenv("STEPWISE_LOG_LEVEL", "error")
    assert effective_level({**values, "debug": True}) == "ERROR"
    monkeypatch.setenv("STEPWISE_LOG_LEVEL", "nonsense")
    assert effective_level(values) == "WARNING"


GOOD: list[list[str]] = [
    [],
    ["--verbose"],
    ["--max-turns", "12"],
    ["--max-turns=12"],
    ["--fallback-model", "claude-haiku-4-5", "--verbose"],
    ["--betas", "context-1m-2025-08-07"],
    ["--debug"],
    ["--debug", "api,hooks"],
    ["--debug", "--verbose"],
    ["--debug=api", "--max-budget-usd", "2.5"],
]


@pytest.mark.parametrize("args", GOOD)
def test_harmless_extra_args_are_kept(args: list[str]) -> None:
    assert check_args(args) == args


FORBIDDEN = (
    "--tools --allowedTools --allowed-tools --disallowedTools --disallowed-tools --permission-mode "
    "--permission-prompts --dangerously-skip-permissions --restricted --strict-mcp-config "
    "--mcp-config --settings --add-dir --disable-slash-commands -p --print --output-format "
    "--input-format --resume --continue -c -r --session-id --system-prompt "
    "--system-prompt-file --append-system-prompt --append-system-prompt-file --model"
).split()


@pytest.mark.parametrize("flag", FORBIDDEN)
def test_flags_that_could_loosen_the_limits_are_refused(flag: str) -> None:
    for args in ([flag], [flag, "x"], [f"{flag}=x"], ["--verbose", flag, "Read,Bash"]):
        with pytest.raises(BadSetting):
            check_args(args)
    for args in ([flag.upper()], [flag.upper(), "x"]):
        with pytest.raises(BadSetting):
            check_args(args)


@pytest.mark.parametrize(
    "args",
    [
        ["--future-flag"],
        ["bare"],
        ["--max-turns"],
        ["--max-turns", "many"],
        ["--max-turns", "0"],
        ["--max-turns", "-1"],
        ["--max-turns=", "5"],
        ["--max-turns", "--verbose"],
        ["--max-budget-usd", "free"],
        ["--verbose=1"],
        ["--fallback-model", "a b"],
        ["--fallback-model", "--tools"],
        ["--system-prompt-anything", "x"],
        ["--append-whatever", "x"],
        ["--max-turns", "5", "Bash"],
        ["--debug", "x;rm"],
    ],
)
def test_anything_not_known_to_be_harmless_is_refused(args: list[str]) -> None:
    with pytest.raises(BadSetting):
        check_args(args)


def test_the_command_always_has_every_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    seen: list[list[str]] = []

    async def start(command: list[str], task: Task, env: dict[str, str]) -> None:
        seen.append(command)

    monkeypatch.setattr(claude.AgentRun, "start", start)  # pyright: ignore[reportArgumentType]
    agent = ClaudeCode()
    task = Task(tmp_path, "do it")
    extras = [["--max-turns", "3", "--verbose"], ["--debug", "--fallback-model", "m"], []]
    for extra in extras:
        agent.tune = lambda extra=extra: Tuning("opus", tuple(extra))
        asyncio.run(agent.start("chat-1", task))
        asyncio.run(agent.resume("chat-1", task))
    assert len(seen) == 2 * len(extras)
    for command in seen:
        where = command.index("--restricted")
        assert command[where : where + len(claude._LIMITS)] == list(claude._LIMITS)  # pyright: ignore[reportPrivateUsage]
        assert command[command.index("--model") + 1] == "opus"
        assert command.index("--model") < where  # nothing after the limits can undo them
        assert command[-2] in ("--session-id", "--resume")
    assert ["--max-turns", "3", "--verbose"] == seen[0][
        seen[0].index("--max-turns") : seen[0].index("--max-turns") + 3
    ]
    plain = ClaudeCode()
    plain.tune = lambda: Tuning("", ())
    asyncio.run(plain.start("c", task))
    assert "--model" not in seen[-1]


def test_an_edited_file_cannot_loosen_the_limits_either(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    agent = ClaudeCode()
    agent.tune = lambda: Tuning("", ("--tools", "Bash"))
    with pytest.raises(AgentError, match="extra_args"):
        asyncio.run(agent.start("c", Task(tmp_path, "x")))
