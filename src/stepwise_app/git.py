"""Runs git. Never with a shell, and never with the repo's own hooks."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from stepwise_app.programs import clean_env, find_program


class GitError(Exception):
    """A git problem worth showing to the person."""


def git(
    folder: Path,
    *args: str,
    stdin: bytes = b"",
    check: bool = True,
    here_only: bool = False,
    limit: float | None = None,
) -> bytes:
    """With `here_only`, git never falls back to a repo in a folder above this one."""
    program = find_program("git")
    if program is None:
        raise GitError("Git was not found. Install Git, then open Stepwise again.")
    env = {key: value for key, value in clean_env().items() if not key.startswith("GIT_")}
    if here_only:
        env["GIT_CEILING_DIRECTORIES"] = str(folder.parent)
    command = [
        str(program),
        *("-c", f"core.hooksPath={os.devnull}"),
        *("-c", "core.fsmonitor=false"),
        *("-c", "core.longpaths=true"),
        *("-c", "core.quotePath=false"),
        *("-c", "commit.gpgsign=false"),
        *args,
    ]
    # Files, not pipes: a helper git has started could hold a pipe open after git is stopped.
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        try:
            done = subprocess.run(
                command,
                cwd=folder,
                env={**env, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"},
                input=stdin,
                stdout=out,
                stderr=err,
                timeout=limit,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            )
        except OSError as error:  # the folder is gone, for one
            raise GitError(f"Could not run git in {folder}: {error}") from error
        except subprocess.TimeoutExpired as error:
            raise GitError(f"git {args[0]} took longer than {limit:.0f} seconds.") from error
        out.seek(0)
        err.seek(0)
        printed, problem = out.read(), err.read()
    if check and done.returncode != 0:
        said = (problem or printed).decode("utf-8", "replace").strip()
        raise GitError(said or f"git {args[0]} failed")
    return printed


def text(folder: Path, *args: str) -> str:
    return git(folder, *args).decode("utf-8", "replace").strip()
