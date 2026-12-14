"""The app's state behind the local server: settings, the agent, the repos and their tasks."""

import asyncio
import contextlib
import json
import logging
import secrets
import time
from collections.abc import Awaitable, Callable, Generator
from pathlib import Path
from typing import Any

from stepwise_app import diagnostics, logs
from stepwise_app import settings as configuration
from stepwise_app.agent import AgentError
from stepwise_app.claude import ClaudeCode, Tuning, version_of
from stepwise_app.discover import Found, discover, look_at
from stepwise_app.engine import Refused, Work
from stepwise_app.programs import extra_folders
from stepwise_app.settings import BadSetting, Settings
from stepwise_app.store import Store
from stepwise_app.update import Fetch, Updates, fetch_json

log = logging.getLogger(__name__)

type Pick = Callable[[bool], Awaitable[str | None]]
"""Asks the person for a folder (True) or a program (False)."""
type Opener = Callable[[Path], None]
"""Shows a folder to the person."""


def folder_path(path: str) -> Path:
    folder = Path(path.strip('"'))
    if not folder.is_absolute():
        raise Refused("Give the whole path of the folder.")
    return folder


class Service:
    """Everything the window can ask for. Lives on one event loop."""

    def __init__(
        self,
        home: Path,
        agent: ClaudeCode,
        pick: Pick | None = None,
        *,
        opener: Opener = diagnostics.open_folder,
        fetch: Fetch = fetch_json,
    ) -> None:
        self.home = home
        self.agent = agent
        self.pick = pick
        self.opener = opener
        self.updates = Updates(fetch)
        self.token = secrets.token_urlsafe(32)
        logs.add_secret(self.token)
        self.settings = Settings(home)
        self.settings.subscribe(logs.apply)
        self.port = 0
        self.pages = 0
        self.announced: set[str] = set()
        """Task requests from the command line that the log has said so about."""
        self.last_page = time.monotonic()
        self._pages: set[asyncio.Event] = set()
        self.store = Store(home / "stepwise.db")
        self._works: dict[str, Work] = {}
        agent.chosen = self.store.setting("agent")
        agent.tune = self._tuning
        self._synced: str | None = None
        self._adopt()
        for folder in json.loads(self.store.setting("tools") or "[]"):
            self._also_search(Path(folder))

    def _adopt(self) -> None:
        """Choices made before there was a settings file are kept in it, once."""
        found: dict[str, Any] = {}
        if not self.settings.present("claude_path") and self.store.setting("agent"):
            found["claude_path"] = self.store.setting("agent")
            self._synced = found["claude_path"]
        if not self.settings.present("theme") and self.store.setting("theme") in ("dark", "light"):
            found["theme"] = self.store.setting("theme")
        if found:
            self.settings.update(found)

    def _tuning(self) -> Tuning:
        values = self.settings.current()
        return Tuning(values["model"], tuple(values["extra_args"]))

    async def apply_settings(self) -> dict[str, Any]:
        """Settings that other parts keep a copy of follow the file, also after a hand edit."""
        values = self.settings.current()
        wanted: str = values["claude_path"]
        if wanted != self._synced:
            self._synced = wanted
            if not wanted:
                if self.store.setting("agent"):
                    self.clear_agent()
            elif wanted != self.store.setting("agent"):
                try:
                    await self.use_agent(Path(wanted), remember=False)
                except Refused as error:
                    log.warning("claude_path in the settings file is not used: %s", error)
        return values

    def clear_agent(self) -> None:
        """No program chosen, so it is looked for again."""
        self.store.set("agent", "")
        self.agent.chosen, self.agent.unsure = "", False

    async def change_settings(self, partial: dict[str, Any]) -> dict[str, Any]:
        """Check all, use the program if one is named, then keep. A refusal changes nothing."""
        changes = configuration.check(partial)
        if "claude_path" in changes:
            program: str = changes["claude_path"]
            if program:
                try:
                    await self.use_agent(folder_path(program), remember=False)
                except Refused as error:
                    raise BadSetting(str(error)) from error
            else:
                self.clear_agent()
            self._synced = program
        return self.settings.update(changes)

    @staticmethod
    def _also_search(folder: Path) -> None:
        if folder not in extra_folders:
            extra_folders.append(folder)

    def add_tool(self, program: Path) -> None:
        self._also_search(program.parent)
        self.store.set("tools", json.dumps([str(folder) for folder in extra_folders]))

    async def look_for_agents(self) -> list[Found]:
        """Uses the only one, or the one used last, by itself."""
        chosen = self.store.setting("agent")
        agents = await asyncio.to_thread(discover, [chosen] if chosen else [])
        paths = [agent.path for agent in agents]
        if chosen not in paths:
            chosen = paths[0] if len(paths) == 1 else ""
        self.agent.chosen = chosen
        self.agent.unsure = len(paths) > 1 and not chosen
        return agents

    async def use_agent(self, program: Path, *, remember: bool = True) -> None:
        program = await asyncio.to_thread(program.expanduser)
        how = "In Terminal, `which claude` prints the right path: paste it here."
        if program.suffix == ".app" or await asyncio.to_thread(program.is_dir):
            raise Refused(f"That is an app or a folder, not the claude command. {how}")
        if not await asyncio.to_thread(program.is_file):
            raise Refused(f"There is no program at {program}. {how}")
        real = await asyncio.to_thread(program.resolve)
        for repo in self.store.repos():
            if real.is_relative_to(repo.path):
                raise Refused("A program inside a repo is not used as the agent.")
        if await asyncio.to_thread(look_at, program) is None:
            raise Refused(
                f"{program.name} did not answer `--version` as Claude Code does, "
                f"or it did not run. {how}"
            )
        self.store.set("agent", str(program))
        self.agent.chosen, self.agent.unsure = str(program), False
        if remember:
            self._synced = str(program)
            self.settings.update({"claude_path": str(program)})

    @property
    def origin(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def show(self) -> None:
        """Tell every open page that something changed."""
        for page in self._pages:
            page.set()

    @contextlib.contextmanager
    def following(self) -> Generator[asyncio.Event]:
        """An event that is set whenever something changes."""
        page = asyncio.Event()
        self._pages.add(page)
        try:
            yield page
        finally:
            self._pages.discard(page)

    def add(self, work: Work) -> Work:
        self._works[work.task.id] = work
        return work

    def work(self, id: str) -> Work:
        if id not in self._works:
            task = next((task for task in self.store.tasks() if task.id == id), None)
            if task is None:
                raise Refused("That task is not there any more.")
            self.add(self.make(task)).load()
        return self._works[id]

    def make(self, task: Any) -> Work:
        return Work(task, self.store, self.agent, lambda: f"{self.origin}/mcp", self.show)

    def work_with(self, token: str) -> Work | None:
        for work in self._works.values():
            if work.token and secrets.compare_digest(work.token.encode(), token.encode()):
                return work
        return None

    def draft(self, task: str, step: str) -> dict[str, Any] | None:
        kept = self.store.setting(f"draft {task} {step}")
        return json.loads(kept) if kept else None

    def forget_draft(self, task: str, step: str) -> None:
        """What was typed has been sent."""
        self.store.set(f"draft {task} {step}", "")

    async def delete(self, id: str) -> None:
        """Remove a task with its safe copy and branch, and nothing else."""
        work = self.work(id)
        copies = await asyncio.to_thread((self.home / "copies").resolve)
        if work.copy.folder.parent != copies:
            raise Refused("That safe copy is not where Stepwise keeps its own.")
        work.stop()
        await work.close()
        await asyncio.to_thread(work.copy.remove)
        self.store.delete(id)
        del self._works[id]
        self.show()

    async def about(self) -> dict[str, Any]:
        values = self.settings.current()
        path: str | None = None
        version: str | None = None
        try:
            program = self.agent.find()
            path = str(program)
            version = await asyncio.to_thread(version_of, program) or None
        except AgentError:
            pass
        return diagnostics.about(self.home, path, version, configuration.effective_debug(values))

    async def close(self) -> None:
        await asyncio.gather(*(work.close() for work in self._works.values()))
        self.store.close()
