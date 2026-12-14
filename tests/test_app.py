"""The app itself, from source or compiled (see STEPWISE_APP in conftest)."""

import json
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import app_command, child_pid, gone

CHAT = "0b2f1a52-6f0b-4c5d-9a37-1d2c3b4a5e6f"


def launch(*args: str) -> subprocess.Popen[str]:
    command = [*app_command(), *args]
    if sys.platform == "win32":
        return subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,  # so we can send it Ctrl+Break
        )
    return subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        encoding="utf-8",
        start_new_session=True,  # its own group, as a terminal would give it
    )


def interrupt(app: subprocess.Popen[str]) -> None:
    """What a person's Ctrl+Break (Windows) or Ctrl+C (Mac) sends."""
    app.send_signal(signal.CTRL_BREAK_EVENT if sys.platform == "win32" else signal.SIGINT)


def finish(*args: str) -> tuple[int, str]:
    app = launch(*args)
    output, _ = app.communicate(timeout=60)
    return app.returncode, output


def read_child(app: subprocess.Popen[str]) -> int:
    assert app.stdout
    for line in app.stdout:
        if "child " in line:
            return child_pid(line)
    raise AssertionError("the app ended without naming a child")


def test_output_is_live_and_ctrl_break_ends_everything(tmp_path: Path) -> None:
    app = launch("run", "--repo", str(tmp_path), "family")
    child = read_child(app)  # arrives while the agent is still at work
    interrupt(app)
    output, _ = app.communicate(timeout=30)
    assert "[stopped]" in output
    assert app.returncode == 130
    assert gone(child)


@pytest.mark.skipif(
    sys.platform != "win32",
    reason="only Windows ends the agent when the app itself is killed; a Mac process group "
    "outlives a killed app",
)
def test_killing_the_app_ends_everything(tmp_path: Path) -> None:
    app = launch("run", "--repo", str(tmp_path), "family")
    child = read_child(app)
    app.kill()
    app.wait(timeout=30)
    assert gone(child)


def test_time_limit(tmp_path: Path) -> None:
    code, output = finish("run", "--repo", str(tmp_path), "--time-limit", "3", "family")
    assert code == 124
    assert "[timed out]" in output
    assert gone(child_pid(output))


def test_a_new_chat_works(tmp_path: Path) -> None:
    code, output = finish("run", "--repo", str(tmp_path), 'é 日本 "q" & |')
    assert code == 0
    assert "[worked]" in output
    line = next(line for line in output.splitlines() if line.startswith("{"))
    said = json.loads(line)
    assert said["prompt"] == 'é 日本 "q" & |'
    assert "--session-id" in said["args"]


def test_resume_passes_the_chat(tmp_path: Path) -> None:
    code, output = finish("resume", CHAT, "--repo", str(tmp_path), "hello")
    assert code == 0
    assert f"[chat {CHAT}]" in output
    assert "--resume" in output


def test_a_failing_agent(tmp_path: Path) -> None:
    code, output = finish("run", "--repo", str(tmp_path), "fail")
    assert code == 1
    assert "[failed] no luck" in output
    assert "[error] it broke" in output


@pytest.mark.parametrize(
    "args",
    [
        ["run", "--repo", "no such folder", "x"],
        ["run", "--repo", ".", "--time-limit", "nan", "x"],
        ["resume", "not-a-chat", "--repo", ".", "x"],
        ["run", "x"],
    ],
)
def test_bad_input_is_refused(args: list[str]) -> None:
    code, output = finish(*args)
    assert code == 2
    assert "error:" in output


def test_a_missing_program(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STEPWISE_CLAUDE", str(tmp_path / "nothing.exe"))
    code, output = finish("run", "--repo", str(tmp_path), "x")
    assert code == 1
    assert "Could not start" in output
    assert "Traceback" not in output
