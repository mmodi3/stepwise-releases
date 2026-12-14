"""Finds programs, and runs the commands the person has approved."""

import asyncio
import contextlib
import logging
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

from stepwise_app.agent import AgentError
from stepwise_app.models import Outcome
from stepwise_app.process_tree import ProcessTree, capture, start_options

log = logging.getLogger(__name__)

_KEEP = 20_000
"""Characters of output kept: the end, where the reason for a failure usually is."""


extra_folders: list[Path] = []
"""Where the person told us a program is."""


def find_program(name: str) -> Path | None:
    return next(find_programs(name), None)


def find_programs(name: str) -> Iterator[Path]:
    # Not shutil.which: on Windows it looks in the current folder, which may be the repo.
    # Only a real .exe, because a .cmd wrapper would also look for its tools there.
    file = f"{name}.exe" if sys.platform == "win32" else name
    for folder in search_folders():
        if (program := folder / file).is_file():
            yield program


def search_folders() -> list[Path]:
    """Where programs can be: our own PATH, the saved one, and where tools put themselves.

    An app started from Explorer can have an older and shorter PATH than a new terminal.
    """
    texts = [*os.environ.get("PATH", "").split(os.pathsep), *_saved_path()]
    folders = [*extra_folders, *(Path(text.strip('"')) for text in texts if text), *_usual()]
    return list(dict.fromkeys(folder for folder in folders if folder.is_absolute()))


def _saved_path() -> list[str]:
    """What a new terminal would get, read now so that nothing has to be restarted."""
    if sys.platform == "darwin":
        return _shell_path()
    if sys.platform != "win32":
        return []
    import winreg

    found: list[str] = []
    for root, key in (
        (winreg.HKEY_CURRENT_USER, "Environment"),
        (
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment",
        ),
    ):
        with contextlib.suppress(OSError), winreg.OpenKey(root, key) as opened:
            value, _ = winreg.QueryValueEx(opened, "Path")
            found += os.path.expandvars(str(value)).split(os.pathsep)
    return found


_MARK = "__stepwise_path__"
_shell_cache: tuple[float, list[str]] = (0.0, [])


def _shell_path() -> list[str]:
    """The PATH of the person's login shell. An app opened from Finder or the Dock gets only
    the system's short one, without what Homebrew, nvm or an installer added to it."""
    global _shell_cache
    when, folders = _shell_cache
    if time.monotonic() - when < 60:  # a shell takes a moment to start
        return folders
    shell = os.environ.get("SHELL", "")
    shell = shell if shell.startswith("/") and Path(shell).is_file() else "/bin/zsh"
    env = {key: value for key, value in os.environ.items() if not key.startswith("STEPWISE_")}
    try:
        done = subprocess.run(
            # A login shell, not an interactive one: what an interactive one starts can stop to
            # ask for a password or a security key, and nobody is there to answer.
            [shell, "-lc", f'printf "{_MARK}%s{_MARK}" "$PATH"'],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
            env=env,
        )
        folders = path_in_output(done.stdout.decode("utf-8", "replace"))
    except (OSError, subprocess.TimeoutExpired) as error:
        log.info("no PATH from the login shell %s: %s", shell, error)
        folders = []
    _shell_cache = (time.monotonic(), folders)
    return folders


def path_in_output(output: str) -> list[str]:
    """The PATH between the marks; a shell's start-up files may print other things around it."""
    found = re.search(f"{_MARK}(.*?){_MARK}", output, re.S)
    return [part for part in found[1].split(":") if part] if found else []


def _usual() -> list[Path]:
    home = Path.home()
    folders = [home / ".local" / "bin", home / ".cargo" / "bin", home / ".bun" / "bin"]
    folders += [home / ".volta" / "bin", home / "go" / "bin"]
    if sys.platform == "win32":
        for name, parts in (
            ("APPDATA", ["npm"]),
            ("LOCALAPPDATA", ["Microsoft/WinGet/Links", "Programs/Python/Launcher"]),
            ("ProgramFiles", ["nodejs", "Git/cmd"]),
        ):
            if base := os.environ.get(name):
                folders += [Path(base) / part for part in parts]
        if local := os.environ.get("LOCALAPPDATA"):
            versions = sorted((Path(local) / "Programs" / "Python").glob("Python3*"), reverse=True)
            folders += [place for v in versions for place in (v, v / "Scripts")]
    else:
        folders += [Path("/opt/homebrew/bin"), Path("/usr/local/bin"), Path("/usr/bin")]
        folders += [home / ".npm-global" / "bin", home / ".claude" / "local"]
        # Tool managers keep their programs in a hidden folder of their own, like ~/.tool/bin,
        # and add it to PATH in a start-up file a login shell may not read.
        folders += sorted(place for place in home.glob(".*/bin") if place.is_dir())
        # nvm keeps each Node version, and what npm installed with it, in its own folder.
        nvm = sorted((home / ".nvm" / "versions" / "node").glob("v*"), reverse=True)
        folders += [version / "bin" for version in nvm]
    return folders


def clean_env() -> dict[str, str]:
    """Our settings are not for the programs we run. The PATH is as full as we can make it."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("STEPWISE_")}
    env["PATH"] = os.pathsep.join(str(folder) for folder in search_folders() if folder.is_dir())
    return env


_BUILTINS = frozenset(
    "call cd chcp copy del dir echo exit for if md mkdir move pushd popd rd rem ren rmdir set "
    "setlocal start type ver title time export source true false test . [".split()
)


def missing_programs(line: str, folder: Path) -> list[str]:
    """Programs a command line names that are not on this computer. Nothing is run."""
    missing: list[str] = []
    for part in re.split(r"&&|\|\||[&|;]", line):
        words = re.findall(r"\"[^\"]*\"|\S+", part.strip().lstrip("(@"))
        names = [w.strip('"') for w in words if not re.match(r"\w+=", w)]
        if not names or names[0].lower() in _BUILTINS or "%" in names[0] or "$" in names[0]:
            continue
        if not _is_there(names[0], folder):
            missing.append(names[0])
    return list(dict.fromkeys(missing))


def _is_there(name: str, folder: Path) -> bool:
    kinds = [""]
    if sys.platform == "win32":
        kinds += os.environ.get("PATHEXT", ".EXE;.CMD;.BAT").split(";")
    places = [folder]  # the shell looks in the repo first
    if not re.search(r"[\\/]", name):
        places += search_folders()
    return any((place / f"{name}{kind}").is_file() for place in places for kind in kinds)


class Command:
    """One approved command line in one folder."""

    def __init__(self, line: str, folder: Path, limit: float) -> None:
        self._line = line
        self._folder = folder
        self._limit = limit
        self._tree: ProcessTree | None = None
        self._stopped = False

    def stop(self) -> None:
        self._stopped = True
        if self._tree is not None:
            self._tree.close()

    @property
    def stopped(self) -> bool:
        return self._stopped

    async def run(self, show: Callable[[str], None] = lambda _: None) -> Outcome:
        """`show` gets the output so far, each time there is more."""
        began = time.monotonic()
        try:
            process = await asyncio.create_subprocess_shell(
                self._line,
                cwd=self._folder,
                env=clean_env(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                **start_options(),
            )
        except OSError as error:
            return Outcome(result="failed", output=f"Could not start it: {error}")
        try:
            tree = self._tree = capture(process.pid)
        except (OSError, AgentError) as error:
            process.kill()
            return Outcome(result="failed", output=f"Could not start it: {error}")
        if self._stopped:
            tree.close()
        output = bytearray()

        async def read() -> None:
            assert process.stdout
            while data := await process.stdout.read(65536):
                output.extend(data)
                del output[: -_KEEP * 4]
                show(_tail(output))

        # A child can outlive the command and hold the output open, so the command's own end
        # ends the group, and only then is the rest of the output read.
        reading = asyncio.create_task(read())
        timed_out = False
        try:
            await asyncio.wait_for(process.wait(), self._limit)
        except TimeoutError:
            timed_out = True
        finally:
            tree.close()
            await reading
        await process.wait()
        text = _tail(output)
        if timed_out:
            text += f"\nStopped: it took longer than {self._limit:.0f} seconds."
        ok = process.returncode == 0 and not timed_out and not self._stopped
        seconds = round(time.monotonic() - began, 1)
        return Outcome(result="passed" if ok else "failed", output=text, seconds=seconds)


def _tail(output: bytearray) -> str:
    text = output.decode("utf-8", "replace").replace("\r\n", "\n")
    return text if len(text) <= _KEEP else "...\n" + text[-_KEEP:]
