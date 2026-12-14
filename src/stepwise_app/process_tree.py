"""The one place that knows how each system ends a program and all its children."""

import os
import signal
import subprocess
import sys
from typing import Any, Protocol

if sys.platform == "win32":
    from stepwise_app import windows_job


class ProcessTree(Protocol):
    def close(self) -> None:
        """End every program in the tree. Calling it again does nothing."""
        ...


def start_options() -> dict[str, Any]:
    """How to start a program so that `capture` can take it. Pass these to the start call."""
    if sys.platform == "win32":
        # Paused, so it cannot launch anything before it is in the group. Without our console,
        # so Ctrl+C reaches only our app, which then stops the agent itself.
        return {"creationflags": 0x4 | subprocess.CREATE_NO_WINDOW}
    # Its own session, so it leads a new process group that holds all its children, and a
    # Ctrl+C in our terminal reaches only our app.
    return {"start_new_session": True}


def capture(pid: int) -> ProcessTree:
    """Take charge of a program started with `start_options`, and let it run."""
    if sys.platform == "win32":
        job = windows_job.Job()
        try:
            job.add(pid)
            windows_job.wake(pid)
        except OSError:
            job.close()
            raise
        return job
    return _Group(pid)


class _Group:
    """Mac and Linux: the process group the program leads, as its own session."""

    def __init__(self, pid: int) -> None:
        self._pid = pid
        self._closed = False

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if sys.platform == "win32":
            return  # never made there; this tells the type checker which `os` it is
        try:
            # The program leads its group, so the group's id is its pid. A child that starts a
            # session of its own leaves the group; Windows' job would still hold it.
            os.killpg(self._pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass  # already gone
