"""The events a run can give, whichever agent made them."""

import json
from dataclasses import dataclass
from typing import Any, Literal


@dataclass(frozen=True)
class Started:
    """The agent is up. `chat` is the id that resumes this chat later."""

    chat: str


@dataclass(frozen=True)
class Message:
    """The agent said something, or named the tools it is about to use."""

    text: str
    tools: tuple[str, ...] = ()


@dataclass(frozen=True)
class Result:
    ok: bool
    text: str


@dataclass(frozen=True)
class ErrorLine:
    """One line from the agent's error output."""

    text: str


@dataclass(frozen=True)
class Other:
    """A line we do not understand, kept whole."""

    text: str


@dataclass(frozen=True)
class Ended:
    """Always the last event. The exit code is only meaningful for `exited`."""

    how: Literal["exited", "stopped", "timed out"]
    exit_code: int | None


type Event = Started | Message | Result | ErrorLine | Other | Ended


def parse_line(line: str) -> Event:
    """Never fails: a line that surprises us comes back whole as `Other`."""
    try:
        data: Any = json.loads(line)
    except (ValueError, RecursionError):
        return Other(line)
    return _understand(data) or Other(line)


def _understand(data: Any) -> Event | None:
    match data:
        case {"type": "system", "subtype": "init", "session_id": str(chat)}:
            return Started(chat)
        case {"type": "assistant", "message": {"content": [*blocks]}}:
            return _message(blocks)
        case {"type": "result", "is_error": bool(failed), "result": str(text)}:
            return Result(not failed, text)
        case {"type": "result", "is_error": bool(failed), "subtype": str(reason)}:
            return Result(not failed, reason)
        case _:
            return None


def _message(blocks: list[Any]) -> Message | None:
    texts: list[str] = []
    tools: list[str] = []
    for block in blocks:
        match block:
            case {"type": "text", "text": str(text)}:
                texts.append(text)
            case {"type": "tool_use", "name": str(name)}:
                tools.append(name)
            case _:
                pass
    if not texts and not tools:
        return None
    return Message("\n".join(texts), tuple(tools))
