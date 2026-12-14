"""The local server behind the window, and the agent's way to our tools.

Only this computer can reach it, only our own page may use it, and each side has its own secret:
the window's is made once per start, the agent's once per run.
"""

import asyncio
import contextlib
import json
import logging
import mimetypes
import secrets
import time
import traceback
from collections.abc import AsyncGenerator, Awaitable, Callable, Generator
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, FastAPI, Request, Response, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.websockets import WebSocketDisconnect

from stepwise_app import __version__, diagnostics, editor, logs, lsp, mcp, pasted, plan_edits
from stepwise_app import settings as configuration
from stepwise_app.agent import AgentError
from stepwise_app.claude import ClaudeCode, Tuning, version_of
from stepwise_app.detect import detect
from stepwise_app.discover import Found, discover, look_at
from stepwise_app.engine import Refused, Work, new_task, read_plan
from stepwise_app.git import GitError
from stepwise_app.lsp import NoServer
from stepwise_app.models import PullRequest, Repo
from stepwise_app.programs import extra_folders, missing_programs
from stepwise_app.safe_copy import Conflict, PathRefused, open_repo, read_text, safe_path
from stepwise_app.settings import BadSetting, Settings
from stepwise_app.store import Store
from stepwise_app.update import Fetch, Updates, fetch_json

# Windows can have other ideas about these, and the page would then refuse its own code.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")

WEB = Path(__file__).with_name("web")
log = logging.getLogger(__name__)

type Pick = Callable[[bool], Awaitable[str | None]]
"""Asks the person for a folder (True) or a program (False)."""
type Opener = Callable[[Path], None]
"""Shows a folder to the person."""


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
                    await self.use_agent(_folder(program), remember=False)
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
        real = await asyncio.to_thread(program.resolve)
        for repo in self.store.repos():
            if real.is_relative_to(repo.path):
                raise Refused("A program inside a repo is not used as the agent.")
        if await asyncio.to_thread(look_at, program) is None:
            raise Refused("That program is not Claude Code, or it does not run.")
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


class Guard:
    """Refuses what did not come from our own page or our own agent."""

    def __init__(self, app: ASGIApp, service: Service) -> None:
        self._app = app
        self._service = service

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket") and not self._allowed(scope):
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            else:
                await JSONResponse({"error": "Refused"}, 403)(scope, receive, send)
            return
        await self._app(scope, receive, send)

    def _allowed(self, scope: Scope) -> bool:
        headers = Headers(scope=scope)
        origin = headers.get("origin")
        path: str = scope["path"]
        if headers.getlist("host") != [f"127.0.0.1:{self._service.port}"]:
            return False  # another name for this computer: a page elsewhere may be behind it
        if path == "/mcp":
            return origin is None  # programs send none, web pages always do
        if origin not in (None, self._service.origin):
            return False
        if scope["type"] == "websocket":
            return origin is not None  # its secret comes as the first message
        if path.startswith("/api/"):
            given = headers.get("authorization", "")
            return secrets.compare_digest(given.encode(), f"Bearer {self._service.token}".encode())
        return True


def _of(request: Request) -> Service:
    return request.app.state.service


async def _service(request: Request) -> Service:  # async keeps it on the loop, as the store needs
    return _of(request)


type It = Annotated[Service, Depends(_service)]


async def _work(id: str, it: It) -> Work:
    return it.work(id)


type On = Annotated[Work, Depends(_work)]
type Words = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50_000)
]
type CommandLine = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=2000, pattern=r"^[^\x00-\x1f\x7f]*$")
]


class FolderBody(BaseModel):
    path: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class CommandsBody(BaseModel):
    setup: CommandLine = ""
    check: CommandLine = ""


class RepoBody(CommandsBody, FolderBody):
    pass


class TaskBody(FolderBody):
    message: Words
    plan: bool = False
    """The message is a full plan."""


class TextBody(BaseModel):
    text: Words


class NoteBody(BaseModel):
    text: str = Field("", max_length=5000)


class SeenBody(BaseModel):
    seen: str | None
    new: str


class EditBody(BaseModel):
    edits: dict[str, SeenBody]

    def pairs(self) -> dict[str, tuple[str | None, str]]:
        return {path: (edit.seen, edit.new) for path, edit in self.edits.items()}


class DraftBody(EditBody):
    revision: int


class OwnBody(EditBody):
    title: Words
    note: str = Field("", max_length=5000)


class MessageBody(TextBody):
    step: str = ""


class OthersBody(BaseModel):
    others: Literal["with", "unlink"] = "with"


class AddBody(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    note: str = Field("", max_length=2000)
    path: str = Field("", max_length=400)
    needs: list[str] = []


class IdsBody(BaseModel):
    ids: list[str]


class FormatBody(BaseModel):
    path: str
    text: str


class ToolBody(FolderBody):
    name: str


class AcceptBody(EditBody):
    revision: int
    edits: dict[str, SeenBody] = {}


class ThemeBody(BaseModel):
    theme: Literal["dark", "light"]


class SettingsBody(BaseModel):
    values: dict[str, Any]


class OpenBody(BaseModel):
    which: Literal["logs", "data", "diagnostics"]


class DiagnosticsBody(BaseModel):
    include_tasks: bool = False


Line = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=200, pattern=r"^[^\x00-\x1f\x7f]*$")
]


class PullBody(BaseModel):
    title: Annotated[Line, StringConstraints(min_length=1)]
    body: str = Field("", max_length=20_000, pattern=r"^[^\x00]*$")
    branch: Annotated[Line, StringConstraints(min_length=1)]
    remote: Line
    base: Line


class PushBody(BaseModel):
    commit: str
    url: str


class ReviewCommandBody(BaseModel):
    commit: str


class AutoBody(BaseModel):
    auto: bool


class ApplyBody(BaseModel):
    anyway: bool = False


api = APIRouter(prefix="/api")


def _folder(path: str) -> Path:
    folder = Path(path.strip('"'))
    if not folder.is_absolute():
        raise Refused("Give the whole path of the folder.")
    return folder


@api.get("/home")
async def home(it: It) -> dict[str, Any]:
    tasks = [
        {
            "id": task.id,
            "title": task.title,
            "repo": task.repo,
            "created": task.created,
            "steps": len(task.code()),
            "done": sum(step.status == "done" for step in task.code()),
        }
        for task in it.store.tasks()
    ]
    repos = [repo.model_dump() for repo in it.store.repos()]
    return {"tasks": tasks, "repos": repos, "can_pick": it.pick is not None}


@api.get("/agent")
async def agent_found(it: It) -> dict[str, Any]:
    """The agents on this computer, looked for anew each time, and what is wrong if anything."""
    agents = await it.look_for_agents()
    return {
        "agents": [asdict(agent) for agent in agents],
        "used": it.agent.chosen,
        "problem": await it.agent.problem(),
        "can_pick": it.pick is not None,
    }


@api.post("/agent/use")
async def agent_use(it: It, body: FolderBody) -> None:
    await it.use_agent(_folder(body.path))


@api.post("/pick")
async def pick_folder(it: It) -> dict[str, str | None]:
    return {"path": await it.pick(True) if it.pick is not None else None}


@api.post("/pick/file")
async def pick_file(it: It) -> dict[str, str | None]:
    return {"path": await it.pick(False) if it.pick is not None else None}


@api.post("/tool")
async def tool(it: It, body: ToolBody) -> None:
    """The person says where a program of their check command is."""
    program = _folder(body.path)
    if not program.is_file() or program.stem.lower() != Path(body.name).stem.lower():
        raise Refused(f"Choose the program {body.name}.")
    it.add_tool(program)


@api.post("/repo/open")
async def repo_open(it: It, body: FolderBody) -> dict[str, Any]:
    info = await asyncio.to_thread(open_repo, _folder(body.path))
    known = next((repo for repo in it.store.repos() if repo.path == str(info.root)), None)
    setup, check = (
        (known.setup, known.check) if known else await asyncio.to_thread(detect, info.root)
    )
    return {
        "path": str(info.root),
        "dirty": info.dirty,
        "confirmed": known is not None,
        "setup": setup,
        "check": check,
        "missing": _missing(setup, check, info.root),
    }


def _missing(setup: str, check: str, root: Path) -> list[str]:
    both = missing_programs(setup, root) + missing_programs(check, root)
    return list(dict.fromkeys(both))


@api.post("/repo/missing")
async def repo_missing(body: RepoBody) -> dict[str, list[str]]:
    return {"missing": _missing(body.setup, body.check, _folder(body.path))}


@api.post("/repo/confirm")
async def repo_confirm(it: It, body: RepoBody) -> dict[str, str]:
    info = await asyncio.to_thread(open_repo, _folder(body.path))
    it.store.save_repo(
        Repo(path=str(info.root), setup=body.setup, check=body.check, opened=time.time())
    )
    return {"path": str(info.root)}


@api.post("/tasks")
async def task_new(it: It, body: TaskBody) -> dict[str, str]:
    info = await asyncio.to_thread(open_repo, _folder(body.path))
    repo = next((repo for repo in it.store.repos() if repo.path == str(info.root)), None)
    if repo is None:
        raise Refused("Confirm how this repo is checked first.")
    repo.opened = time.time()
    it.store.save_repo(repo)
    plan = read_plan(body.message) if body.plan else None
    work = it.add(it.make(new_task(it.home, info, repo, body.message, plan)))
    work.save("new", message=body.message, base=info.head)
    work.kick()
    return {"id": work.task.id}


@api.post("/plan")
async def plan_read(body: TextBody) -> dict[str, Any]:
    """What a text would become as a plan. Nothing is kept."""
    plan = await asyncio.to_thread(pasted.read, body.text)
    return {**asdict(plan), "is_plan": plan.is_plan}


@api.post("/tasks/{id}/paste")
async def task_paste(on: On, body: TextBody) -> None:
    on.paste(body.text)


@api.post("/tasks/{id}/message")
async def task_message(on: On, body: MessageBody) -> None:
    on.message(body.text, body.step)


@api.post("/tasks/{id}/start")
async def task_start(on: On) -> None:
    on.start()


@api.post("/tasks/{id}/stop")
async def task_stop(on: On) -> None:
    on.stop()


@api.post("/tasks/{id}/resume")
async def task_resume(on: On) -> None:
    on.resume()


@api.post("/tasks/{id}/auto")
async def task_auto(on: On, body: AutoBody) -> None:
    on.set_auto(body.auto)


@api.post("/tasks/{id}/commands")
async def task_commands(it: It, on: On, body: CommandsBody) -> None:
    on.set_commands(body.setup, body.check)
    it.store.save_repo(
        Repo(path=on.task.repo, setup=body.setup, check=body.check, opened=time.time())
    )


@api.post("/tasks/{id}/apply")
async def task_apply(on: On, body: ApplyBody) -> dict[str, list[str]]:
    return {"paths": await on.apply(body.anyway)}


@api.get("/tasks/{id}/pr")
async def pr_look(it: It, on: On, remote: str = "", base: str = "") -> dict[str, Any]:
    values = it.settings.current()
    return await on.pr_view(remote, base, (values["pull_remote"], values["pull_base"]))


@api.post("/tasks/{id}/pr")
async def pr_make(on: On, body: PullBody) -> None:
    await on.make_pr(PullRequest(**body.model_dump()))


@api.post("/tasks/{id}/pr/push")
async def pr_push(on: On, body: PushBody) -> None:
    await on.push_pr(body.commit, body.url)


@api.post("/tasks/{id}/pr/review-command")
async def pr_review_command(it: It, on: On, body: ReviewCommandBody) -> dict[str, Any]:
    """The person's own review command (the setting `review_command`), only when pressed."""
    values = it.settings.current()
    return await on.run_review_command(
        body.commit, values["review_command"], float(values["review_timeout"])
    )


@api.post("/tasks/{id}/pr/review")
async def pr_review(on: On, body: TextBody) -> dict[str, str]:
    return {"step": await on.review(body.text)}


@api.get("/tasks/{id}/steps/{step}")
async def step_details(it: It, on: On, step: str) -> dict[str, Any]:
    return {**on.details(step), "draft": it.draft(on.task.id, step)}


@api.get("/tasks/{id}/steps/{step}/draft")
async def draft(it: It, on: On, step: str) -> dict[str, Any]:
    return it.draft(on.task.id, step) or {"revision": 0, "edits": {}}


@api.post("/tasks/{id}/steps/{step}/draft")
async def draft_keep(it: It, on: On, step: str, body: DraftBody) -> None:
    """What the person is typing, kept until they send it."""
    kept = body.model_dump_json() if body.edits else ""
    it.store.set(f"draft {on.task.id} {step}", kept)


@api.post("/tasks/{id}/steps/{step}/answer")
async def step_answer(on: On, step: str, body: TextBody) -> None:
    on.answer(step, body.text)


@api.post("/tasks/{id}/steps/{step}/accept")
async def step_accept(it: It, on: On, step: str, body: AcceptBody) -> None:
    on.accept(step, body.revision, body.pairs())
    it.forget_draft(on.task.id, step)


@api.post("/tasks/{id}/steps/{step}/reject")
async def step_reject(it: It, on: On, step: str, body: TextBody) -> None:
    on.reject(step, body.text)
    it.forget_draft(on.task.id, step)


@api.post("/tasks/{id}/steps/{step}/edit")
async def step_edit(it: It, on: On, step: str, body: EditBody) -> None:
    await on.edit(step, body.pairs())
    it.forget_draft(on.task.id, step)


@api.post("/tasks/{id}/steps/{step}/reopen")
async def step_reopen(it: It, on: On, step: str, body: TextBody) -> None:
    await on.reopen(step, body.text)
    it.forget_draft(on.task.id, step)


@api.post("/tasks/{id}/steps/{step}/change")
async def step_change(on: On, step: str, body: TextBody) -> None:
    await on.change_answer(step, body.text)


@api.post("/tasks/{id}/steps/{step}/undo")
async def step_undo(on: On, step: str) -> None:
    await on.undo_accept(step)


@api.post("/tasks/{id}/accept_all")
async def accept_all(on: On, body: IdsBody) -> None:
    on.accept_all(body.ids)


@api.post("/tasks/{id}/accept_rest")
async def accept_rest(on: On) -> None:
    on.accept_rest()


@api.post("/tasks/{id}/own")
async def own(on: On, body: OwnBody) -> dict[str, str]:
    return {"id": await on.propose_own(body.title, body.note, body.pairs())}


@api.post("/tasks/{id}/outside/keep")
async def outside_keep(on: On) -> None:
    await on.keep_outside()


@api.post("/tasks/{id}/outside/drop")
async def outside_drop(on: On) -> None:
    await on.drop_outside()


@api.get("/tasks/{id}/whole")
async def whole(on: On) -> dict[str, Any]:
    files = await asyncio.to_thread(on.whole)
    return {"files": [file.model_dump() for file in files]}


@api.get("/tasks/{id}/files")
async def files(on: On) -> dict[str, list[str]]:
    return {"files": await asyncio.to_thread(on.copy.files)}


@api.get("/tasks/{id}/file")
async def file(on: On, path: str) -> dict[str, str | None]:
    return {"text": read_text(safe_path(on.copy.folder, path))}


@api.get("/tasks/{id}/library")
async def library(on: On, uri: str) -> dict[str, str]:
    return {"text": await asyncio.to_thread(editor.library_text, uri)}


@api.get("/tasks/{id}/words")
async def words(on: On, path: str) -> dict[str, list[str]]:
    return {"words": await asyncio.to_thread(editor.words, on.copy, path)}


@api.post("/tasks/{id}/format")
async def format_text(on: On, body: FormatBody) -> dict[str, str]:
    return {"text": await asyncio.to_thread(editor.formatted, on.copy, body.path, body.text)}


@api.post("/tasks/{id}/plan/add")
async def plan_add(on: On, body: AddBody) -> None:
    on.edit_plan(
        "plan_add",
        lambda: plan_edits.add(on.task, body.title, body.note, body.path, body.needs),
        f"they added the step {body.title!r} ({body.path}): {body.note}",
    )


@api.post("/tasks/{id}/plan/undo")
async def plan_undo(on: On) -> None:
    on.edit_plan("plan_undo", lambda: plan_edits.undo(on.task), "they took back their last edit.")


@api.post("/tasks/{id}/plan/{step}/remove")
async def plan_remove(on: On, step: str, body: OthersBody) -> None:
    on.edit_plan(
        "plan_remove",
        lambda: plan_edits.remove(on.task, step, body.others),
        f"they took out {step}"
        + (" and the steps that need it." if body.others == "with" else "."),
    )


@api.post("/tasks/{id}/plan/{step}/later")
async def plan_later(on: On, step: str, body: OthersBody) -> None:
    on.edit_plan(
        "plan_later",
        lambda: plan_edits.put_off(on.task, step, body.others),
        f"they moved {step} to later"
        + (" with the steps that need it." if body.others == "with" else "."),
    )


@api.post("/tasks/{id}/plan/{step}/back")
async def plan_back(on: On, step: str) -> None:
    on.edit_plan(
        "plan_back", lambda: plan_edits.bring_back(on.task, step), f"they brought back {step}."
    )


@api.post("/tasks/{id}/redo/accept")
async def redo_accept(on: On) -> None:
    on.accept_redo()


@api.post("/tasks/{id}/redo/undo")
async def redo_undo(on: On) -> None:
    await on.undo_redo()


@api.post("/tasks/{id}/redo/keep")
async def redo_keep(on: On) -> None:
    on.keep_redo()


@api.post("/tasks/{id}/delete")
async def task_delete(it: It, id: str) -> None:
    await it.delete(id)


@api.post("/theme")
async def theme(it: It, body: ThemeBody) -> None:
    it.store.set("theme", body.theme)
    it.settings.update({"theme": body.theme})


def _shown(it: Service, values: dict[str, Any]) -> dict[str, Any]:
    return {
        "values": values,
        "defaults": configuration.DEFAULTS,
        "file": str(it.settings.file),
        "restart": configuration.RESTART,
    }


@api.get("/settings")
async def settings_look(it: It) -> dict[str, Any]:
    return _shown(it, await it.apply_settings())


@api.post("/settings")
async def settings_change(it: It, body: SettingsBody) -> dict[str, Any]:
    return _shown(it, await it.change_settings(body.values))


@api.get("/logs")
async def logs_look(it: It, lines: int = 500, level: str = "INFO") -> dict[str, Any]:
    level = level.strip().upper()
    if level not in configuration.LEVELS:
        raise BadSetting(f"level must be one of {', '.join(configuration.LEVELS)}.")
    found = await asyncio.to_thread(logs.read, it.home, min(max(lines, 1), 5000), level)
    return {"file": str(it.home / "logs" / logs.NAME), "lines": found}


@api.post("/open")
async def open_folder(it: It, body: OpenBody) -> None:
    folder = it.home / {"logs": "logs", "data": "", "diagnostics": "diagnostics"}[body.which]
    try:
        await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(it.opener, folder)
    except OSError as error:
        raise BadSetting(f"Could not open {folder}: {error}") from error


@api.get("/about")
async def about(it: It) -> dict[str, Any]:
    return await it.about()


@api.post("/diagnostics")
async def diagnostics_make(it: It, body: DiagnosticsBody) -> dict[str, str]:
    about_info = await it.about()
    tasks = it.store.tasks()  # on this loop, as the store needs
    events = {t.id: it.store.events(t.id) for t in tasks} if body.include_tasks else None
    report = diagnostics.tasks_report(tasks, events)
    made = await asyncio.to_thread(
        diagnostics.bundle, it.home, it.settings.file, about_info, report
    )
    return {"path": str(made)}


@api.get("/update")
async def update_look(it: It) -> dict[str, Any]:
    """Only the Check for updates button asks: Stepwise never looks by itself."""
    values = it.settings.current()
    return await asyncio.to_thread(it.updates.check, __version__, values["update_repo"])


@api.post("/tasks/{id}/steps/{step}/keep")
async def step_keep(on: On, step: str) -> None:
    on.keep(step)


@api.post("/tasks/{id}/steps/{step}/allow")
async def step_allow(on: On, step: str) -> None:
    on.allow(step)


@api.post("/tasks/{id}/steps/{step}/decline")
async def step_decline(on: On, step: str, body: NoteBody) -> None:
    on.decline(step, body.text)


async def _hello(socket: WebSocket, it: Service) -> tuple[Work | None, str] | None:
    """The first message names the secret and what it is about. None when it was refused."""
    await socket.accept()
    try:
        match json.loads(await asyncio.wait_for(socket.receive_text(), 10)):
            case {"token": str(token), "task": str() | None as task, **rest} if (
                secrets.compare_digest(token.encode(), it.token.encode())
            ):
                path = rest.get("path")
                return it.work(task) if task else None, path if isinstance(path, str) else ""
            case _:
                await socket.close(1008)
    except (ValueError, TimeoutError, WebSocketDisconnect):
        with contextlib.suppress(RuntimeError):
            await socket.close(1008)
    except Refused as error:
        await socket.send_json({"gone": str(error)})
        await socket.close(1000)
    return None


@api.websocket("/live")
async def live(socket: WebSocket) -> None:
    """Every change of one task, as it happens."""
    it: Service = socket.app.state.service
    hello = await _hello(socket, it)
    if hello is None:
        return
    work, _ = hello
    it.pages += 1
    sending = asyncio.create_task(_send(socket, it, work))
    try:
        while True:
            await socket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        it.pages -= 1
        it.last_page = time.monotonic()
        sending.cancel()


@api.websocket("/edit")
async def edit(socket: WebSocket) -> None:
    """Between an open editor and a language server, which ends with the editor."""
    it: Service = socket.app.state.service
    hello = await _hello(socket, it)
    if hello is None:
        return
    work, path = hello
    if work is None or not work.copy.exists():
        await socket.close(1008)
        return
    language = lsp.language_of(path)
    bridge = editor.Bridge(work.copy.folder, socket.send_json)
    try:
        await bridge.start(language)
        root = editor.canonical(work.copy.folder.as_uri())
        await socket.send_json({"root": root, "language": language})
        reading = asyncio.create_task(bridge.from_server())
        try:
            while not reading.done():
                await bridge.from_window(json.loads(await socket.receive_text()))
        finally:
            reading.cancel()
        await socket.close(1000)
    except NoServer as error:
        with contextlib.suppress(RuntimeError, WebSocketDisconnect):
            await socket.send_json({"none": str(error)})
            await socket.close(1000)
    except (WebSocketDisconnect, RuntimeError, ValueError):
        pass
    finally:
        await bridge.close()


async def _send(socket: WebSocket, it: Service, work: Work | None) -> None:
    if work is None:
        return
    with it.following() as changed, contextlib.suppress(WebSocketDisconnect, RuntimeError):
        while True:
            changed.clear()
            await socket.send_json({"task": work.view(), "output": work.output[-8000:]})
            await asyncio.sleep(0.1)  # a chatty command must not flood the page
            await changed.wait()


async def agent_mcp(request: Request) -> Response:
    """The agent's tools. Its secret works only while that run lasts."""
    given = request.headers.get("authorization", "").removeprefix("Bearer ")
    it = _of(request)
    if it.work_with(given) is None:
        return JSONResponse({"error": "Refused"}, 401)
    try:
        asked: Any = await request.json()
    except (ValueError, RecursionError):
        return JSONResponse({"error": "Not JSON"}, 400)
    # Again, as an edit can have ended the run while the rest of the request came in.
    work = it.work_with(given)
    if work is None:
        return JSONResponse({"error": "Refused"}, 401)
    answer = await mcp.answer(asked, work.tools.all())
    return Response(status_code=202) if answer is None else JSONResponse(answer)


def _theme(it: Service) -> str:
    """What the page's first paint uses; empty follows the computer."""
    chosen: str = it.settings.current()["theme"]
    return "" if chosen == "system" else chosen


async def index(request: Request) -> Response:
    nonce = secrets.token_urlsafe(16)
    try:
        page = (WEB / "index.html").read_text("utf-8")
    except OSError:
        return HTMLResponse("The window was not built. Run `uv run scripts/build.py --ui`.", 500)
    response = HTMLResponse(
        page.replace("__NONCE__", nonce).replace("__THEME__", _theme(_of(request)))
    )
    port = _of(request).port
    response.headers["Content-Security-Policy"] = "; ".join(
        (
            "default-src 'none'",
            "script-src 'self'",
            # The code editor adds its own style sheets and marks them with the nonce.
            f"style-src 'self' 'nonce-{nonce}'",
            "img-src 'self' data:",
            "font-src 'self'",
            f"connect-src 'self' ws://127.0.0.1:{port}",
            "base-uri 'none'",
            "form-action 'none'",
            "frame-ancestors 'none'",
        )
    )
    return response


def _failed(status: int, level: int) -> Callable[[Request, Exception], Awaitable[Response]]:
    async def respond(request: Request, error: Exception) -> Response:
        log.log(
            level, "%s %s: %s: %s", request.method, request.url.path, type(error).__name__, error
        )
        return _error(request, error, status)

    return respond


def _error(request: Request, error: BaseException, status: int) -> Response:
    body: dict[str, Any] = {"error": str(error)}
    if configuration.effective_debug(_of(request).settings.current()):
        body["detail"] = "".join(traceback.format_exception(error))
    return JSONResponse(body, status)


async def _invalid(request: Request, error: Exception) -> Response:
    assert isinstance(error, RequestValidationError)
    message = "; ".join(p["msg"] for p in error.errors())
    log.info("%s %s: refused: %s", request.method, request.url.path, message)
    response = JSONResponse({"error": message}, 422)
    return response


async def _watch_settings(service: Service) -> None:
    """A hand edit of the settings file counts within seconds, even when nobody asks."""
    while True:
        await asyncio.sleep(2)
        try:
            await service.apply_settings()
        except Exception:
            log.exception("could not apply the settings")


def make_app(service: Service) -> FastAPI:
    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
        logs.watch(asyncio.get_running_loop())
        with contextlib.suppress(Exception):
            await service.apply_settings()
        watching = asyncio.create_task(_watch_settings(service))
        yield
        watching.cancel()
        log.info("the local server is stopping")
        await service.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.service = service
    app.include_router(api)
    app.add_route("/mcp", agent_mcp, methods=["POST"])
    app.add_route("/", index, methods=["GET"])
    if (WEB / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=WEB / "assets"))
    app.add_exception_handler(RequestValidationError, _invalid)
    for kind in (GitError, PathRefused, Conflict, BadSetting):
        app.add_exception_handler(kind, _failed(400, logging.WARNING))
    app.add_exception_handler(Refused, _failed(409, logging.INFO))

    @app.middleware("http")
    async def headers(  # pyright: ignore[reportUnusedFunction]
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        try:
            response = await call_next(request)
        except Exception as error:
            log.exception("%s %s failed", request.method, request.url.path)
            response = _error(request, error, 500)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        return response

    app.add_middleware(Guard, service=service)
    return app
