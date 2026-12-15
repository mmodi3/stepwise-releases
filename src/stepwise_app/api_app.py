"""Routes about the app itself: the agent, repos, settings, logs, diagnostics and updates."""

import asyncio
import logging
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from fastapi import APIRouter

from stepwise_app import __version__, diagnostics, inbox, logs
from stepwise_app import settings as configuration
from stepwise_app.api_common import (
    DiagnosticsBody,
    FolderBody,
    It,
    OpenBody,
    RepoBody,
    SettingsBody,
    ThemeBody,
    ToolBody,
)
from stepwise_app.detect import detect
from stepwise_app.engine import Refused
from stepwise_app.models import Repo
from stepwise_app.programs import missing_programs
from stepwise_app.safe_copy import open_repo
from stepwise_app.service import Service, folder_path
from stepwise_app.settings import BadSetting

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api")


@router.get("/home")
async def home(it: It) -> dict[str, Any]:
    tasks = [
        {
            "id": task.id,
            "title": task.title,
            "repo": task.repo,
            "created": task.created,
            "steps": len(task.code()),
            "done": sum(step.status == "done" for step in task.code()),
            "waiting": len(task.waiting()),
            "line": [step.status for step in task.code()],
            "applied": bool(task.applied) and task.applied == task.head,
        }
        for task in it.store.tasks()
    ]
    repos = [repo.model_dump() for repo in it.store.repos()]
    return {"tasks": tasks, "repos": repos, "can_pick": it.pick is not None}


@router.get("/agent")
async def agent_found(it: It) -> dict[str, Any]:
    """The agents on this computer, looked for anew each time, and what is wrong if anything."""
    agents = await it.look_for_agents()
    return {
        "agents": [asdict(agent) for agent in agents],
        "used": it.agent.chosen,
        "problem": await it.agent.problem(),
        "can_pick": it.pick is not None,
    }


@router.post("/agent/use")
async def agent_use(it: It, body: FolderBody) -> None:
    await it.use_agent(folder_path(body.path))


@router.post("/pick")
async def pick_folder(it: It) -> dict[str, str | None]:
    return {"path": await it.pick(True) if it.pick is not None else None}


@router.post("/pick/file")
async def pick_file(it: It) -> dict[str, str | None]:
    return {"path": await it.pick(False) if it.pick is not None else None}


@router.post("/tool")
async def tool(it: It, body: ToolBody) -> None:
    """The person says where a program of their check command is."""
    program = folder_path(body.path)
    if not program.is_file() or program.stem.lower() != Path(body.name).stem.lower():
        raise Refused(f"Choose the program {body.name}.")
    it.add_tool(program)


@router.post("/repo/open")
async def repo_open(it: It, body: FolderBody) -> dict[str, Any]:
    info = await asyncio.to_thread(open_repo, folder_path(body.path))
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


@router.post("/repo/missing")
async def repo_missing(body: RepoBody) -> dict[str, list[str]]:
    return {"missing": _missing(body.setup, body.check, folder_path(body.path))}


@router.post("/repo/confirm")
async def repo_confirm(it: It, body: RepoBody) -> dict[str, str]:
    info = await asyncio.to_thread(open_repo, folder_path(body.path))
    it.store.save_repo(
        Repo(path=str(info.root), setup=body.setup, check=body.check, opened=time.time())
    )
    return {"path": str(info.root)}


@router.post("/theme")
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


@router.get("/settings")
async def settings_look(it: It) -> dict[str, Any]:
    return _shown(it, await it.apply_settings())


@router.post("/settings")
async def settings_change(it: It, body: SettingsBody) -> dict[str, Any]:
    return _shown(it, await it.change_settings(body.values))


@router.get("/logs")
async def logs_look(it: It, lines: int = 500, level: str = "INFO") -> dict[str, Any]:
    level = level.strip().upper()
    if level not in configuration.LEVELS:
        raise BadSetting(f"level must be one of {', '.join(configuration.LEVELS)}.")
    found = await asyncio.to_thread(logs.read, it.home, min(max(lines, 1), 5000), level)
    return {"file": str(it.home / "logs" / logs.NAME), "lines": found}


@router.post("/open")
async def open_folder(it: It, body: OpenBody) -> None:
    folder = it.home / {"logs": "logs", "data": "", "diagnostics": "diagnostics"}[body.which]
    try:
        await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(it.opener, folder)
    except OSError as error:
        raise BadSetting(f"Could not open {folder}: {error}") from error


@router.get("/about")
async def about(it: It) -> dict[str, Any]:
    return await it.about()


@router.post("/diagnostics")
async def diagnostics_make(it: It, body: DiagnosticsBody) -> dict[str, str]:
    about_info = await it.about()
    tasks = it.store.tasks()  # on this loop, as the store needs
    events = {t.id: it.store.events(t.id) for t in tasks} if body.include_tasks else None
    report = diagnostics.tasks_report(tasks, events)
    made = await asyncio.to_thread(
        diagnostics.bundle, it.home, it.settings.file, about_info, report
    )
    return {"path": str(made)}


@router.get("/update")
async def update_look(it: It) -> dict[str, Any]:
    """Only the Check for updates button asks: Stepwise never looks by itself."""
    values = it.settings.current()
    return await asyncio.to_thread(it.updates.check, __version__, values["update_repo"])


@router.get("/inbox")
async def inbox_look(it: It) -> dict[str, Any] | None:
    """The oldest task request from the command line, or null. It only fills in the form: the
    task, and the commands and mode when the request says them (null when it does not), and the
    id of the newest request waiting, so that the window knows when another one came."""
    found = await asyncio.to_thread(inbox.peek, it.home)
    if found is None:
        return None
    ids = await asyncio.to_thread(inbox.waiting, it.home)
    if found.id not in it.announced:
        it.announced.add(found.id)
        log.info("task request received for %s", found.path.encode("unicode_escape").decode())
    return {
        "id": found.id,
        "path": found.path,
        "message": found.message,
        "plan": found.plan,
        "setup": found.setup,
        "check": found.check,
        "mode": found.mode,
        "newest": ids[-1] if ids else found.id,
    }


@router.post("/inbox/{id}/done")
async def inbox_done(it: It, id: str) -> None:
    """The person started the task or dismissed it."""
    if not await asyncio.to_thread(inbox.remove, it.home, id):
        raise Refused("That task request is not waiting any more.")
    it.announced.discard(id)
