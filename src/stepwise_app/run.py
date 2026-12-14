"""One agent process: its output as events, and one way for it to end."""

import asyncio
import logging
import time
from collections.abc import AsyncGenerator, Mapping, Sequence
from typing import Literal, cast

from stepwise_app.agent import AgentError, Task
from stepwise_app.events import Ended, ErrorLine, Event, parse_line
from stepwise_app.process_tree import ProcessTree, capture, start_options

log = logging.getLogger(__name__)
_SHOWN = 4000
"""Letters of one line of the agent's output that the debug log keeps."""


class _Lines:
    """Cuts bytes into lines, however long, whatever size the pieces come in."""

    def __init__(self) -> None:
        self._parts: list[bytes] = []

    def add(self, data: bytes) -> list[str]:
        first, *rest = data.split(b"\n")
        self._parts.append(first)
        lines: list[str] = []
        for part in rest:
            lines.append(b"".join(self._parts).decode("utf-8", "replace").removesuffix("\r"))
            self._parts = [part]
        return [line for line in lines if line]


class AgentRun(asyncio.SubprocessProtocol):
    """Python tells us about output and exit by calling the methods of this class."""

    def __init__(self) -> None:
        self._queue: asyncio.Queue[Event] = asyncio.Queue()
        self._lines = {1: _Lines(), 2: _Lines()}
        self._how: Literal["exited", "stopped", "timed out"] | None = None
        self._gone = asyncio.Event()
        self._tree: ProcessTree | None = None
        self._timer: asyncio.TimerHandle | None = None
        self._began = time.monotonic()
        self._pid = 0

    @classmethod
    async def start(cls, command: Sequence[str], task: Task, env: Mapping[str, str]) -> "AgentRun":
        """`command` is a list, so no shell ever reads it."""
        loop = asyncio.get_running_loop()
        try:
            _, run = await loop.subprocess_exec(
                cls, *command, cwd=task.repo, env=env, **start_options()
            )
        except OSError as error:
            raise AgentError(f"Could not start {command[0]}: {error}") from error
        run._begin(task)
        return run

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self._transport = cast(asyncio.SubprocessTransport, transport)

    def _begin(self, task: Task) -> None:
        try:
            self._pid = self._transport.get_pid()
            self._tree = capture(self._pid)
        except OSError as error:
            self._transport.kill()
            raise AgentError(f"Could not take charge of the agent: {error}") from error
        if task.time_limit is not None:
            loop = asyncio.get_running_loop()
            self._timer = loop.call_later(task.time_limit, self._end, "timed out")
        stdin = cast(asyncio.WriteTransport, self._transport.get_pipe_transport(0))
        stdin.write(task.prompt.encode("utf-8", "replace"))
        stdin.close()

    def pipe_data_received(self, fd: int, data: bytes) -> None:
        for line in self._lines[fd].add(data):
            if log.isEnabledFor(logging.DEBUG):
                log.debug("agent %s %s: %s", self._pid, "out" if fd == 1 else "err", line[:_SHOWN])
            self._queue.put_nowait(parse_line(line) if fd == 1 else ErrorLine(line))

    def process_exited(self) -> None:
        # Children may still hold the output open, so end them before waiting for the rest.
        self._end("exited")

    def connection_lost(self, exc: Exception | None) -> None:
        for fd in self._lines:
            self.pipe_data_received(fd, b"\n")  # a last line without an ending
        how = self._how or "exited"
        code = self._transport.get_returncode() if how == "exited" else None
        log.log(
            logging.WARNING if code else logging.INFO,
            "agent %s %s%s after %.1f seconds",
            self._pid,
            how,
            "" if code is None else f" with code {code}",
            time.monotonic() - self._began,
        )
        self._queue.put_nowait(Ended(how, code))
        self._gone.set()

    def stop(self) -> None:
        self._end("stopped")

    def _end(self, how: Literal["exited", "stopped", "timed out"]) -> None:
        self._how = self._how or how
        if self._timer is not None:
            self._timer.cancel()
        if self._tree is not None:
            self._tree.close()

    async def events(self) -> AsyncGenerator[Event, None]:
        try:
            event = await self._queue.get()
            while not isinstance(event, Ended):
                yield event
                event = await self._queue.get()
            yield event
        finally:
            self._end("stopped")
            await self._gone.wait()
