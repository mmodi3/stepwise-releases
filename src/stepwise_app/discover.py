"""Finds the agents on this computer. Only those that really run are ever shown."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from stepwise_app import claude


@dataclass(frozen=True)
class Kind:
    """An agent this app can use. Others are added here once there is an adapter for them."""

    id: str
    name: str
    candidates: Callable[[], Iterable[Path]]
    version_of: Callable[[Path], str]


KINDS = (Kind("claude", "Claude Code", lambda: claude.candidates(), claude.version_of),)


@dataclass(frozen=True)
class Found:
    kind: str
    name: str
    version: str
    path: str


def discover(also: Iterable[str] = ()) -> list[Found]:
    """Each agent once, however many ways lead to it. `also` are paths chosen earlier."""
    found: dict[Path, Found] = {}
    for kind in KINDS:
        for program in (*map(Path, also), *kind.candidates()):
            real = program.resolve()
            if real not in found and (agent := _look(kind, program)):
                found[real] = agent
    return list(found.values())


def _look(kind: Kind, program: Path) -> Found | None:
    if not program.is_absolute() or not program.is_file():
        return None
    version = kind.version_of(program)
    return Found(kind.id, kind.name, version, str(program)) if version else None


def look_at(program: Path) -> Found | None:
    """What a program the person chose is, if this app can use it."""
    return next((found for kind in KINDS if (found := _look(kind, program))), None)
