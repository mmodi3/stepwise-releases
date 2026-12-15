"""Routes about one task: its plan, its steps, the safe copy, and the pull request."""

import asyncio
import time
from dataclasses import asdict
from typing import Any

from fastapi import APIRouter

from stepwise_app import editor, pasted, plan_edits
from stepwise_app.api_common import (
    AcceptBody,
    AddBody,
    ApplyBody,
    AutoBody,
    CommandsBody,
    DraftBody,
    EditBody,
    FormatBody,
    IdsBody,
    It,
    MessageBody,
    NoteBody,
    On,
    OthersBody,
    OwnBody,
    PullBody,
    PushBody,
    ReviewCommandBody,
    TaskBody,
    TextBody,
)
from stepwise_app.engine import Refused, new_task, read_plan
from stepwise_app.models import PullRequest, Repo
from stepwise_app.safe_copy import open_repo, read_text, safe_path
from stepwise_app.service import folder_path

router = APIRouter(prefix="/api")


@router.post("/tasks")
async def task_new(it: It, body: TaskBody) -> dict[str, str]:
    info = await asyncio.to_thread(open_repo, folder_path(body.path))
    repo = next((repo for repo in it.store.repos() if repo.path == str(info.root)), None)
    if repo is None:
        raise Refused("Confirm how this repo is checked first.")
    repo.opened = time.time()
    it.store.save_repo(repo)
    plan = read_plan(body.message) if body.plan else None
    work = it.add(it.make(new_task(it.home, info, repo, body.message, plan)))
    work.save("new", message=body.message, base=info.head)
    if body.auto:
        work.set_auto(True)
    work.kick()
    return {"id": work.task.id}


@router.post("/plan")
async def plan_read(body: TextBody) -> dict[str, Any]:
    """What a text would become as a plan. Nothing is kept."""
    plan = await asyncio.to_thread(pasted.read, body.text)
    return {**asdict(plan), "is_plan": plan.is_plan}


@router.post("/tasks/{id}/paste")
async def task_paste(on: On, body: TextBody) -> None:
    on.paste(body.text)


@router.post("/tasks/{id}/message")
async def task_message(on: On, body: MessageBody) -> None:
    on.message(body.text, body.step)


@router.post("/tasks/{id}/start")
async def task_start(on: On) -> None:
    on.start()


@router.post("/tasks/{id}/stop")
async def task_stop(on: On) -> None:
    on.stop()


@router.post("/tasks/{id}/resume")
async def task_resume(on: On) -> None:
    on.resume()


@router.post("/tasks/{id}/auto")
async def task_auto(on: On, body: AutoBody) -> None:
    on.set_auto(body.auto)


@router.post("/tasks/{id}/commands")
async def task_commands(it: It, on: On, body: CommandsBody) -> None:
    on.set_commands(body.setup, body.check)
    it.store.save_repo(
        Repo(path=on.task.repo, setup=body.setup, check=body.check, opened=time.time())
    )


@router.post("/tasks/{id}/apply")
async def task_apply(on: On, body: ApplyBody) -> dict[str, list[str]]:
    return {"paths": await on.apply(body.anyway)}


@router.get("/tasks/{id}/pr")
async def pr_look(it: It, on: On, remote: str = "", base: str = "") -> dict[str, Any]:
    values = it.settings.current()
    return await on.pr_view(remote, base, (values["pull_remote"], values["pull_base"]))


@router.post("/tasks/{id}/pr")
async def pr_make(on: On, body: PullBody) -> None:
    await on.make_pr(PullRequest(**body.model_dump()))


@router.post("/tasks/{id}/pr/push")
async def pr_push(on: On, body: PushBody) -> None:
    await on.push_pr(body.commit, body.url)


@router.post("/tasks/{id}/pr/review-command")
async def pr_review_command(it: It, on: On, body: ReviewCommandBody) -> dict[str, Any]:
    """The person's own review command (the setting `review_command`), only when pressed."""
    values = it.settings.current()
    return await on.run_review_command(
        body.commit, values["review_command"], float(values["review_timeout"])
    )


@router.post("/tasks/{id}/pr/review")
async def pr_review(on: On, body: TextBody) -> dict[str, str]:
    return {"step": await on.review(body.text)}


@router.get("/tasks/{id}/steps/{step}")
async def step_details(it: It, on: On, step: str) -> dict[str, Any]:
    return {**on.details(step), "draft": it.draft(on.task.id, step)}


@router.get("/tasks/{id}/steps/{step}/draft")
async def draft(it: It, on: On, step: str) -> dict[str, Any]:
    return it.draft(on.task.id, step) or {"revision": 0, "edits": {}}


@router.post("/tasks/{id}/steps/{step}/draft")
async def draft_keep(it: It, on: On, step: str, body: DraftBody) -> None:
    """What the person is typing, kept until they send it."""
    kept = body.model_dump_json() if body.edits else ""
    it.store.set(f"draft {on.task.id} {step}", kept)


@router.post("/tasks/{id}/steps/{step}/answer")
async def step_answer(on: On, step: str, body: TextBody) -> None:
    on.answer(step, body.text)


@router.post("/tasks/{id}/steps/{step}/accept")
async def step_accept(it: It, on: On, step: str, body: AcceptBody) -> None:
    on.accept(step, body.revision, body.pairs())
    it.forget_draft(on.task.id, step)


@router.post("/tasks/{id}/steps/{step}/reject")
async def step_reject(it: It, on: On, step: str, body: TextBody) -> None:
    on.reject(step, body.text)
    it.forget_draft(on.task.id, step)


@router.post("/tasks/{id}/steps/{step}/edit")
async def step_edit(it: It, on: On, step: str, body: EditBody) -> None:
    await on.edit(step, body.pairs())
    it.forget_draft(on.task.id, step)


@router.post("/tasks/{id}/steps/{step}/reopen")
async def step_reopen(it: It, on: On, step: str, body: TextBody) -> None:
    await on.reopen(step, body.text)
    it.forget_draft(on.task.id, step)


@router.post("/tasks/{id}/steps/{step}/change")
async def step_change(on: On, step: str, body: TextBody) -> None:
    await on.change_answer(step, body.text)


@router.post("/tasks/{id}/steps/{step}/undo")
async def step_undo(on: On, step: str) -> None:
    await on.undo_accept(step)


@router.post("/tasks/{id}/accept_all")
async def accept_all(on: On, body: IdsBody) -> None:
    on.accept_all(body.ids)


@router.post("/tasks/{id}/accept_rest")
async def accept_rest(on: On) -> None:
    on.accept_rest()


@router.post("/tasks/{id}/own")
async def own(on: On, body: OwnBody) -> dict[str, str]:
    return {"id": await on.propose_own(body.title, body.note, body.pairs())}


@router.post("/tasks/{id}/outside/keep")
async def outside_keep(on: On) -> None:
    await on.keep_outside()


@router.post("/tasks/{id}/outside/drop")
async def outside_drop(on: On) -> None:
    await on.drop_outside()


@router.get("/tasks/{id}/whole")
async def whole(on: On) -> dict[str, Any]:
    files = await asyncio.to_thread(on.whole)
    return {"files": [file.model_dump() for file in files]}


@router.get("/tasks/{id}/files")
async def files(on: On) -> dict[str, list[str]]:
    return {"files": await asyncio.to_thread(on.copy.files)}


@router.get("/tasks/{id}/file")
async def file(on: On, path: str) -> dict[str, str | None]:
    return {"text": read_text(safe_path(on.copy.folder, path))}


@router.get("/tasks/{id}/library")
async def library(on: On, uri: str) -> dict[str, str]:
    return {"text": await asyncio.to_thread(editor.library_text, uri)}


@router.get("/tasks/{id}/words")
async def words(on: On, path: str) -> dict[str, list[str]]:
    return {"words": await asyncio.to_thread(editor.words, on.copy, path)}


@router.post("/tasks/{id}/format")
async def format_text(on: On, body: FormatBody) -> dict[str, str]:
    return {"text": await asyncio.to_thread(editor.formatted, on.copy, body.path, body.text)}


@router.post("/tasks/{id}/plan/add")
async def plan_add(on: On, body: AddBody) -> None:
    on.edit_plan(
        "plan_add",
        lambda: plan_edits.add(on.task, body.title, body.note, body.path, body.needs),
        f"they added the step {body.title!r} ({body.path}): {body.note}",
    )


@router.post("/tasks/{id}/plan/undo")
async def plan_undo(on: On) -> None:
    on.edit_plan("plan_undo", lambda: plan_edits.undo(on.task), "they took back their last edit.")


@router.post("/tasks/{id}/plan/{step}/remove")
async def plan_remove(on: On, step: str, body: OthersBody) -> None:
    on.edit_plan(
        "plan_remove",
        lambda: plan_edits.remove(on.task, step, body.others),
        f"they took out {step}"
        + (" and the steps that need it." if body.others == "with" else "."),
    )


@router.post("/tasks/{id}/plan/{step}/later")
async def plan_later(on: On, step: str, body: OthersBody) -> None:
    on.edit_plan(
        "plan_later",
        lambda: plan_edits.put_off(on.task, step, body.others),
        f"they moved {step} to later"
        + (" with the steps that need it." if body.others == "with" else "."),
    )


@router.post("/tasks/{id}/plan/{step}/back")
async def plan_back(on: On, step: str) -> None:
    on.edit_plan(
        "plan_back", lambda: plan_edits.bring_back(on.task, step), f"they brought back {step}."
    )


@router.post("/tasks/{id}/redo/accept")
async def redo_accept(on: On) -> None:
    on.accept_redo()


@router.post("/tasks/{id}/redo/undo")
async def redo_undo(on: On) -> None:
    await on.undo_redo()


@router.post("/tasks/{id}/redo/keep")
async def redo_keep(on: On) -> None:
    on.keep_redo()


@router.post("/tasks/{id}/delete")
async def task_delete(it: It, id: str) -> None:
    await it.delete(id)


@router.post("/tasks/{id}/steps/{step}/keep")
async def step_keep(on: On, step: str) -> None:
    on.keep(step)


@router.post("/tasks/{id}/steps/{step}/allow")
async def step_allow(on: On, step: str) -> None:
    on.allow(step)


@router.post("/tasks/{id}/steps/{step}/decline")
async def step_decline(on: On, step: str, body: NoteBody) -> None:
    on.decline(step, body.text)
