"""Task requests from the command line: the inbox folder, and `stepwise-app new`."""

import io
import json
import os
import sys
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from stepwise_app import cli, inbox
from stepwise_app.safe_copy import home
from stepwise_app.window import lock, watch_inbox

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)


def files(folder: Path) -> list[str]:
    return sorted(entry.name for entry in (folder / "inbox").iterdir())


def plant(folder: Path, id: str, body: object) -> Path:
    (folder / "inbox").mkdir(parents=True, exist_ok=True)
    place = folder / "inbox" / f"{id}.json"
    place.write_text(body if isinstance(body, str) else json.dumps(body))
    return place


def good(path: Path, message: str = "do it") -> dict[str, object]:
    return {"version": 1, "path": str(path), "message": message, "plan": False, "made": "now"}


def made(at: datetime, tail: str = "a" * 32) -> str:
    return f"{at.strftime('%Y%m%dT%H%M%S%fZ')}-{tail}"


def test_write_then_peek_then_take(tmp_path: Path) -> None:
    folder = tmp_path / "home"
    id = inbox.write(folder, tmp_path, "  Add a retry  ", True, NOW)
    assert inbox.is_id(id)
    assert files(folder) == [f"{id}.json"]  # no half-written file is left
    saved = json.loads((folder / "inbox" / f"{id}.json").read_text())
    assert saved == {
        "version": 2,
        "path": str(tmp_path.resolve()),
        "message": "Add a retry",
        "plan": True,
        "made": NOW.isoformat(),
        "setup": None,
        "check": None,
        "mode": None,
    }
    now = NOW.timestamp()
    found = inbox.peek(folder, now)
    assert found == inbox.Request(id, str(tmp_path.resolve()), "Add a retry", True)
    assert files(folder) == [f"{id}.json"]  # peek leaves it
    assert inbox.take(folder, now) == found
    assert files(folder) == []
    assert inbox.peek(folder, now) is None


def test_the_oldest_comes_first(tmp_path: Path) -> None:
    folder = tmp_path / "home"
    second = inbox.write(folder, tmp_path, "two", False, NOW + timedelta(seconds=5))
    first = inbox.write(folder, tmp_path, "one", False, NOW)
    found = inbox.peek(folder, NOW.timestamp())
    assert found is not None and found.id == first
    inbox.remove(folder, first)
    found = inbox.peek(folder, NOW.timestamp())
    assert found is not None and found.id == second


def test_commands_and_mode_are_kept(tmp_path: Path) -> None:
    folder = tmp_path / "home"
    id = inbox.write(
        folder,
        tmp_path,
        "Add a retry",
        True,
        NOW,
        setup="  brazil-build ",
        check="brazil-build release && npm test",
        mode="automatic",
    )
    saved = json.loads((folder / "inbox" / f"{id}.json").read_text())
    assert saved["version"] == 2
    assert (saved["setup"], saved["check"], saved["mode"]) == (
        "brazil-build",
        "brazil-build release && npm test",
        "automatic",
    )
    found = inbox.peek(folder, NOW.timestamp())
    assert found is not None
    assert found.prefilled() == {
        "setup": "brazil-build",
        "check": "brazil-build release && npm test",
        "mode": "automatic",
    }


def test_no_command_is_not_a_command_left_out(tmp_path: Path) -> None:
    folder = tmp_path / "home"
    inbox.write(folder, tmp_path, "x", False, NOW, setup="")
    found = inbox.peek(folder, NOW.timestamp())
    assert found is not None and found.setup == "" and found.check is None
    assert found.prefilled() == {"setup": ""}


def test_a_version_1_file_is_still_read(tmp_path: Path) -> None:
    folder = tmp_path / "home"
    id = made(NOW)
    plant(folder, id, good(tmp_path, "from 0.5.0"))
    found = inbox.peek(folder, NOW.timestamp())
    assert found == inbox.Request(id, str(tmp_path), "from 0.5.0", False)
    assert found is not None
    assert (found.setup, found.check, found.mode) == (None, None, None)


@pytest.mark.parametrize(
    ("given", "why"),
    [
        ({"check": "npm ci\nnpm test"}, "one line"),
        ({"setup": "a\x00b"}, "one line"),
        ({"check": "\x1b[31m"}, "one line"),
        ({"check": "x" * 2001}, "too long"),
        ({"mode": "fast"}, "mode must be"),
    ],
)
def test_bad_commands_and_modes_are_refused(
    tmp_path: Path, given: dict[str, Any], why: str
) -> None:
    with pytest.raises(inbox.Refusal, match=why):
        inbox.write(tmp_path / "home", tmp_path, "x", False, NOW, **given)
    assert not (tmp_path / "home" / "inbox").exists()


def test_unicode_survives(tmp_path: Path) -> None:
    folder = tmp_path / "home"
    inbox.write(folder, tmp_path, 'é 日本 "q" & |\nline two', False, NOW)
    found = inbox.peek(folder, NOW.timestamp())
    assert found is not None and found.message == 'é 日本 "q" & |\nline two'


@pytest.mark.parametrize("message", ["", "   \n\t "])
def test_an_empty_message_is_refused(tmp_path: Path, message: str) -> None:
    with pytest.raises(inbox.Refusal, match="empty"):
        inbox.write(tmp_path / "home", tmp_path, message, False)
    assert not (tmp_path / "home" / "inbox").exists()


def test_a_message_that_is_too_long_is_refused(tmp_path: Path) -> None:
    inbox.write(tmp_path / "home", tmp_path, "x" * 50_000, False)  # exactly the limit is fine
    with pytest.raises(inbox.Refusal, match="too long"):
        inbox.write(tmp_path / "home", tmp_path, "x" * 50_001, False)


def test_a_folder_that_is_not_there_is_refused(tmp_path: Path) -> None:
    with pytest.raises(inbox.Refusal, match="not a folder"):
        inbox.write(tmp_path / "home", tmp_path / "nothing", "x", False)
    (tmp_path / "file").write_text("")
    with pytest.raises(inbox.Refusal, match="not a folder"):
        inbox.write(tmp_path / "home", tmp_path / "file", "x", False)


def test_only_twenty_wait(tmp_path: Path) -> None:
    folder = tmp_path / "home"
    for number in range(inbox.MAX_WAITING):
        inbox.write(folder, tmp_path, f"task {number}", False, NOW)
    with pytest.raises(inbox.Refusal, match="already waiting"):
        inbox.write(folder, tmp_path, "one more", False, NOW)
    assert len(files(folder)) == inbox.MAX_WAITING
    inbox.take(folder, NOW.timestamp())
    inbox.write(folder, tmp_path, "now there is room", False, NOW)


def test_old_requests_are_dropped(tmp_path: Path) -> None:
    folder = tmp_path / "home"
    old = made(NOW - timedelta(hours=25))
    recent = made(NOW - timedelta(hours=23))
    plant(folder, old, good(tmp_path, "old"))
    plant(folder, recent, good(tmp_path, "recent"))
    found = inbox.peek(folder, NOW.timestamp())
    assert found is not None and found.message == "recent"
    assert files(folder) == [f"{recent}.json"]


def test_old_requests_do_not_count_against_the_limit(tmp_path: Path) -> None:
    folder = tmp_path / "home"
    for number in range(inbox.MAX_WAITING):
        plant(folder, made(NOW - timedelta(days=2), f"{number:032x}"), good(tmp_path))
    inbox.write(folder, tmp_path, "fits", False, NOW)
    assert len(files(folder)) == 1


@pytest.mark.parametrize(
    "body",
    [
        "not json {",
        "[]",
        '{"version": 1}',
        {"version": 3, "path": "/x", "message": "m", "plan": False, "made": "n"},
        {"version": 1, "path": "/x", "message": "m", "plan": False, "made": "n", "check": "x"},
        {"version": 2, "path": "/x", "message": "m", "plan": False, "made": "n", "check": "a\nb"},
        {"version": 2, "path": "/x", "message": "m", "plan": False, "made": "n", "mode": "fast"},
        {"version": 2, "path": "/x", "message": "m", "plan": False, "made": "n", "setup": 3},
        {"version": 1, "path": "relative/dir", "message": "m", "plan": False, "made": "n"},
        {"version": 1, "path": "/x", "message": "  ", "plan": False, "made": "n"},
        {"version": 1, "path": "/x", "message": "m" * 50_001, "plan": False, "made": "n"},
        {"version": 1, "path": "/x", "message": "m", "plan": "maybe", "made": "n"},
    ],
)
def test_corrupt_files_are_removed(tmp_path: Path, body: object) -> None:
    folder = tmp_path / "home"
    bad = made(NOW - timedelta(minutes=2))
    fine = made(NOW - timedelta(minutes=1))
    plant(folder, bad, body)
    plant(folder, fine, good(tmp_path, "fine"))
    found = inbox.peek(folder, NOW.timestamp())
    assert found is not None and found.message == "fine"
    assert files(folder) == [f"{fine}.json"]


@pytest.mark.skipif(sys.platform == "win32", reason="links need a privilege on Windows")
def test_a_link_is_removed_not_followed(tmp_path: Path) -> None:
    folder = tmp_path / "home"
    secret = tmp_path / "secret.json"
    secret.write_text(json.dumps(good(tmp_path, "from elsewhere")))
    (folder / "inbox").mkdir(parents=True)
    id = made(NOW)
    os.symlink(secret, folder / "inbox" / f"{id}.json")
    assert inbox.peek(folder, NOW.timestamp()) is None
    assert files(folder) == []
    assert secret.exists()


def test_other_names_in_the_folder_are_ignored(tmp_path: Path) -> None:
    folder = tmp_path / "home"
    (folder / "inbox").mkdir(parents=True)
    for name in ("notes.txt", "x.json", ".hidden.tmp"):
        (folder / "inbox" / name).write_text("{}")
    assert inbox.peek(folder, NOW.timestamp()) is None
    assert len(files(folder)) == 3  # not ours, so not touched


@pytest.mark.parametrize(
    "id",
    [
        "",
        "..",
        "../x",
        "..%2Fx",
        "a/b",
        made(NOW) + "/..",
        made(NOW) + ".json",
        "x" * 49,
        made(NOW, "G" * 32),
    ],
)
def test_an_id_that_is_not_one_is_refused(tmp_path: Path, id: str) -> None:
    folder = tmp_path / "home"
    (tmp_path / "x.json").write_text("{}")
    inbox.write(folder, tmp_path, "keep", False, NOW)
    assert not inbox.is_id(id)
    assert not inbox.remove(folder, id)
    assert (tmp_path / "x.json").exists()
    assert len(files(folder)) == 1


def test_removing_an_unknown_id(tmp_path: Path) -> None:
    assert not inbox.remove(tmp_path / "home", made(NOW))


def test_the_watcher_wakes_for_each_new_request(tmp_path: Path) -> None:
    folder = tmp_path / "home"
    woke: list[int] = []
    arrived = threading.Event()

    def wake() -> None:
        woke.append(1)
        arrived.set()

    stop = threading.Event()
    watching = threading.Thread(target=watch_inbox, args=(folder, wake, stop), daemon=True)
    watching.start()
    try:
        assert not arrived.wait(1.5)
        inbox.write(folder, tmp_path, "one", False)
        assert arrived.wait(5)
        arrived.clear()
        assert not arrived.wait(1.5)  # the same request does not wake it twice
        inbox.write(folder, tmp_path, "two", False)
        assert arrived.wait(5)
    finally:
        stop.set()
        watching.join(5)
    assert len(woke) == 2


# stepwise-app new


class Launched:
    def __init__(self) -> None:
        self.times = 0


@pytest.fixture
def launched(monkeypatch: pytest.MonkeyPatch) -> Launched:
    """The app is never really started by a test."""
    count = Launched()

    def start() -> None:
        count.times += 1

    monkeypatch.setattr(cli, "start_app", start)
    return count


def waiting() -> list[inbox.Request]:
    found: list[inbox.Request] = []
    while (one := inbox.take(home())) is not None:
        found.append(one)
    return found


def test_new_starts_the_app_when_it_is_not_open(
    tmp_path: Path, launched: Launched, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["new", "--repo", str(tmp_path), "Add a retry"]) == 0
    assert capsys.readouterr().out == (
        "Starting Stepwise with your task. Check it and press Plan it.\n"
    )
    assert launched.times == 1
    [request] = waiting()
    assert (request.path, request.message, request.plan) == (
        str(tmp_path.resolve()),
        "Add a retry",
        False,
    )


def test_new_only_sends_when_the_app_is_open(
    tmp_path: Path, launched: Launched, capsys: pytest.CaptureFixture[str]
) -> None:
    with lock(home()):
        assert cli.main(["new", "--repo", str(tmp_path), "--plan", "step one"]) == 0
        assert capsys.readouterr().out == "Sent to Stepwise. Check it and press Use this plan.\n"
        # the check took the lock for a moment and gave it back
        assert cli.is_open()
    assert not cli.is_open()
    assert launched.times == 0
    [request] = waiting()
    assert request.plan is True


def test_new_reads_standard_input(
    tmp_path: Path, launched: Launched, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO("from a pipe\nsecond line\n"))
    assert cli.main(["new", "--repo", str(tmp_path), "-"]) == 0
    [request] = waiting()
    assert request.message == "from a pipe\nsecond line"


def test_new_reads_a_file(tmp_path: Path, launched: Launched) -> None:
    plan = tmp_path / "plan.md"
    plan.write_text("# Plan\n\n1. First\n2. Second\n", "utf-8")
    assert cli.main(["new", "--repo", str(tmp_path), "--plan", "--file", str(plan)]) == 0
    [request] = waiting()
    assert request.message.startswith("# Plan") and request.plan


@pytest.mark.parametrize(
    "args",
    [
        ["new", "--repo", ".", "x", "--file", "plan.md"],  # both
        ["new", "--repo", "."],  # neither
        ["new", "--repo", "no such folder", "x"],
    ],
)
def test_new_wants_exactly_one_task_and_a_folder(args: list[str], launched: Launched) -> None:
    with pytest.raises(SystemExit) as stop:
        cli.main(args)
    assert stop.value.code == 2
    assert launched.times == 0
    assert waiting() == []


def test_new_refuses_a_bad_task(
    tmp_path: Path, launched: Launched, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["new", "--repo", str(tmp_path), "   "]) == 2
    assert "empty" in capsys.readouterr().err
    assert cli.main(["new", "--repo", str(tmp_path), "x" * 50_001]) == 2
    assert "too long" in capsys.readouterr().err
    assert cli.main(["new", "--repo", str(tmp_path), "--file", str(tmp_path / "none.md")]) == 2
    assert "Could not read" in capsys.readouterr().err
    big = tmp_path / "big.md"
    big.write_text("x" * 500_000)
    assert cli.main(["new", "--repo", str(tmp_path), "--file", str(big)]) == 2
    assert "too long" in capsys.readouterr().err
    assert launched.times == 0
    assert waiting() == []


def test_new_refuses_a_twenty_first(
    tmp_path: Path, launched: Launched, capsys: pytest.CaptureFixture[str]
) -> None:
    for number in range(inbox.MAX_WAITING):
        assert cli.main(["new", "--repo", str(tmp_path), f"task {number}"]) == 0
    capsys.readouterr()
    assert cli.main(["new", "--repo", str(tmp_path), "one more"]) == 1
    assert "already waiting" in capsys.readouterr().err
    assert len(waiting()) == inbox.MAX_WAITING


def test_a_failed_start_keeps_the_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def broken() -> None:
        raise FileNotFoundError("no such program")

    monkeypatch.setattr(cli, "start_app", broken)
    assert cli.main(["new", "--repo", str(tmp_path), "x"]) == 1
    assert "could not start Stepwise" in capsys.readouterr().err
    assert len(waiting()) == 1


def test_new_fills_in_the_commands_and_mode(
    tmp_path: Path, launched: Launched, capsys: pytest.CaptureFixture[str]
) -> None:
    args = ["new", "--repo", str(tmp_path), "--plan", "--file", str(tmp_path / "plan.md")]
    (tmp_path / "plan.md").write_text("# Plan\n\n1. One\n", "utf-8")
    flags = ["--setup", "brazil-build", "--check", "brazil-build release && npm test"]
    assert cli.main([*args, *flags, "--mode", "automatic"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out == [
        "Starting Stepwise with your task. Check it and press Use this plan.",
        "Filled in set up: brazil-build; build and test: brazil-build release && npm test; "
        "mode: automatic. You still confirm them.",
    ]
    [request] = waiting()
    assert (request.setup, request.check, request.mode) == (
        "brazil-build",
        "brazil-build release && npm test",
        "automatic",
    )


def test_new_says_none_with_no_setup_and_no_check(tmp_path: Path, launched: Launched) -> None:
    assert cli.main(["new", "--repo", str(tmp_path), "--no-setup", "--no-check", "x"]) == 0
    [request] = waiting()
    assert (request.setup, request.check, request.mode) == ("", "", None)


def test_new_json(tmp_path: Path, launched: Launched, capsys: pytest.CaptureFixture[str]) -> None:
    with lock(home()):
        assert (
            cli.main(["new", "--repo", str(tmp_path), "--check", "make test", "--json", "x"]) == 0
        )
    said = json.loads(capsys.readouterr().out)
    [request] = waiting()
    assert said == {
        "id": request.id,
        "repo": str(tmp_path.resolve()),
        "plan": False,
        "prefilled": {"check": "make test"},
        "app": "sent",
    }
    assert cli.main(["new", "--repo", str(tmp_path), "--json", "y"]) == 0
    said = json.loads(capsys.readouterr().out)
    assert said["prefilled"] == {} and said["app"] == "started"


@pytest.mark.parametrize(
    "flags",
    [
        ["--setup", "x", "--no-setup"],
        ["--check", "x", "--no-check"],
        ["--mode", "fast"],
    ],
)
def test_new_refuses_flags_that_disagree(
    flags: list[str], tmp_path: Path, launched: Launched
) -> None:
    with pytest.raises(SystemExit) as stop:
        cli.main(["new", "--repo", str(tmp_path), *flags, "x"])
    assert stop.value.code == 2
    assert waiting() == []


@pytest.mark.parametrize(
    ("flags", "why"),
    [
        (["--check", "npm ci\nnpm test"], "build and test command must be one line"),
        (["--setup", "x" * 2001], "set up command is too long"),
    ],
)
def test_new_refuses_a_bad_command(
    flags: list[str],
    why: str,
    tmp_path: Path,
    launched: Launched,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["new", "--repo", str(tmp_path), *flags, "x"]) == 2
    assert why in capsys.readouterr().err
    assert launched.times == 0
    assert waiting() == []


def test_on_a_mac_an_open_app_is_brought_forward(
    tmp_path: Path, launched: Launched, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "app_command", lambda: ["open", "/Applications/Stepwise.app"])
    monkeypatch.setattr(cli, "is_open", lambda: True)
    monkeypatch.setattr(sys, "platform", "darwin")
    assert cli.main(["new", "--repo", str(tmp_path), "x"]) == 0
    assert launched.times == 1  # `open` of an app that is open only brings it forward
    monkeypatch.setattr(sys, "platform", "linux")
    assert cli.main(["new", "--repo", str(tmp_path), "y"]) == 0
    assert launched.times == 1


def test_start_app_detaches_and_never_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    def popen(command: list[str], **how: object) -> None:
        seen.update(command=command, **how)

    monkeypatch.setattr(cli.subprocess, "Popen", popen)
    cli.start_app()
    assert seen["stdin"] == seen["stdout"] == seen["stderr"] == cli.subprocess.DEVNULL
    if sys.platform != "win32":
        assert seen["start_new_session"] is True
    assert seen["command"] == [sys.executable, "-m", "stepwise_app", "open"]


def test_on_a_mac_the_bundle_is_opened(monkeypatch: pytest.MonkeyPatch) -> None:
    app = "/Applications/Stepwise.app/Contents/MacOS/stepwise-app"
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sys, "executable", app)
    assert cli.app_command() == ["open", "/Applications/Stepwise.app"]
