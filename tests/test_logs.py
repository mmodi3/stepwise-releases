"""The log file: what is written, what is read back, and what must never be in it."""

import logging
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

import pytest

from stepwise_app import logs
from stepwise_app.settings import DEFAULTS


def flush() -> None:
    for handler in logging.getLogger().handlers:
        handler.flush()


def test_records_are_written_and_read_back(tmp_path: Path, written: None) -> None:
    logs.setup(tmp_path, "INFO")
    log = logging.getLogger("stepwise_app.test")
    log.info("first")
    log.warning("second | with a bar")
    log.debug("not written at INFO")
    flush()
    found = logs.read(tmp_path, 100, "DEBUG")
    assert [(r["level"], r["logger"], r["message"]) for r in found] == [
        ("INFO", "stepwise_app.test", "first"),
        ("WARNING", "stepwise_app.test", "second | with a bar"),
    ]
    assert found[0]["time"][:2] == "20" and "T" in found[0]["time"]
    assert (tmp_path / "logs" / "stepwise.log").read_text("utf-8").count("\n") == 2


def test_a_traceback_stays_with_its_record(tmp_path: Path, written: None) -> None:
    logs.setup(tmp_path, "INFO")
    log = logging.getLogger("stepwise_app.test")
    log.info("before")
    try:
        raise ValueError("it broke\nin two lines")
    except ValueError:
        log.exception("trouble with %s", "a task")
    log.error(
        "a line that looks like a header:\n2020-01-01T00:00:00.000 | INFO | fake | not a record"
    )
    log.info("after")
    flush()
    found = logs.read(tmp_path, 100, "INFO")
    assert [r["message"].splitlines()[0] for r in found] == [
        "before",
        "trouble with a task",
        "a line that looks like a header:",
        "after",
    ]
    trouble = found[1]["message"]
    assert found[1]["level"] == "ERROR"
    assert "Traceback (most recent call last)" in trouble
    assert "ValueError: it broke\nin two lines" in trouble
    assert "\t" not in trouble
    assert "| not a record" in found[2]["message"]
    assert len(found) == 4


def test_the_level_filter_and_the_count(tmp_path: Path, written: None) -> None:
    logs.setup(tmp_path, "DEBUG")
    log = logging.getLogger("stepwise_app.test")
    for number in range(5):
        log.debug("d%d", number)
        log.info("i%d", number)
        log.warning("w%d", number)
        log.error("e%d", number)
    flush()
    assert len(logs.read(tmp_path, 1000, "DEBUG")) == 20
    assert {r["level"] for r in logs.read(tmp_path, 1000, "WARNING")} == {"WARNING", "ERROR"}
    assert {r["level"] for r in logs.read(tmp_path, 1000, "ERROR")} == {"ERROR"}
    last = logs.read(tmp_path, 3, "INFO")
    assert [r["message"] for r in last] == ["i4", "w4", "e4"]  # the newest, newest last
    with pytest.raises(ValueError):
        logs.read(tmp_path, 10, "LOUD")


def test_the_level_changes_while_running(tmp_path: Path, written: None) -> None:
    logs.setup(tmp_path, "WARNING")
    log = logging.getLogger("stepwise_app.test")
    log.info("hidden")
    logs.apply({**DEFAULTS, "log_level": "DEBUG"})
    log.debug("shown now")
    logs.apply({**DEFAULTS, "debug": True, "log_level": "ERROR"})  # debug means DEBUG
    log.debug("still shown")
    logs.apply({**DEFAULTS, "log_level": "ERROR"})
    log.warning("hidden again")
    flush()
    messages = [r["message"] for r in logs.read(tmp_path, 100, "DEBUG")]
    assert "hidden" not in messages and "hidden again" not in messages
    assert "shown now" in messages and "still shown" in messages


def test_rotated_files_are_read_oldest_first(tmp_path: Path, written: None) -> None:
    folder = tmp_path / "logs"
    folder.mkdir()
    line = "2026-01-0{n}T00:00:00.000 | INFO | x | {text}\n"
    (folder / "stepwise.log.2").write_text(line.format(n=1, text="oldest"), "utf-8")
    (folder / "stepwise.log.1").write_text(
        line.format(n=2, text="older") + "\ttail of older\n", "utf-8"
    )
    (folder / "stepwise.log").write_text(line.format(n=3, text="newest"), "utf-8")
    assert [f.name for f in logs.files(tmp_path)] == [
        "stepwise.log.2",
        "stepwise.log.1",
        "stepwise.log",
    ]
    found = logs.read(tmp_path, 10, "INFO")
    assert [r["message"] for r in found] == ["oldest", "older\ntail of older", "newest"]
    assert [r["message"] for r in logs.read(tmp_path, 2, "INFO")] == [
        "older\ntail of older",
        "newest",
    ]


def test_the_file_rotates_at_two_megabytes(tmp_path: Path, written: None) -> None:
    logs.setup(tmp_path, "INFO")
    [handler] = [h for h in logging.getLogger().handlers if isinstance(h, RotatingFileHandler)]
    assert (handler.maxBytes, handler.backupCount, handler.encoding) == (
        2 * 1024 * 1024,
        5,
        "utf-8",
    )


def test_secrets_never_reach_the_file(tmp_path: Path, written: None) -> None:
    logs.setup(tmp_path, "INFO")
    logs.add_secret("tok-0123456789abcdef")
    log = logging.getLogger("stepwise_app.test")
    log.info("the token is tok-0123456789abcdef, sent as Authorization: Bearer abcdefghijklmnop")
    log.info("placeholder stays: Bearer ${STEPWISE_TOOLS_TOKEN}")
    flush()
    text = (tmp_path / "logs" / "stepwise.log").read_text("utf-8")
    assert "tok-0123456789abcdef" not in text and "abcdefghijklmnop" not in text
    assert "<secret>" in text and "${STEPWISE_TOOLS_TOKEN}" in text


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_crash_in_a_thread_is_logged(tmp_path: Path, written: None) -> None:
    logs.setup(tmp_path, "INFO")

    def boom() -> None:
        raise RuntimeError("thread went wrong")

    worker = threading.Thread(target=boom, name="helper")
    worker.start()
    worker.join()
    flush()
    [found] = logs.read(tmp_path, 10, "ERROR")
    assert found["level"] == "CRITICAL"
    assert "uncaught exception in thread helper" in found["message"]
    assert "RuntimeError: thread went wrong" in found["message"]


def test_an_event_loop_problem_is_logged(tmp_path: Path, written: None) -> None:
    import asyncio

    logs.setup(tmp_path, "INFO")

    async def main() -> None:
        logs.watch(asyncio.get_running_loop())

        async def fail() -> None:
            raise KeyError("lost task")

        task = asyncio.create_task(fail())
        await asyncio.sleep(0.05)
        del task  # nobody ever looked at its result
        import gc

        gc.collect()
        await asyncio.sleep(0.05)

    asyncio.run(main())
    flush()
    messages = [r["message"] for r in logs.read(tmp_path, 10, "ERROR")]
    assert any("KeyError" in m and "lost task" in m for m in messages)


def test_a_folder_that_cannot_be_written_does_not_stop_the_app(
    tmp_path: Path, written: None, capsys: pytest.CaptureFixture[str]
) -> None:
    blocked = tmp_path / "file"
    blocked.write_text("not a folder")
    logs.setup(blocked, "INFO")
    assert "no log file" in capsys.readouterr().err


def test_the_agent_is_logged_with_its_command_and_output(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    import asyncio
    import uuid

    from conftest import collect
    from stepwise_app.agent import Task
    from stepwise_app.claude import ClaudeCode, Tuning

    async def work() -> None:
        agent = ClaudeCode()
        agent.tune = lambda: Tuning("opus", ("--max-turns", "2"))
        run = await agent.start(str(uuid.uuid4()), Task(tmp_path, "hello"))
        await collect(run.events())

    caplog.set_level(logging.INFO, logger="stepwise_app")
    asyncio.run(work())
    assert "starting Claude Code in" in caplog.text
    assert "agent out" not in caplog.text and "command line" not in caplog.text
    assert "exited with code 0 after" in caplog.text
    caplog.clear()
    caplog.set_level(logging.DEBUG, logger="stepwise_app")
    asyncio.run(work())
    assert "--model opus --max-turns 2 --restricted" in caplog.text
    assert "agent " in caplog.text and " out: " in caplog.text
