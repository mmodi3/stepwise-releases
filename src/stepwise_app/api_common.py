"""What every route shares: how it finds the service and the task, and the bodies it accepts."""

from typing import Annotated, Any, Literal

from fastapi import Depends, Request
from pydantic import BaseModel, Field, StringConstraints

from stepwise_app.engine import Work
from stepwise_app.service import Service


def service_of(request: Request) -> Service:
    return request.app.state.service


async def get_service(request: Request) -> Service:
    # async keeps it on the loop, as the store needs
    return service_of(request)


type It = Annotated[Service, Depends(get_service)]


async def get_work(id: str, it: It) -> Work:
    return it.work(id)


type On = Annotated[Work, Depends(get_work)]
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
    auto: bool = False
    """Start in Automatic: new code is accepted without asking. Commands still ask."""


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
