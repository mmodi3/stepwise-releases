"""Task requests from the command line, waiting in a folder until the window picks them up.

Any program on this computer may leave a request here, and a request only fills in the window's
form: nothing starts until the person presses the button there.
"""

import json
import logging
import os
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Any

from pydantic import BaseModel, TypeAdapter, ValidationError

log = logging.getLogger(__name__)

MAX_WAITING = 20
MAX_AGE = 24 * 60 * 60
"""Seconds after which a request that nobody picked up is dropped."""
_STAMP = "%Y%m%dT%H%M%S%fZ"
"""To the microsecond, so that requests made in one second keep their order."""
_ID = re.compile(r"\d{8}T\d{12}Z-[0-9a-f]{32}")
_BYTES = 400_000
"""More than any message of 50,000 letters can need."""


class Refusal(Exception):
    """A request that cannot be left, with what to tell the person."""


@dataclass(frozen=True)
class Request:
    id: str
    path: str
    message: str
    plan: bool


def folder(home: Path) -> Path:
    return home / "inbox"


def is_id(text: str) -> bool:
    if _ID.fullmatch(text) is None:
        return False
    try:
        _made(text)
    except ValueError:  # eleven o'clock on the 45th of the 13th month
        return False
    return True


def _made(id: str) -> float:
    """When the id says it was made, in seconds since 1970."""
    return datetime.strptime(id[:22], _STAMP).replace(tzinfo=UTC).timestamp()


@cache
def _message() -> TypeAdapter[str]:
    from stepwise_app.api_common import Words  # heavy, and only a request needs it

    return TypeAdapter(Words)


def check_message(text: str) -> str:
    """The message as it will be kept, or a Refusal that says what is wrong with it."""
    try:
        return _message().validate_python(text)
    except ValidationError:
        stripped = text.strip()
        if not stripped:
            raise Refusal("The task is empty.") from None
        raise Refusal("The task is too long (50,000 letters at most).") from None


class _File(BaseModel):
    version: int
    path: str
    message: str
    plan: bool
    made: str


def _names(home: Path) -> list[str]:
    """Ids of the files that may be requests, oldest first."""
    try:
        found = [
            entry.name[:-5] for entry in os.scandir(folder(home)) if entry.name.endswith(".json")
        ]
    except OSError:
        return []
    return sorted(name for name in found if is_id(name))


def _file(home: Path, id: str) -> Path:
    assert is_id(id)
    return folder(home) / f"{id}.json"


def _drop(home: Path, id: str, why: str) -> None:
    log.warning("task request %s %s; removed", id, why)
    _file(home, id).unlink(missing_ok=True)


def waiting(home: Path, now: float | None = None) -> list[str]:
    """Ids of the requests that are waiting, oldest first. Old ones are removed."""
    now = datetime.now(UTC).timestamp() if now is None else now
    ids: list[str] = []
    for id in _names(home):
        if now - _made(id) > MAX_AGE:
            _file(home, id).unlink(missing_ok=True)
        else:
            ids.append(id)
    return ids


def write(
    home: Path, path: str | Path, message: str, plan: bool, now: datetime | None = None
) -> str:
    """Leave a request, all at once, and say its id. Raises Refusal."""
    root = Path(path)
    if not root.is_dir():
        raise Refusal(f"{str(path)!r} is not a folder.")
    text = check_message(message)
    moment = now or datetime.now(UTC)
    if len(waiting(home, moment.timestamp())) >= MAX_WAITING:
        raise Refusal(
            f"{MAX_WAITING} task requests are already waiting. Open Stepwise and use or "
            "dismiss them first."
        )
    id = f"{moment.strftime(_STAMP)}-{uuid.uuid4().hex}"
    body: dict[str, Any] = {
        "version": 1,
        "path": str(root.resolve()),
        "message": text,
        "plan": bool(plan),
        "made": moment.isoformat(),
    }
    box = folder(home)
    box.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = box / f".{id}.tmp"  # not a request until it has its name
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            json.dump(body, file, ensure_ascii=False)
        os.replace(temporary, _file(home, id))
    except OSError as error:
        temporary.unlink(missing_ok=True)
        raise Refusal(f"Could not save the task request: {error}") from error
    return id


def _read(home: Path, id: str) -> Request | None:
    """The request, or None after removing a file that is not one."""
    place = _file(home, id)
    try:
        if place.is_symlink() or place.stat().st_size > _BYTES:
            _drop(home, id, "is not a plain file of a fair size")
            return None
        raw: Any = json.loads(place.read_text("utf-8"))
        found = _File.model_validate(raw)
        text = check_message(found.message)
    except FileNotFoundError:
        return None  # taken by the window, between the listing and now
    except (OSError, ValueError, ValidationError, Refusal) as error:
        _drop(home, id, f"cannot be read ({type(error).__name__})")
        return None
    if found.version != 1 or not Path(found.path).is_absolute() or len(found.path) > 1000:
        _drop(home, id, "is not of a version or shape that is known")
        return None
    return Request(id, found.path, text, found.plan)


def peek(home: Path, now: float | None = None) -> Request | None:
    """The oldest request that is waiting, left where it is."""
    for id in waiting(home, now):
        if (found := _read(home, id)) is not None:
            return found
    return None


def remove(home: Path, id: str) -> bool:
    """False when there is no such request (or the id is not one: nothing outside is touched)."""
    if not is_id(id):
        return False
    try:
        _file(home, id).unlink()
    except FileNotFoundError:
        return False
    return True


def take(home: Path, now: float | None = None) -> Request | None:
    """The oldest request that is waiting, removed."""
    found = peek(home, now)
    if found is not None:
        remove(home, found.id)
    return found
