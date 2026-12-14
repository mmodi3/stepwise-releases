"""The person's own review command: what runs after the branch is made, when they press for it.

The command comes only from the settings file, which the agent cannot change. It is a list of words
started as a program, never through a shell. The title and text of the change reach it as one word
(`{title}`) and as a file (`{body_file}`), never as part of a command line to be split again.
"""

import asyncio
import contextlib
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from stepwise_app import logs
from stepwise_app.agent import AgentError
from stepwise_app.models import PullRequest
from stepwise_app.process_tree import capture, start_options
from stepwise_app.programs import clean_env, find_programs
from stepwise_app.settings import PLACEHOLDER, PLACEHOLDERS, BadSetting

log = logging.getLogger(__name__)

KEEP = 200_000
"""Bytes of output kept: the end, where a failure or the address of the review usually is."""

_URL = re.compile(r"https://[^\s<>\"'`]+")


class ReviewRefused(Exception):
    """Why the command was not run."""


@dataclass(frozen=True)
class Ran:
    code: int
    output: str
    seconds: float
    url: str | None
    timed_out: bool = False

    def shown(self) -> dict[str, Any]:
        return asdict(self)


def substitute(command: Sequence[str], values: Mapping[str, str]) -> list[str]:
    """Every word with its placeholders filled in, each word still one word.

    A value is put in as it is and never looked at again, so `{title}` can hold a brace or a quote.
    """

    def fill(found: re.Match[str]) -> str:
        name = found[1]
        if name is None:
            return found[0][0]  # a doubled brace is the brace itself
        if name not in PLACEHOLDERS:
            raise BadSetting(f"{{{name}}} is not a placeholder in review_command.")
        return values[name]

    return [PLACEHOLDER.sub(fill, word) for word in command]


def uses(command: Sequence[str], name: str) -> bool:
    return any(found[1] == name for word in command for found in PLACEHOLDER.finditer(word))


def first_url(output: str) -> str | None:
    found = _URL.search(output)
    return found[0].rstrip(".,;:)]}>'\"") if found else None


def program_for(name: str, folder: Path) -> str:
    """The program to start: a path as written (from the repo when relative), else looked for the
    way the app looks for git, with the PATH of a new terminal."""
    if re.search(r"[\\/]", name):
        place = Path(name) if Path(name).is_absolute() else folder / name
        if place.is_file() and os.access(place, os.X_OK):
            return str(place)
    else:
        for found in find_programs(name):
            if os.access(found, os.X_OK):
                return str(found)
    raise ReviewRefused(
        f"The program {name!r} of the review command was not found. "
        "Check review_command in the settings."
    )


def _description(pr: PullRequest) -> str:
    return f"{pr.title}\n\n{pr.body}\n"


async def run(command: Sequence[str], repo: Path, pr: PullRequest, limit: float) -> Ran:
    """Run `command` for the branch `pr` in `repo`, which is not checked out here or changed."""
    if not command:
        raise ReviewRefused("No review command is set. Set review_command in the settings.")
    values = {
        "repo": str(repo),
        "branch": pr.branch,
        "base": pr.base,
        "commit": pr.commit,
        "remote": pr.remote,
        "title": pr.title,
        "body_file": "",
    }
    folder: Path | None = None
    try:
        if uses(command, "body_file"):
            folder = Path(tempfile.mkdtemp(prefix="stepwise-review-"))
            file = folder / "description.md"
            file.write_bytes(_description(pr).encode("utf-8"))
            values["body_file"] = str(file)
        words = substitute(command, values)
        words[0] = program_for(words[0], repo)
        return await _start(words, repo, limit)
    finally:
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)


async def _start(words: list[str], repo: Path, limit: float) -> Ran:
    # The text of the change is in a file, so the words are safe to write down. The log is
    # scrubbed all the same.
    log.info("review command starting in %s: %s", repo, logs.scrub(_quoted(words)))
    began = time.monotonic()
    try:
        process = await asyncio.create_subprocess_exec(
            *words,
            cwd=repo,
            env=clean_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            **start_options(),
        )
    except OSError as error:
        raise ReviewRefused(f"The program {words[0]!r} could not be started: {error}") from error
    try:
        tree = capture(process.pid)
    except (OSError, AgentError) as error:
        process.kill()
        raise ReviewRefused(f"The program {words[0]!r} could not be started: {error}") from error
    output = bytearray()

    async def read() -> None:
        assert process.stdout
        while data := await process.stdout.read(65536):
            output.extend(data)
            del output[:-KEEP]

    reading = asyncio.create_task(read())
    timed_out = False
    try:
        try:
            await asyncio.wait_for(process.wait(), limit)
        except TimeoutError:
            timed_out = True
    finally:
        # Ends the program and everything it started, whether it is done, too slow or cancelled.
        tree.close()
        try:
            # A child that left the group could keep the pipe open; do not wait for it for ever.
            await asyncio.wait_for(reading, 5)
        except TimeoutError:
            pass
        except asyncio.CancelledError:
            reading.cancel()
            raise
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(process.wait(), 5)
    text = bytes(output).decode("utf-8", "replace").replace("\r\n", "\n")
    if len(output) >= KEEP:
        text = "...\n" + text
    text = logs.scrub(text)
    url = first_url(text)
    if timed_out:
        text += f"\nStopped: it took longer than {limit:.0f} seconds."
    seconds = round(time.monotonic() - began, 1)
    code = process.returncode if process.returncode is not None else -1
    log.info(
        "review command %s after %.1f seconds, exit code %s",
        "stopped" if timed_out else "ended",
        seconds,
        code,
    )
    return Ran(code=code, output=text, seconds=seconds, url=url, timed_out=timed_out)


def _quoted(words: Sequence[str]) -> str:
    return " ".join(repr(word) for word in words)
