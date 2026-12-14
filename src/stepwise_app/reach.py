"""Finds code that a change reaches and the plan does not cover."""

import asyncio
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

from stepwise_app import lsp
from stepwise_app.git import GitError, git
from stepwise_app.lsp import NoServer, Place, Position
from stepwise_app.models import FileChange, Found, Label

MAX_FILES = 25
"""Files one step can list. More than this is noise to whoever reads it."""
TOO_COMMON = 60
"""A name on more lines than this says nothing when only its text is searched."""

_WORDS = (
    "export default declare public private protected internal static async abstract final "
    "override unsafe inline virtual const extern sealed partial open suspend readonly"
).split()
_MODS = rf"(?:(?:{'|'.join(_WORDS)}|pub(?:\([^)]*\))?|extern\s+\"C\")\s+)*"
_NAME = r"(?P<name>[A-Za-z_$][\w$]*)"
_NOT_NAMES = frozenset(
    "if for while switch catch return function else elif match with do try throw new await "
    "yield case when until using lock sizeof typeof super self this constructor "
    "__init__ main".split()
)
_DEFINITIONS = [
    re.compile(
        rf"^\s*{_MODS}(?:def|class|function\*?|func|fn|struct|enum|trait|interface|type|module|"
        rf"namespace|object|record|protocol|mod|union)\s+(?:\([^)]*\)\s*)?{_NAME}"
    ),
    re.compile(rf"^{_MODS}(?:const|let|var|val|static)\s+(?:mut\s+)?{_NAME}\s*[:=]"),
    re.compile(rf"^{_NAME}\s*(?::[^=]+)?=(?!=)"),
    re.compile(
        rf"^\s+{_MODS}(?:get\s+|set\s+|\*\s*)?{_NAME}\s*(?:<[^>]*>)?\([^;]*\)\s*(?::[^{{]+)?\{{\s*$"
    ),
    re.compile(
        rf"^\s*{_MODS}(?:[\w<>\[\],.*&:?]+\s+)+[*&]?{_NAME}\s*\([^;]*\)?\s*"
        r"(?:const|throws .*)?\{?\s*$"
    ),
]


@dataclass(frozen=True)
class Definition:
    name: str
    line: int
    column: int
    end: int
    """The line after its last one."""
    head: str
    """Its first lines, up to where the body starts, without spaces."""


@dataclass(frozen=True)
class Changed:
    """A name whose users the change may reach."""

    path: str
    name: str
    at: Position
    strong: bool
    """Its users almost surely notice: it is gone, or it is called another way."""


def definitions(text: str) -> list[Definition]:
    """What a file defines, told from the shape of its lines in most languages."""
    lines = text.split("\n")
    starts: list[tuple[int, int, str, int]] = []
    for number, line in enumerate(lines):
        if len(line) > 400 or not line.strip() or line.lstrip().startswith(("#", "//", "*", "@")):
            continue
        for pattern in _DEFINITIONS:
            if (found := pattern.match(line)) and found["name"] not in _NOT_NAMES:
                depth = len(line) - len(line.lstrip())
                starts.append((number, depth, found["name"], found.start("name")))
                break
    return [
        Definition(name, number, column, _end(lines, number, depth), _head(lines, number))
        for number, depth, name, column in starts
    ]


def _end(lines: list[str], start: int, depth: int) -> int:
    """Where a block ends: before the next line that is indented no more than its first."""
    closing = re.compile(r"\s*[)\]}]+[;,)]*\s*(?:->.*|:.*)?[:{]?\s*$")
    for number in range(start + 1, len(lines)):
        line = lines[number]
        if line.strip() and len(line) - len(line.lstrip()) <= depth:
            return number + 1 if closing.match(line) else number
    return len(lines)


def _head(lines: list[str], start: int) -> str:
    text, open_ = "", 0
    for line in lines[start : start + 20]:
        text += line
        open_ += sum(line.count(c) for c in "([") - sum(line.count(c) for c in ")]")
        if open_ <= 0:
            break
    return re.sub(r"\s+", "", text)


def _is_call(head: str) -> bool:
    return "(" in head.split("=", 1)[0]


def changed_names(file: FileChange) -> list[Changed]:
    """Definitions in the old text that the change removes, or makes different."""
    if file.old is None:
        return []
    old, new = file.old.split("\n"), (file.new or "").split("\n")
    before = definitions(file.old)
    after: dict[str, list[Definition]] = {}
    for definition in definitions(file.new or ""):
        after.setdefault(definition.name, []).append(definition)
    touched: set[int] = set()
    for kind, a, b, _, _ in SequenceMatcher(None, old, new, autojunk=len(old) > 3000).get_opcodes():
        if kind == "insert":
            touched |= {a - 1, a} if 0 < a < len(old) else set()
        elif kind != "equal":
            touched |= set(range(a, b))
    found: list[Changed] = []
    for definition in before:
        lines = touched & set(range(definition.line, definition.end))
        if not lines:
            continue
        inner = [d for d in before if definition.line < d.line < definition.end]
        own = lines - {n for d in inner for n in range(d.line, d.end)}
        at = Position(definition.line, definition.column)
        heads = [d.head for d in after.get(definition.name, [])]
        if not heads:
            found.append(Changed(file.path, definition.name, at, strong=True))
        elif definition.head not in heads and _is_call(definition.head):
            strong = not any(_still_fits(definition.head, head) for head in heads)
            found.append(Changed(file.path, definition.name, at, strong))
        elif own and (definition.head not in heads or _answer_changed(old, new, own)):
            found.append(Changed(file.path, definition.name, at, strong=False))
    return list({change.name: change for change in reversed(found)}.values())[::-1]


def _still_fits(old: str, new: str) -> bool:
    """Whether calls made for the old parameters still work: only optional ones were added."""
    had, has = _parameters(old), _parameters(new)
    names = [_parameter_name(p) for p in has[: len(had)]]
    return names == [_parameter_name(p) for p in had] and all(
        "=" in extra or "?:" in extra or extra.startswith(("*", "...")) for extra in has[len(had) :]
    )


def _parameters(head: str) -> list[str]:
    inside = head[head.find("(") + 1 :]
    parts, depth = [""], 0
    for letter in inside:
        if letter in ")]}>" and depth == 0 and letter == ")":
            break
        depth += (letter in "([{") - (letter in ")]}")
        if letter == "," and depth == 0:
            parts.append("")
        else:
            parts[-1] += letter
    return [part for part in parts if part]


def _parameter_name(parameter: str) -> str:
    return re.split(r"[:=?]", parameter)[0]


def _answer_changed(old: list[str], new: list[str], lines: set[int]) -> bool:
    """Whether what it gives back may be different, going by the lines that are changed."""
    kept = {line.strip() for line in new}
    answer = re.compile(r"\b(return|yield|raise|throw)\b|=>|^\s*[\w$]+\s*[:=]")
    return any(answer.search(old[n]) and old[n].strip() not in kept for n in lines if n < len(old))


async def find(root: Path, files: Sequence[FileChange], covered: set[str]) -> list[Found]:
    """Files outside `covered` that use what this change makes different.

    `root` is the safe copy. `covered` are paths that the plan changes, in lower case.
    """
    names = [
        name
        for file in files
        if not file.source
        for name in await asyncio.to_thread(changed_names, file)
    ]
    if not names:
        return []
    texts = {file.path: file.old for file in files if file.old is not None}
    here = covered | {file.path.casefold() for file in files}
    places: dict[str, dict[int, tuple[Label, str]]] = {}
    languages = {lsp.language_of(name.path) for name in names}
    for language in languages:
        mine = [name for name in names if lsp.language_of(name.path) == language]
        try:
            if not language:
                raise NoServer
            used = await lsp.who_uses(
                root,
                language,
                {p: t for p, t in texts.items() if lsp.language_of(p) == language},
                [(name.path, name.at) for name in mine],
            )
            sure = True
        except NoServer:
            used = [await asyncio.to_thread(_search, root, name) for name in mine]
            sure = False
        for name, found in zip(mine, used, strict=True):
            label: Label = "Found in code" if sure and name.strong else "Maybe"
            for place in found:
                if place.path.casefold() not in here:
                    known = places.setdefault(place.path, {})
                    if known.get(place.line, ("Maybe", ""))[0] == "Maybe":
                        known[place.line] = (label, name.name)
    return await asyncio.to_thread(lambda: list(_by_file(root, places))[:MAX_FILES])


def _by_file(root: Path, places: dict[str, dict[int, tuple[Label, str]]]) -> Iterator[Found]:
    tracked = _tracked(root)
    ranked = sorted(places.items(), key=lambda item: (not _sure(item[1]), item[0]))
    for path, lines in ranked:
        if path not in tracked:
            continue  # installed packages and build output
        try:
            text = (root / path).read_text("utf-8", "replace").split("\n")
        except OSError:
            continue
        names = list(dict.fromkeys(name for _, name in lines.values()))
        yield Found(
            id=path,
            path=path,
            name=", ".join(names[:4]),
            lines=[(n, text[n - 1].strip()[:160]) for n in sorted(lines)[:6] if n <= len(text)],
            label="Found in code" if _sure(lines) else "Maybe",
        )


def _sure(lines: dict[int, tuple[Label, str]]) -> bool:
    return any(label == "Found in code" for label, _ in lines.values())


def _tracked(root: Path) -> set[str]:
    listed = git(root, "ls-files", "-z", check=False, here_only=True)
    return set(listed.decode("utf-8", "replace").split("\0"))


def _search(root: Path, name: Changed) -> list[Place]:
    """Lines that use the name as a whole word, in files of the same family."""
    if len(name.name) < 3:
        return []
    family = _family(name.path)
    kinds = [f":(glob)**/*{suffix}" for suffix in family]
    try:
        out = git(
            root,
            *("grep", "-n", "-I", "-w", "-F", "-z", "-e", name.name, "--", *kinds),
            check=False,
            here_only=True,
        )
    except GitError:
        return []
    places: list[Place] = []
    word = re.compile(rf"(?<![\w$]){re.escape(name.name)}(?![\w$])")
    for line in out.decode("utf-8", "replace").split("\n"):
        parts = line.split("\0")
        if len(parts) == 3 and _is_code(parts[2], word):
            places.append(Place(parts[0], int(parts[1])))
    outside = [place for place in places if place.path != name.path]
    return outside if len(outside) <= TOO_COMMON else []


def _is_code(line: str, word: re.Pattern[str]) -> bool:
    """The name is there once comments and plain strings are taken away."""
    bare = line.lstrip()
    if bare.startswith(("#", "//", "*", "/*", "--", "<!--")):
        return False
    bare = re.sub(r"\"[^\"{]*\"|'[^'{]*'", "''", bare)
    bare = re.split(r"\s//|\s#\s", bare)[0]
    return word.search(bare) is not None


def _family(path: str) -> tuple[str, ...]:
    suffix = Path(path).suffix.lower()
    for family in (
        (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs", ".vue", ".svelte"),
        (".c", ".h", ".cc", ".cpp", ".hpp", ".cxx", ".m", ".mm"),
        (".java", ".kt", ".kts", ".scala", ".groovy"),
        (".py", ".pyi", ".pyx"),
        (".cs", ".razor", ".cshtml", ".vb"),
    ):
        if suffix in family:
            return family
    return (suffix,) if suffix else ("",)
