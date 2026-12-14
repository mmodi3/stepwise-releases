"""What every agent must offer, so callers never depend on one agent."""

from collections.abc import AsyncGenerator
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from stepwise_app.events import Event


class AgentError(Exception):
    """A problem worth showing to the person, in words they can act on."""


@dataclass(frozen=True)
class ToolServer:
    """Where the agent finds our tools, and the secret that lets this one run use them."""

    url: str
    token: str


@dataclass(frozen=True)
class Task:
    repo: Path
    prompt: str
    time_limit: float | None = None
    """Seconds, or None for no limit."""
    tools: ToolServer | None = None
    instructions: str = ""


class Run(Protocol):
    """One agent at work."""

    def events(self) -> AsyncGenerator[Event, None]:
        """Each event as it happens; `Ended` is last.

        Closing this early also ends the agent and every program it started.
        """
        ...

    def stop(self) -> None:
        """End the agent and every program it started."""
        ...


class Agent(Protocol):
    def find(self) -> Path:
        """Where the agent's program is. Raises AgentError if it is missing."""
        ...

    async def problem(self) -> str:
        """Why the agent cannot work yet, in words for the person, or empty."""
        ...

    async def start(self, chat: str, task: Task) -> Run:
        """Begin a new chat with this id."""
        ...

    async def resume(self, chat: str, task: Task) -> Run:
        """Continue the chat with this id."""
        ...
