"""`stepwise-app status` and `tasks`: they read the data folder and change nothing."""

import json
import os
from pathlib import Path

import pytest

from stepwise_app import cli, status
from stepwise_app.models import Outcome, PullRequest, Step, Task
from stepwise_app.safe_copy import home
from stepwise_app.store import Store
from stepwise_app.window import lock


def made(id: str, repo: Path, created: float, **more: object) -> Task:
    body: dict[str, object] = {
        "id": id,
        "repo": str(repo),
        "title": f"Task {id}",
        "created": created,
        "base": "b0",
        "commits": ["b0"],
        "branch": f"stepwise/{id}",
        "copy_path": str(repo / "copy"),
    }
    return Task.model_validate({**body, **more})


def busy_task(repo: Path) -> Task:
    """A task with a passed step, a waiting step, a failed check and decisions."""
    output = "\n".join(f"line {n}" for n in range(30)) + "\nFAILED test_upload"
    return made(
        "abc123",
        repo,
        100,
        auto=True,
        started=True,
        check="npm test",
        commits=["b0", "c1"],
        applied="b0",
        pr=PullRequest(
            title="t",
            body="",
            branch="stepwise/abc",
            remote="origin",
            base="main",
            commit="c1",
            pushed="",
        ),
        steps=[
            Step(
                id="goal",
                type="goal",
                status="done",
                title="Retry uploads",
                note="Add a retry to uploads",
            ),
            Step(
                id="how",
                type="decision",
                status="done",
                title="Backoff",
                question="Which backoff?",
                options=["fixed", "exponential"],
                answer="exponential",
            ),
            Step(
                id="limit",
                type="decision",
                status="waiting",
                title="Limit",
                question="How many tries?",
                options=["3", "5"],
            ),
            Step(
                id="one",
                type="code",
                status="done",
                title="Add retry",
                outcome=Outcome(result="passed"),
            ),
            Step(id="two", type="code", status="waiting", title="Use it", needs=["one"]),
            Step(
                id="three",
                type="code",
                status="failed",
                title="Tests",
                needs=["one"],
                outcome=Outcome(result="failed", output=output),
            ),
            Step(id="four", type="code", status="planned", title="Docs", needs=["two", "gone"]),
        ],
    )


@pytest.fixture
def stored(tmp_path: Path) -> tuple[Path, Path]:
    """Two repos with tasks, saved the way the app saves them."""
    mine, other = tmp_path / "mine", tmp_path / "other"
    mine.mkdir()
    other.mkdir()
    store = Store(home() / "stepwise.db")
    store.save(made("old111", mine, 10), "new")
    store.save(busy_task(mine), "new")
    store.save(made("zzz999", other, 50), "new")
    store.close()
    return mine, other


def snapshot(folder: Path) -> dict[str, tuple[int, int]]:
    return {
        entry.name: (entry.stat().st_mtime_ns, entry.stat().st_size) for entry in os.scandir(folder)
    }


def test_status_as_json(stored: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    mine, _ = stored
    before = snapshot(home())
    assert cli.main(["status", "--repo", str(mine), "--json"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert snapshot(home()) == before  # nothing written, and no lock taken
    assert not cli.is_open()
    assert shown["id"] == "abc123" and shown["goal"] == "Add a retry to uploads"
    assert shown["mode"] == "automatic"
    assert shown["counts"] == {
        "passed": 1,
        "kept": 0,
        "waiting": 1,
        "planned": 1,
        "failed": 1,
        "out": 0,
    }
    needs = [(need["step"], need["why"], need["number"]) for need in shown["needs_you"]]
    assert needs == [
        ("limit", "decision", None),
        ("two", "review", 2),
        ("three", "failed check", 3),
    ]
    failed = shown["needs_you"][2]["output"]
    assert len(failed) == status.OUTPUT_LINES and failed[-1] == "FAILED test_upload"
    assert shown["needs_you"][0]["options"] == ["3", "5"]
    assert [step["id"] for step in shown["steps"]] == [
        "how",
        "limit",
        "one",
        "two",
        "three",
        "four",
    ]
    four = shown["steps"][-1]
    assert (four["kind"], four["status"], four["needs"], four["result"]) == (
        "code",
        "planned",
        ["two"],
        None,
    )
    assert shown["decisions"] == [
        {"id": "how", "title": "Backoff", "question": "Which backoff?", "answer": "exponential"},
        {"id": "limit", "title": "Limit", "question": "How many tries?", "answer": ""},
    ]
    assert (shown["applied"], shown["applied_latest"]) == (True, False)
    assert (shown["branch"], shown["pushed"]) == ("stepwise/abc", False)
    assert set(shown) == {
        "id",
        "repo",
        "title",
        "goal",
        "created",
        "updated",
        "mode",
        "started",
        "finished",
        "paused",
        "commands",
        "baseline_failed",
        "needs_you",
        "counts",
        "steps",
        "decisions",
        "applied",
        "applied_latest",
        "branch",
        "pushed",
    }


@pytest.mark.usefixtures("stored")
def test_status_in_words(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["status", "--task", "abc"]) == 0
    out = capsys.readouterr().out
    assert "Mode: Automatic." in out
    assert 'Limit" needs your answer' in out.replace("Decision ", "")
    assert 'Step 2 "Use it" needs your review' in out
    assert 'Step 3 "Tests" failed its check' in out and "| FAILED test_upload" in out
    assert "  4. Docs: planned (needs step 2)" in out
    assert "Which backoff?: exponential" in out
    assert (
        "Applied to your folder: yes, an earlier version. Branch: stepwise/abc, not pushed." in out
    )


def test_which_task(stored: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    mine, _ = stored
    assert cli.main(["status", "--json"]) == 0  # the newest change of all
    assert json.loads(capsys.readouterr().out)["id"] == "zzz999"
    (mine / "sub").mkdir()
    assert cli.main(["status", "--repo", str(mine / "sub"), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["id"] == "abc123"
    assert cli.main(["status", "--task", "nope"]) == 1
    assert "No task 'nope'" in capsys.readouterr().err
    assert cli.main(["status", "--repo", str(mine.parent)]) == 1
    assert "No task for" in capsys.readouterr().err


def test_tasks(stored: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    mine, _ = stored
    assert cli.main(["tasks", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert [row["id"] for row in rows] == ["zzz999", "abc123", "old111"]
    busy = rows[1]
    assert (busy["done"], busy["steps"], busy["waiting"], busy["repo"]) == (1, 4, 2, str(mine))
    assert set(busy) == {"id", "repo", "title", "done", "steps", "waiting", "updated"}
    assert cli.main(["tasks", "--repo", str(mine)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert [line.split()[0] for line in out] == ["abc123", "old111"]
    assert "1/4 done, 2 waiting  mine  Task abc123" in out[0]


def test_while_the_app_is_open(
    stored: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    mine, _ = stored
    open_store = Store(home() / "stepwise.db")  # as the app holds it, with its side files
    try:
        with lock(home()):
            open_store.save(made("new000", mine, 200), "new")
            assert cli.main(["status", "--repo", str(mine), "--json"]) == 0
            assert json.loads(capsys.readouterr().out)["id"] == "new000"
            assert cli.is_open()
    finally:
        open_store.close()


def test_no_data_yet(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["tasks"]) == 0
    assert capsys.readouterr().out == "No tasks.\n"
    assert cli.main(["tasks", "--json"]) == 0
    assert capsys.readouterr().out == "[]\n"
    assert cli.main(["status"]) == 1
    assert "No tasks yet" in capsys.readouterr().err
    assert not (home() / "stepwise.db").exists()
