"""Reads a plan the person pasted. No agent is needed, so its boxes are there at once."""

import re
from dataclasses import dataclass, field

from stepwise_app.agent_tools import OURS
from stepwise_app.models import Step, Task
from stepwise_app.safe_copy import hides_text

MAX_STEPS = 60

_DASH = r"\u2013\u2014-"
_HEADING = re.compile(r"^ {0,3}(#{1,6})\s+(.*?)\s*#*$")
_BOLD = re.compile(r"^\*\*([^*]+?)\*\*:?$")
_STEP_HEADING = re.compile(
    rf"^(?:step|task|phase|part)?\s*#?(\d{{1,3}})\s*[.):{_DASH}]\s*(.+)$", re.IGNORECASE
)
_ITEM = re.compile(
    r"^ *(?:\*\*)?(?:(?:step|task)\s+(?P<word>\d{1,3})(?:\*\*)?\s*"
    rf"[.):{_DASH}]+(?:\*\*)?|(?P<number>\d{{1,3}})[.)]|"
    r"\((?P<bracket>\d{1,3})\)|(?P<bullet>[-*+\u2022]))\s+(?P<text>\S.*)$",
    re.IGNORECASE,
)
_FENCE = re.compile(r"\s*(```|~~~)")
_BOX = re.compile(r"^\[([ xX])\]\s+")
_INLINE = re.compile(r"(?<!\w)\((\d{1,2})\)\s+")
_NOT_STEPS = re.compile(
    r"\b(context|background|overview|summary|goals?|non-goals?|motivation|why|problem|scope|"
    r"not doing|risks?|notes?|assumptions?|verification|verify|testing|test plan|how to test|"
    r"acceptance|references?|links|rollback|rollout|requirements|constraints?)\b",
    re.IGNORECASE,
)
_PLAN = re.compile(r"\b(steps?|tasks?|todo|plan|changes|implementation)\b", re.IGNORECASE)
_DECISIONS = re.compile(r"^(key |design )?decisions?( made)?$", re.IGNORECASE)
_QUESTIONS = re.compile(
    r"^(open |unresolved |remaining )?(questions?|decisions? needed|unknowns|tbd)$", re.IGNORECASE
)
_PATH = re.compile(
    r"(?<![\w/\\.:@-])((?:[\w.-]+/)*[\w-][\w.-]*\.[A-Za-z][A-Za-z0-9]{0,7})(?![\w/(])"
)
_KINDS = frozenset(
    "py pyi js jsx ts tsx mjs cjs mts cts json toml yaml yml md rst txt ini cfg html css scss vue "
    "svelte go rs c h cc cpp hpp cs java kt rb php sh ps1 bat sql xml gradle lock proto swift "
    "scala ex exs erl lua r dart tf".split()
)
_LIST = r"#?\d{1,3}(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+|\s*&\s*)(?:step\s+)?#?\d{1,3})*"
_NEED = r"(?:needs?|depends? on|requires?|builds? on|comes? after)"
_NEEDS = re.compile(rf"(?:{_NEED}|after|blocked by)\s+(?:steps?|tasks?)\s+({_LIST})", re.IGNORECASE)
_SAID_OF = re.compile(
    rf"steps?\s+({_LIST})\s+(?:each\s+|all\s+|both\s+)?{_NEED}\s+steps?\s+({_LIST})", re.IGNORECASE
)


@dataclass
class Item:
    number: int
    title: str
    note: str
    paths: list[str]
    needs: list[int] = field(default_factory=list[int])
    """Places in the plan, from 0."""


@dataclass
class Pasted:
    steps: list[Item]
    decisions: list[str]
    questions: list[str]

    @property
    def is_plan(self) -> bool:
        return len(self.steps) > 1


@dataclass
class _Raw:
    kind: str
    number: int
    indent: int
    lines: list[str]
    section: str


def read(text: str) -> Pasted:
    """The steps, decisions and open questions in the text. Few or none if it is no plan."""
    found = _blocks(text.replace("\r\n", "\n").expandtabs(4).split("\n"))
    for kind in ("heading", "number", "bullet", "title"):
        steps = [raw for raw in found if raw.kind == kind and _is_step(raw)]
        if steps:
            level = min(raw.indent for raw in steps)
            steps = [raw for raw in steps if raw.indent == level]
        if kind == "bullet" and any(_PLAN.search(raw.section) for raw in steps):
            steps = [raw for raw in steps if _PLAN.search(raw.section)]
        if len(steps) > 1:
            break
    else:
        steps = _inline(text)
    listed = [raw for raw in found if raw.kind in ("bullet", "number")]
    plan = Pasted(
        [item for raw in steps if (item := _item(raw)) is not None],
        [_plain(" ".join(raw.lines)) for raw in listed if _DECISIONS.match(raw.section)],
        [_plain(" ".join(raw.lines)) for raw in listed if _QUESTIONS.match(raw.section)],
    )
    if len(plan.steps) <= MAX_STEPS:  # more are refused anyway
        _link(plan, text)
    return plan


def _is_step(raw: _Raw) -> bool:
    section = raw.lines[0] if raw.kind == "title" else raw.section
    if _DECISIONS.match(section) or _QUESTIONS.match(section):
        return False
    return raw.kind == "heading" or not _NOT_STEPS.search(section)


def _blocks(lines: list[str]) -> list[_Raw]:
    """Every heading and list item, each with the lines below it that are part of it."""
    found: list[_Raw] = []
    open_: list[tuple[int, _Raw]] = []  # (depth, block). Headings are below zero.
    section, fenced = "", False
    for line in lines:
        fence = _FENCE.match(line) is not None
        fenced = fenced != fence
        plain = not fenced and not fence
        heading = (_HEADING.match(line) or _BOLD.match(line.strip())) if plain else None
        item = _ITEM.match(line) if plain and heading is None else None
        indent = len(line) - len(line.lstrip())
        depth = indent
        if heading is not None:
            depth = (len(heading[1]) if heading.re is _HEADING else 7) - 8
        if heading is not None or item is not None:
            open_ = [(d, raw) for d, raw in open_ if d < depth]
        elif plain and line.strip() and not indent and found and not found[-1].lines[-1].strip():
            # After an empty line, words at the margin belong to the heading, not to the list.
            open_ = [(d, raw) for d, raw in open_ if d < 0]
        for _, above in open_:
            above.lines.append(line)
        raw = None
        if heading is not None:
            words = _plain(heading[heading.re.groups])
            if step := _STEP_HEADING.match(words):
                raw = _Raw("heading", int(step[1]), 0, [step[2]], "")
            else:
                section = words.rstrip(": ")
                raw = _Raw("title", 0, depth, [section], "")
        elif item is not None:
            number = item["word"] or item["number"] or item["bracket"]
            kind = "number" if number else "bullet"
            raw = _Raw(kind, int(number or 0), indent, [item["text"]], section)
        if raw is not None:
            found.append(raw)
            open_.append((depth, raw))
    return found


def _inline(text: str) -> list[_Raw]:
    """(1) this (2) that, all in one piece."""
    marks = list(_INLINE.finditer(text))
    if len(marks) < 2 or [int(m[1]) for m in marks] != list(range(1, len(marks) + 1)):
        return []
    ends = [m.start() for m in marks[1:]] + [len(text)]
    return [
        _Raw("number", int(m[1]), 0, [text[m.end() : end].strip()], "")
        for m, end in zip(marks, ends, strict=True)
    ]


def _plain(text: str) -> str:
    """Without Markdown's marks, and without letters nobody can see."""
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\*\*|`", "", text)
    text = re.sub(r"(?<!\w)([*_])(\S.*?)\1(?!\w)", r"\2", text)
    text = "".join(letter for letter in text if letter in "\n\t" or not hides_text(letter))
    return " ".join(text.split())


def _item(raw: _Raw) -> Item | None:
    first = raw.lines[0]
    if box := _BOX.match(first):
        if box[1] in "xX":  # already done
            return None
        first = first[box.end() :]
    words = _plain(first)
    title = re.split(rf"(?<=[.!?;])\s+|\s+[{_DASH}]+\s+", words, maxsplit=1)[0]
    if len(title) < 4 or _PATH.fullmatch(title):
        title = words
    if len(title) > 100 and ": " in title[:100]:
        title = title.split(": ", 1)[0]
    title = title.rstrip(".;: ")
    if len(title) > 100:
        title = title[:97].rsplit(" ", 1)[0] + "..."
    if not title:
        return None
    note = "\n".join([first, *raw.lines[1:]]).strip()[:8000]
    return Item(raw.number, title, note, _paths(note))


def _paths(text: str) -> list[str]:
    found: list[str] = []
    for match in _PATH.finditer(text.replace("\\", "/")):
        path = match[1].removeprefix("./")
        if path.rsplit(".", 1)[1].lower() in _KINDS and ".." not in path.split("/"):
            found.append(path)
    return list(dict.fromkeys(found))[:30]


def _numbers(text: str) -> list[int]:
    return [int(number) for number in re.findall(r"\d+", text)]


def _link(plan: Pasted, text: str) -> None:
    """What the plan says each step needs. Where it says nothing, the step before it."""
    steps = plan.steps
    said: dict[int, list[int]] = {}

    def places(numbers: str, before: int) -> list[int]:
        """Numbers can start again in each part of a plan: the nearest one above is meant."""
        found: list[int] = []
        for number in _numbers(numbers):
            same = [at for at, item in enumerate(steps) if item.number == number]
            above = [at for at in same if at < before]
            found += above[-1:] or same[:1]
        return found

    for match in _SAID_OF.finditer(text):
        for at in places(match[1], len(steps)):
            said.setdefault(at, []).extend(places(match[2], at))
    for at, item in enumerate(steps):
        for match in _NEEDS.finditer(_SAID_OF.sub("", item.note)):
            said.setdefault(at, []).extend(places(match[1], at))

    def reaches(start: int, target: int) -> bool:
        seen, todo = set[int](), [start]
        while todo:
            if (now := todo.pop()) == target:
                return True
            if now not in seen:
                seen.add(now)
                todo += steps[now].needs
        return False

    def need(at: int, other: int) -> None:
        if other != at and other not in steps[at].needs and not reaches(other, at):
            steps[at].needs.append(other)

    for at, needed in said.items():
        for other in needed:
            need(at, other)
    for at in range(1, len(steps)):
        if at not in said:
            need(at, at - 1)


def add(task: Task, plan: Pasted) -> list[Step]:
    """The boxes of a pasted plan, added to the task."""
    line = task.lines[-1].id if task.lines else 0

    def free(text: str) -> str:
        base = re.sub(r"[^a-z0-9]+", "-", text.lower())[:30].strip("-") or "step"
        if base.startswith("files-"):
            base = "my-" + base
        id, number = base, 2
        while task.step(id) is not None or id in (*task.dropped, *OURS):
            id, number = f"{base}-{number}", number + 1
        return id

    for words, asked in [(w, False) for w in plan.decisions] + [(w, True) for w in plan.questions]:
        short = words if len(words) <= 70 else words[:67].rsplit(" ", 1)[0] + "..."
        task.steps.append(
            Step(
                id=free(f"d-{words[:24]}"),
                type="decision",
                title=short,
                status="waiting" if asked else "done",
                question=words if asked else "",
                answer="" if asked else words,
                pasted=True,
                line=line,
            )
        )
    made: list[Step] = []
    for item in plan.steps:
        step = Step(
            id=free(item.title),
            type="code",
            title=item.title,
            note=item.note,
            paths=item.paths,
            pasted=True,
            line=line,
        )
        task.steps.append(step)
        made.append(step)
    for step, item in zip(made, plan.steps, strict=True):
        step.needs = [made[other].id for other in item.needs]
    return made


def told(made: list[Step]) -> str:
    """What the agent hears about boxes that are there already."""
    listed = "\n".join(
        f"- {step.id}: {step.title} (files: {', '.join(step.paths) or 'not named'}; "
        f"needs: {', '.join(step.needs) or 'nothing'})"
        for step in made
    )
    return (
        "The person pasted a full plan. Stepwise has made these boxes from it already:\n"
        f"{listed}\n"
        "Read what you need of the repo and compare. With `plan`, fill in the files of each step "
        "and correct what it needs: the order is only a guess where the plan does not say it. "
        "Keep the words of the plan, and do not split or drop its steps. Add a step only if the "
        "plan cannot work without it. Ask with `decision` only about a real gap: something the "
        "plan leaves open or that does not fit the repo, and that would change the code. If there "
        "is no gap, ask nothing and end your turn."
    )
