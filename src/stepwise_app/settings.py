"""The person's settings: one JSON file that can also be edited by hand while the app runs."""

import json
import logging
import os
import re
import tempfile
import threading
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

NAME = "settings.json"
LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
THEMES = ("system", "light", "dark")

DEFAULTS: dict[str, Any] = {
    "claude_path": "",
    "model": "",
    "extra_args": [],
    "theme": "system",
    "log_level": "INFO",
    "debug": False,
    "pull_remote": "origin",
    "pull_base": "",
    "review_command": [],
    "review_label": "Publish review",
    "review_timeout": 300,
    "update_repo": "mmodi3/stepwise-releases",
}

RESTART = ["debug"]
"""Settings that only apply the next time the app opens."""


class BadSetting(ValueError):
    """A setting that cannot be used, and why, in words for the person."""


# What may be added to Claude Code's command line. Everything here is an allowlist: the app's whole
# premise is that the agent can only read, so a flag is refused unless it is known to be harmless.
# A denylist would let through every flag that Claude Code adds later. Each flag maps to how it
# takes its value: None (no value), "number", "money", "word", or "optional" (a word, or none).
_FLAGS: dict[str, str | None] = {
    "--max-turns": "number",
    "--max-budget-usd": "money",
    "--fallback-model": "word",
    "--betas": "word",
    "--debug": "optional",
    "--verbose": None,
}
_WORD = re.compile(r"[A-Za-z0-9!][A-Za-z0-9_.:,@/!-]{0,199}")
# Named only to give a better message than "not allowed"; the allowlist is what keeps them out.
_LOOSENING = (
    "--tools --allowedtools --allowed-tools --disallowedtools --disallowed-tools "
    "--permission-mode --permission-prompts --dangerously-skip-permissions --restricted "
    "--strict-mcp-config --mcp-config --settings --add-dir --disable-slash-commands -p --print "
    "--output-format --input-format --resume --continue -c -r --session-id --system-prompt "
    "--system-prompt-file --append-system-prompt --append-system-prompt-file --model"
).split()


def _value_problem(kind: str, value: str) -> str:
    match kind:
        case "number":
            if not (value.isascii() and value.isdigit() and 1 <= int(value) <= 1000):
                return "needs a whole number from 1 to 1000"
        case "money":
            try:
                ok = 0 < float(value) <= 10_000 and value.isascii()
            except ValueError:
                ok = False
            if not ok:
                return "needs an amount above 0"
        case _:
            if not _WORD.fullmatch(value):
                return "needs a plain value, such as a model name"
    return ""


def _named(word: str) -> str:
    """How a refused word is shown: a flag by its name, anything else not at all, as it may
    be a secret that a person pasted in the wrong place."""
    flag = word.partition("=")[0]
    if re.fullmatch(r"-[-A-Za-z0-9]{1,40}", flag):
        return repr(flag)
    return "a word that is not a flag"


def check_args(args: object) -> list[str]:
    """The extra command-line words, or BadSetting naming the first one that is not allowed."""
    if not isinstance(args, list) or len(args) > 40:  # pyright: ignore[reportUnknownArgumentType]
        raise BadSetting("extra_args must be a list of at most 40 strings.")
    words: list[str] = []
    for word in args:  # pyright: ignore[reportUnknownVariableType]
        if not isinstance(word, str) or len(word) > 200:
            raise BadSetting("extra_args must be a list of strings, none longer than 200 letters.")
        words.append(word)
    kept: list[str] = []
    at = 0
    while at < len(words):
        word = words[at]
        at += 1
        flag, joined, value = word.partition("=")
        if flag.lower() in _LOOSENING or flag.lower().startswith(("--system-prompt", "--append-")):
            raise BadSetting(
                f"{_named(word)} would loosen what the agent may do, so it is not allowed."
            )
        if flag not in _FLAGS:
            allowed = ", ".join(_FLAGS)
            raise BadSetting(f"{_named(word)} is not allowed in extra_args. Allowed: {allowed}.")
        kind = _FLAGS[flag]
        if kind is None:
            if joined:
                raise BadSetting(f"{flag} takes no value.")
            kept.append(flag)
            continue
        if not joined:
            following = words[at] if at < len(words) else ""
            if not following or following.startswith("-"):
                if kind != "optional":
                    raise BadSetting(f"{flag} needs a value.")
                kept.append(flag)
                continue
            value, at = following, at + 1
        if problem := _value_problem("word" if kind == "optional" else kind, value):
            raise BadSetting(f"{flag} {problem}.")
        kept.extend([f"{flag}={value}"] if joined else [flag, value])
    return kept


def _text(name: str, limit: int, *, spaces: bool = False) -> Callable[[object], str]:
    def check(value: object) -> str:
        if not isinstance(value, str):
            raise BadSetting(f"{name} must be text.")
        value = value.strip()
        if len(value) > limit or any(ord(letter) < 32 or ord(letter) == 127 for letter in value):
            raise BadSetting(f"{name} must be one line of at most {limit} letters.")
        if not spaces and re.search(r"\s", value):
            raise BadSetting(f"{name} must not contain spaces.")
        return value

    return check


def _name(name: str) -> Callable[[object], str]:
    plain = _text(name, 200)

    def check(value: object) -> str:
        value = plain(value)
        if value.startswith("-"):
            raise BadSetting(f"{name} must not start with a dash.")
        return value

    return check


def _one_of(name: str, choices: tuple[str, ...]) -> Callable[[object], str]:
    def check(value: object) -> str:
        if value not in choices:
            raise BadSetting(f"{name} must be one of {', '.join(choices)}.")
        assert isinstance(value, str)
        return value

    return check


def _flag(name: str) -> Callable[[object], bool]:
    def check(value: object) -> bool:
        if not isinstance(value, bool):
            raise BadSetting(f"{name} must be true or false.")
        return value

    return check


PLACEHOLDERS = ("repo", "branch", "base", "commit", "remote", "title", "body_file")
"""What a word of `review_command` may name in braces. `{{` and `}}` are a brace itself."""
PLACEHOLDER = re.compile(r"\{\{|\}\}|\{([A-Za-z_][A-Za-z0-9_]*)\}")


def check_review_command(value: object) -> list[str]:
    """The command as words, never run through a shell, or BadSetting saying what is wrong."""
    if not isinstance(value, list) or len(value) > 64:  # pyright: ignore[reportUnknownArgumentType]
        raise BadSetting("review_command must be a list of at most 64 strings.")
    words: list[str] = []
    for word in value:  # pyright: ignore[reportUnknownVariableType]
        if not isinstance(word, str) or not word or len(word) > 2000:
            raise BadSetting(
                "review_command must be a list of strings, none empty or longer than 2000 letters."
            )
        if any(letter in word for letter in "\0\r\n"):
            raise BadSetting("review_command words must not contain a line break or a NUL.")
        for found in PLACEHOLDER.finditer(word):
            if found[1] and found[1] not in PLACEHOLDERS:
                raise BadSetting(
                    f"{{{found[1]}}} is not a placeholder in review_command. "
                    f"The placeholders are: {', '.join(f'{{{name}}}' for name in PLACEHOLDERS)}."
                )
        words.append(word)
    if words and not words[0].strip():
        raise BadSetting("The first word of review_command is the program, and must not be blank.")
    return words


def _label(value: object) -> str:
    value = _text("review_label", 40, spaces=True)(value)
    if not value:
        raise BadSetting("review_label must not be empty.")
    return value


def _seconds(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 10 <= value <= 3600:
        raise BadSetting("review_timeout must be a whole number of seconds, from 10 to 3600.")
    return value


def _repo(value: object) -> str:
    value = _text("update_repo", 140)(value)
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", value) or ".." in value:
        raise BadSetting("update_repo must be owner/name, as on GitHub.")
    return value


_CHECKS: dict[str, Callable[[object], Any]] = {
    "claude_path": _text("claude_path", 1000, spaces=True),
    "model": _name("model"),
    "extra_args": check_args,
    "theme": _one_of("theme", THEMES),
    "log_level": _one_of("log_level", LEVELS),
    "debug": _flag("debug"),
    "pull_remote": _name("pull_remote"),
    "pull_base": _name("pull_base"),
    "review_command": check_review_command,
    "review_label": _label,
    "review_timeout": _seconds,
    "update_repo": _repo,
}


def check(values: Mapping[str, Any]) -> dict[str, Any]:
    """Every value, checked. Raises BadSetting for the first unknown key or bad value."""
    found: dict[str, Any] = {}
    for key, value in values.items():
        if key not in _CHECKS:
            raise BadSetting(f"{key!r} is not a setting. The settings are: {', '.join(_CHECKS)}.")
        found[key] = _CHECKS[key](value)
    return found


_TRUE = ("1", "true", "yes", "on")
_FALSE = ("0", "false", "no", "off")


def effective_debug(values: Mapping[str, Any]) -> bool:
    """STEPWISE_DEBUG wins over the file."""
    env = os.environ.get("STEPWISE_DEBUG", "").strip().lower()
    return True if env in _TRUE else False if env in _FALSE else bool(values["debug"])


def effective_level(values: Mapping[str, Any]) -> str:
    """STEPWISE_LOG_LEVEL wins over the file; debug alone means DEBUG."""
    env = os.environ.get("STEPWISE_LOG_LEVEL", "").strip().upper()
    if env in LEVELS:
        return env
    return "DEBUG" if effective_debug(values) else str(values["log_level"])


class Settings:
    """Read again whenever the file changes, so that a hand edit counts at once."""

    def __init__(self, folder: Path) -> None:
        self.file = folder / NAME
        self._lock = threading.RLock()
        self._stamp: tuple[int, int] | None = None
        self._loaded = False
        self._values: dict[str, Any] = _fresh()
        self._present: set[str] = set()
        self._listeners: list[Callable[[dict[str, Any]], None]] = []

    def subscribe(self, listener: Callable[[dict[str, Any]], None]) -> None:
        """Called with the values after the first read, and after every change."""
        with self._lock:
            self._listeners.append(listener)
            if self._loaded:
                listener(dict(self._values))

    def current(self) -> dict[str, Any]:
        with self._lock:
            stamp = self._look()
            if not self._loaded or stamp != self._stamp:
                self._load(stamp)
            return _copy(self._values)

    def present(self, key: str) -> bool:
        """The file itself says something about this setting."""
        self.current()
        with self._lock:
            return key in self._present

    def update(self, partial: Mapping[str, Any]) -> dict[str, Any]:
        """Check, then keep. Nothing is kept when any value is bad."""
        changes = check(partial)
        with self._lock:
            values = self.current()
            changed = sorted(key for key, value in changes.items() if values[key] != value)
            values.update(changes)
            self._write(values)
            stamp = self._look()
            self._stamp, self._values = stamp, values
            self._present = set(values)
            if changed:
                log.info("settings changed: %s", ", ".join(changed))
                self._tell()
            return _copy(values)

    def _look(self) -> tuple[int, int] | None:
        try:
            found = self.file.stat()
        except OSError:
            return None
        return found.st_mtime_ns, found.st_size

    def _load(self, stamp: tuple[int, int] | None) -> None:
        before = None if not self._loaded else self._values
        values, present = _fresh(), set[str]()
        if stamp is not None:
            values, present = self._read()
        self._stamp, self._values, self._present, self._loaded = stamp, values, present, True
        if before is None or before != values:
            if before is not None:
                log.info("settings file changed")
            self._tell()

    def _read(self) -> tuple[dict[str, Any], set[str]]:
        values, present = _fresh(), set[str]()
        try:
            raw = json.loads(self.file.read_text("utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("it is not a JSON object")
        except (OSError, ValueError) as error:
            log.warning(
                "settings file %s cannot be read, so defaults are used: %s", self.file, error
            )
            return values, present
        for key, value in raw.items():  # pyright: ignore[reportUnknownVariableType]
            name = str(key)  # pyright: ignore[reportUnknownArgumentType]
            try:
                values[name] = check({name: value})[name]
                present.add(name)
            except BadSetting as error:
                log.warning("settings file: %s Using the default.", error)
        return values, present

    def _write(self, values: Mapping[str, Any]) -> None:
        text = json.dumps(values, indent=2) + "\n"
        self.file.parent.mkdir(parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(prefix=NAME + ".", suffix=".tmp", dir=self.file.parent)
        try:
            with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as temporary:
                temporary.write(text)
                temporary.flush()
                os.fsync(temporary.fileno())
            os.replace(name, self.file)
        except BaseException:
            Path(name).unlink(missing_ok=True)
            raise

    def _tell(self) -> None:
        for listener in self._listeners:
            try:
                listener(_copy(self._values))
            except Exception:
                log.exception("a settings listener failed")


def _fresh() -> dict[str, Any]:
    return _copy(DEFAULTS)


def _copy(values: Mapping[str, Any]) -> dict[str, Any]:
    return {key: list(value) if isinstance(value, list) else value for key, value in values.items()}  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
