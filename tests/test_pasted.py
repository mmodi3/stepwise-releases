"""A pasted plan becomes boxes at once, and the agent only fills the gaps."""

import asyncio
from pathlib import Path

import pytest

from conftest import CHECK, begin, quiet, run_git, serving, until
from stepwise_app import pasted
from stepwise_app.engine import Refused, new_task, read_plan
from stepwise_app.models import Repo
from stepwise_app.safe_copy import open_repo

PLAN = """# Greet people nicely

## Context
The greeting is too short. Things we know:
1. it says hi
2. nobody likes it

## Decisions
- Say `hello`, not hey

## Open questions
- Which mark ends a shout?

## Plan
1. **Change the greeting** in `app.py` and its test in `test_app.py`.
   - keep it short
   ```python
   # 1. not a step
   return 'hello'
   ```
2. Add a shout - in shout.py. Needs step 1.
3. Write about it in docs\\shout.md

## Risks
- none
"""


def shape(text: str) -> list[tuple[str, list[int]]]:
    return [(step.title, step.needs) for step in pasted.read(text).steps]


def test_a_whole_plan_is_read() -> None:
    plan = pasted.read(PLAN)
    first = "Change the greeting in app.py and its test in test_app.py"
    assert [(s.title, s.paths, s.needs) for s in plan.steps] == [
        (first, ["app.py", "test_app.py"], []),
        ("Add a shout", ["shout.py"], [0]),
        ("Write about it in docs\\shout.md", ["docs/shout.md"], [1]),
    ]
    assert "keep it short" in plan.steps[0].note and "# 1. not a step" in plan.steps[0].note
    assert "Risks" not in plan.steps[2].note
    assert plan.decisions == ["Say hello, not hey"]
    assert plan.questions == ["Which mark ends a shout?"]


CASES: list[tuple[str, list[tuple[str, list[int]]]]] = [
    (
        "## Step 1: Add limits\nin limits.py\n\n## Step 2: Use them\n- a\n- b\n## Testing\n- x",
        [("Add limits", []), ("Use them", [0])],
    ),
    ("Please:\n- [x] old thing\n- [ ] add a\n- [ ] add b", [("add a", []), ("add b", [0])]),
    (
        "Do (1) limits.py with LIMIT. (2) rules.py uses it. (3) api.py. (4) web.py. "
        "Steps 3 and 4 need step 2.",
        [
            ("limits.py with LIMIT", []),
            ("rules.py uses it", [0]),
            ("api.py", [1]),
            ("web.py", [1]),
        ],
    ),
    (
        "**Step 1:** Model\n**Step 2:** View, after step 1\n**Step 3:** Docs, after step 1",
        [("Model", []), ("View, after step 1", [0]), ("Docs, after step 1", [0])],
    ),
    (
        "# Phase one\n1. Make a\n2. Make b\n# Phase two\n1. Make c\n2. Make d",
        [("Make a", []), ("Make b", [0]), ("Make c", [1]), ("Make d", [2])],
    ),
    ("## Database\nAdd a table.\n\n## Page\nShow it.", [("Database", []), ("Page", [0])]),
    # Steps that need each other cannot both be right, so the last one said is left out.
    (
        "1. Make a, needs step 2\n2. Make b, needs step 1",
        [("Make a, needs step 2", [1]), ("Make b, needs step 1", [])],
    ),
]


@pytest.mark.parametrize(("text", "expected"), CASES)
def test_many_ways_to_write_a_plan(text: str, expected: list[tuple[str, list[int]]]) -> None:
    assert shape(text) == expected


@pytest.mark.parametrize(
    "text",
    ["Add a refund limit", "Fix it.\n\nIt broke in 2.1 and 3.", "Why?\n- no idea", "", "```\n1. a"],
)
def test_plain_words_are_no_plan(text: str) -> None:
    assert not pasted.read(text).is_plan
    with pytest.raises(Refused):
        read_plan(text)


def test_paths_stay_inside_and_hidden_letters_go() -> None:
    plan = pasted.read("1. Change ../../evil.py and C:\\x\\y.py\n2. See a.com/b.py, src/a.py\u202e")
    assert plan.steps[0].paths == []
    assert "src/a.py" in plan.steps[1].paths
    assert "\u202e" not in plan.steps[1].title
    with pytest.raises(Refused, match="60 steps"):
        read_plan("\n".join(f"{n}. step {n} of it" for n in range(1, 99)))


def test_ids_are_free_and_never_stepwises_own(repo: Path, tmp_path: Path) -> None:
    names = ["Check", "Goal", "Same thing", "Same thing", "Files of it", "日本語です"]
    plan = pasted.read("\n".join(f"{n}. {name}" for n, name in enumerate(names, 1)))
    task = new_task(tmp_path, open_repo(repo), Repo(path=str(repo)), "x", plan)
    ids = [step.id for step in task.code()]
    assert ids == ["check-2", "goal-2", "same-thing", "same-thing-2", "my-files-of-it", "step"]


def test_boxes_are_there_before_the_agent_and_it_asks_only_about_the_gap(
    tmp_path: Path, repo: Path
) -> None:
    async def run() -> None:
        async with serving(tmp_path / "home") as service:
            work = begin(service, repo, PLAN, CHECK, read_plan(PLAN))
            task = work.task
            assert task.title == "Greet people nicely"
            assert len(task.code()) == 3 and task.chat == ""  # no agent has run yet
            work.start()
            question = next(step for step in task.steps if step.question)
            assert question.status == "waiting"
            work.answer(question.id, "!")
            await until(lambda: quiet(work) and any(s.type == "code" for s in task.waiting()))
            first = task.waiting()[0]
            assert first.pasted and first.title.startswith("Change the greeting")
            # The agent loosened the order. It could not rename, drop or overrule the rest.
            assert task.code()[2].needs == []
            assert task.code()[2].title.startswith("Write about it")
            said = "\n".join(line.text for line in task.lines if line.who == "agent")
            assert "from the person's own plan" in said and "is the person's own" in said

    asyncio.run(run())


def test_a_plan_can_be_pasted_into_the_chat(tmp_path: Path, repo: Path) -> None:
    async def run() -> None:
        async with serving(tmp_path / "home") as service:
            work = begin(service, repo, "hello")
            await until(lambda: quiet(work))
            with pytest.raises(Refused):
                work.paste("no plan")
            work.paste(PLAN)
            assert len(work.task.code()) == 3
            assert run_git(repo, "status", "--porcelain") == ""
            work.stop()

    asyncio.run(run())
