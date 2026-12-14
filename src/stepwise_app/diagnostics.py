"""What to know about this app and this computer, and a zip of it to send to whoever helps."""

import json
import logging
import os
import platform
import re
import subprocess
import sys
import zipfile
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from stepwise_app import __version__, logs
from stepwise_app.models import Task
from stepwise_app.programs import clean_env, find_program

log = logging.getLogger(__name__)

PROGRAMS = ("git", "claude", "node", "npm", "uv", "python", "gh")
_NAMEY = re.compile(
    r"token|secret|password|passwd|credential|auth|api[_-]?key|private|cookie", re.I
)
_LOOKS = re.compile(r"^(sk-|ghp_|gho_|ghu_|ghs_|github_pat_|xox[abpr]-|AKIA|eyJ)|^Bearer\s", re.I)
_PAIR = re.compile(r"(token|secret|password|passwd|api[_-]?key|authorization)(\s*[=:]\s*)\S+", re.I)
REDACTED = "<redacted>"


def _looks_secret(word: str) -> bool:
    if _LOOKS.search(word):
        return True
    long = re.fullmatch(r"[A-Za-z0-9+/=_-]{24,}", word)
    return bool(long and re.search(r"\d", word) and re.search(r"[A-Za-z]", word))


def redact_args(args: list[Any]) -> list[Any]:
    """The extra command-line words, with anything that looks like a secret hidden."""
    hidden: list[Any] = []
    after_name = False
    for word in args:
        if not isinstance(word, str):
            hidden.append(REDACTED)
            continue
        flag, joined, value = word.partition("=")
        if after_name or _looks_secret(word):
            hidden.append(REDACTED)
        elif joined and (_NAMEY.search(flag) or _looks_secret(value)):
            hidden.append(f"{flag}={REDACTED}")
        else:
            hidden.append(word)
        after_name = word.startswith("-") and not joined and bool(_NAMEY.search(word))
    return hidden


def redact_settings(raw: Any) -> Any:
    """Settings as written in the file, with secrets hidden."""
    if not isinstance(raw, dict):
        return raw
    shown: dict[str, Any] = {}
    for key, value in raw.items():  # pyright: ignore[reportUnknownVariableType]
        if key in ("extra_args", "review_command") and isinstance(value, list):
            shown[key] = redact_args(value)  # pyright: ignore[reportUnknownArgumentType]
        elif isinstance(key, str) and _NAMEY.search(key):
            shown[key] = REDACTED
        else:
            shown[key] = value
    return shown


def env_overrides() -> dict[str, str]:
    """The STEPWISE_* variables that are set. A value that may be a secret is not shown."""
    found: dict[str, str] = {}
    for name, value in sorted(os.environ.items()):
        if name.startswith("STEPWISE_"):
            found[name] = REDACTED if _NAMEY.search(name) or _looks_secret(value) else value
    return found


def git_version() -> str | None:
    program = find_program("git")
    if program is None:
        return None
    try:
        done = subprocess.run(
            [str(program), "--version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
            env=clean_env(),
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.decode("utf-8", "replace").strip().removeprefix("git version ") or None


def platform_text() -> str:
    return f"{platform.system()} {platform.release()} {platform.machine()}".strip()


def about(
    home: Path, claude_path: str | None, claude_version: str | None, debug: bool
) -> dict[str, Any]:
    return {
        "version": __version__,
        "platform": platform_text(),
        "python": platform.python_version(),
        "claude": {"path": claude_path, "version": claude_version},
        "data": str(home),
        "debug": debug,
    }


def programs() -> dict[str, Any]:
    found = {name: find_program(name) for name in PROGRAMS}
    return {
        "found": {name: str(path) for name, path in found.items() if path},
        "missing": [name for name, path in found.items() if not path],
    }


def tasks_report(
    tasks: list[Task], events: Mapping[str, list[tuple[str, dict[str, Any]]]] | None
) -> list[dict[str, Any]]:
    """Per task: what it is about, and where its steps are. The event log only when asked for."""
    report: list[dict[str, Any]] = []
    for task in tasks:
        entry: dict[str, Any] = {
            "id": task.id,
            "title": task.title,
            "repo": task.repo,
            "step_count": len(task.steps),
            "steps": [
                {"id": step.id, "type": step.type, "status": step.status} for step in task.steps
            ],
        }
        if events is not None:
            entry["events"] = [{"kind": k, "body": b} for k, b in events.get(task.id, [])]
        report.append(entry)
    return report


def bundle(
    home: Path,
    settings_file: Path,
    about_info: dict[str, Any],
    tasks: list[dict[str, Any]],
    now: datetime | None = None,
) -> Path:
    """Write the zip and say where it is. Nothing in it is a token, and nothing is sent."""
    folder = home / "diagnostics"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    target = folder / f"stepwise-diagnostics-{stamp}.zip"
    extra = 1
    while target.exists():
        extra += 1
        target = folder / f"stepwise-diagnostics-{stamp}-{extra}.zip"
    about_info = {
        **about_info,
        "programs": programs(),
        "git": git_version(),
        "env": env_overrides(),
    }
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zipped:
        for file in logs.files(home):
            text = file.read_text("utf-8", errors="replace")
            zipped.writestr(f"logs/{file.name}", logs.scrub(text))
        zipped.writestr("settings.json", _json(_settings_text(settings_file)))
        zipped.writestr("about.json", _json(about_info))
        zipped.writestr("tasks.json", _json(tasks))
    log.info("diagnostics bundle written to %s (%d tasks)", target, len(tasks))
    return target


def _settings_text(file: Path) -> Any:
    try:
        text = file.read_text("utf-8")
    except FileNotFoundError:
        return {"file": "not there, so every setting has its default"}
    except OSError as error:
        return {"file": f"could not be read: {error}"}
    try:
        return redact_settings(json.loads(text))
    except ValueError as error:
        return {
            "file": f"is not valid JSON: {error}",
            "text": _PAIR.sub(r"\1\2" + REDACTED, text[:5000]),
        }


def _json(value: Any) -> str:
    return logs.scrub(json.dumps(value, indent=2, default=str, ensure_ascii=False)) + "\n"


def open_folder(folder: Path) -> None:
    """Show a folder in Explorer, Finder or the file manager."""
    if sys.platform == "win32":
        os.startfile(folder)  # type: ignore[attr-defined]  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType]
        return
    program = "open" if sys.platform == "darwin" else "xdg-open"
    subprocess.Popen(
        [program, str(folder)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
