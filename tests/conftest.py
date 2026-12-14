"""Shared helpers. STEPWISE_APP can name a compiled app to test instead of the source."""

import asyncio
import os
import subprocess
import sys
import time
from collections.abc import AsyncGenerator, Callable, Generator
from contextlib import aclosing, asynccontextmanager
from pathlib import Path

import pytest
import uvicorn

from stepwise_app import logs
from stepwise_app.claude import ClaudeCode
from stepwise_app.engine import Work, new_task
from stepwise_app.events import Event
from stepwise_app.models import Repo
from stepwise_app.pasted import Pasted
from stepwise_app.safe_copy import open_repo
from stepwise_app.server import Service, make_app

FAKE = Path(__file__).with_name("fake_agent.py")


@pytest.fixture(autouse=True)
def fake_claude(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STEPWISE_CLAUDE", os.pathsep.join([sys.executable, str(FAKE)]))


@pytest.fixture(autouse=True)
def own_home(monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory) -> None:
    """Settings, logs and data of a test never land in the real data folder."""
    monkeypatch.setenv("STEPWISE_HOME", str(tmp_path_factory.mktemp("stepwise-home")))
    for name in ("STEPWISE_DEBUG", "STEPWISE_LOG_LEVEL"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def written() -> Generator[None]:
    """For tests that start the log file: stop it again afterwards."""
    yield
    logs.teardown()


def app_command() -> list[str]:
    compiled = os.environ.get("STEPWISE_APP")
    return [compiled] if compiled else [sys.executable, "-m", "stepwise_app"]


async def collect(events: AsyncGenerator[Event, None]) -> list[Event]:
    async with aclosing(events):
        return [event async for event in events]


def child_pid(text: str) -> int:
    """The child the text names, or 0."""
    _, found, rest = text.partition("child ")
    return int(rest.split()[0]) if found else 0


def is_alive(pid: int) -> bool:
    if sys.platform != "win32":
        ps = ["ps", "-p", str(pid), "-o", "stat="]
        found = subprocess.run(ps, capture_output=True, text=True)
        return found.stdout.strip() not in ("", "Z")  # a zombie has ended, only not been reaped
    found = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"], capture_output=True, text=True
    )
    return f'"{pid}"' in found.stdout


def gone(pid: int) -> bool:  # Windows needs a moment to finish ending a program
    end = time.monotonic() + 5
    while (alive := is_alive(pid)) and time.monotonic() < end:
        time.sleep(0.05)
    return not alive


CHECK = f'"{sys.executable}" -m pytest -q'


def run_git(folder: Path, *args: str) -> str:
    who = ["-c", "user.name=Test", "-c", "user.email=test@localhost"]
    done = subprocess.run(
        ["git", *who, *args], cwd=folder, check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A tiny repo with one passing test."""
    folder = tmp_path / "shop"
    folder.mkdir()
    (folder / "app.py").write_text("def greet():\n    return 'hi'\n", newline="\n")
    (folder / "test_app.py").write_text(
        "from app import greet\n\n\ndef test_greet():\n    assert greet() == 'hi'\n", newline="\n"
    )
    (folder / ".gitignore").write_text("__pycache__/\n.pytest_cache/\n")
    run_git(folder, "init", "-q", "-b", "main")
    run_git(folder, "add", "-A")
    run_git(folder, "commit", "-q", "-m", "First")
    return folder.resolve()


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    """A repo where payout.py uses what the plan of the pretend agent is about to make."""
    folder = tmp_path / "shop2"
    folder.mkdir()
    (folder / "payout.py").write_text(
        "def pay():\n    from check import can\n\n    if can(5):\n"
        "        return 'paid'\n    return 'no'\n",
        newline="\n",
    )
    (folder / "mail.py").write_text("# nothing here uses can\nTEXT = 'can'\n", newline="\n")
    (folder / "test_mail.py").write_text("def test_it():\n    import mail\n\n    assert mail\n")
    (folder / ".gitignore").write_text("__pycache__/\n.pytest_cache/\n")
    run_git(folder, "init", "-q", "-b", "main")
    run_git(folder, "add", "-A")
    run_git(folder, "commit", "-q", "-m", "First")
    return folder.resolve()


@asynccontextmanager
async def serving(home: Path) -> AsyncGenerator[Service]:
    """The app without its window."""
    service = Service(home, ClaudeCode())
    server = uvicorn.Server(uvicorn.Config(make_app(service), port=0, log_level="warning"))
    running = asyncio.create_task(server.serve())
    await until(lambda: server.started)
    service.port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield service
    finally:
        server.should_exit = True
        await running


def begin(
    service: Service, repo: Path, message: str, check: str = CHECK, plan: Pasted | None = None
) -> Work:
    info = open_repo(repo)
    task = new_task(service.home, info, Repo(path=str(repo), check=check), message, plan)
    work = service.add(service.make(task))
    work.save("new")
    work.kick()
    return work


async def until(true: Callable[[], object], seconds: float = 30) -> None:
    end = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < end, "it never happened"
        await asyncio.sleep(0.02)


def quiet(work: Work) -> bool:
    """Nothing is running for the task at all."""
    return all(lane.done() for lane in work._lanes.values())  # pyright: ignore[reportPrivateUsage]
