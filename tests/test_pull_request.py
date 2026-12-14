"""One pull request per change, against a bare repo on this computer. Nothing leaves it."""

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest

from conftest import begin, quiet, run_git, serving, until
from stepwise_app import pull_request
from stepwise_app.engine import Refused, Work
from stepwise_app.models import PullRequest


@pytest.fixture
def remote(tmp_path: Path, repo: Path) -> Path:
    """A bare repo that `repo` was pushed to."""
    bare = tmp_path / "there.git"
    run_git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    run_git(repo, "remote", "add", "origin", str(bare))
    run_git(repo, "config", "user.name", "Ann Example")
    run_git(repo, "config", "user.email", "ann@localhost")
    run_git(repo, "push", "-q", "origin", "main")
    return bare


def pr(branch: str = "hello", **more: Any) -> PullRequest:
    given: dict[str, Any] = {"title": "Say hello", "body": "It is nicer.", "remote": "origin"}
    given["base"] = "main"
    return PullRequest(branch=branch, **{**given, **more})


def after_the_steps(
    tmp_path: Path, repo: Path, then: Callable[[Work], Awaitable[None]], rest: bool = True
) -> None:
    """Runs `then` once both steps of the pretend agent are accepted and checked."""

    async def run() -> None:
        async with serving(tmp_path / "home") as service:
            work = begin(service, repo, "Change the greeting")
            await until(lambda: len(work.task.code()) == 2 and quiet(work))
            work.start()
            if rest:
                work.accept_rest()
                await until(
                    lambda: quiet(work) and all(s.status == "done" for s in work.task.code())
                )
            await then(work)

    asyncio.run(run())


def test_a_branch_first_and_a_push_only_when_pressed(
    tmp_path: Path, repo: Path, remote: Path
) -> None:
    async def then(work: Work) -> None:
        task = work.task
        box = task.step("pr")
        assert box is not None and box.status == "waiting" and box.needs == ["check"]
        (repo / "mine.txt").write_text("not saved")
        seen = await work.pr_view("", "")
        assert (seen["remote"], seen["base"], seen["branch"]) == (
            "origin",
            "main",
            "change-the-greeting",
        )
        assert seen["files"] == ["app.py", "shout.py", "test_app.py"]
        assert "- Add a shout" in seen["body"] and "- Say hello: hello" in seen["body"]
        assert seen["passed"] and not seen["conflict"] and seen["extra"] == []
        assert seen["author"] == "Ann Example <ann@localhost>"

        await work.make_pr(pr())
        made = task.pr
        assert made is not None and made.commit and not made.pushed
        assert run_git(remote, "branch", "--format=%(refname:short)") == "main"  # nothing was sent
        assert run_git(repo, "log", "--format=%an %ae %s", "main..hello") == (
            "Ann Example ann@localhost Say hello"
        )
        assert run_git(repo, "show", "hello:app.py").endswith("return 'hello'")
        # The person's folder is as it was.
        assert run_git(repo, "status", "--porcelain") == "?? mine.txt"
        assert run_git(repo, "branch", "--show-current") == "main"
        assert box.status == "waiting"

        with pytest.raises(Refused, match="another address"):
            await work.push_pr(made.commit, "https://elsewhere")
        with pytest.raises(Refused, match="not what you saw"):
            await work.push_pr("0" * 40, str(remote))
        await work.push_pr(made.commit, str(remote))
        assert run_git(remote, "rev-parse", "hello") == made.commit
        assert run_git(remote, "rev-parse", "main") == run_git(repo, "rev-parse", "main")
        assert box.status == "done"
        with pytest.raises(Refused, match="pushed already"):
            await work.push_pr(made.commit, str(remote))
        with pytest.raises(Refused, match="stay the same"):
            await work.make_pr(pr("other"))

        # A review comment opens the step it is about. Its new code becomes a second commit.
        step = await work.review("app.py:2 should say why. See also test_app.py")
        assert step == "greet" and work.task.redoing
        assert task.step("pr").status == "planned"  # pyright: ignore[reportOptionalMemberAccess]
        with pytest.raises(Refused, match="every step"):
            await work.make_pr(pr())
        await work.undo_redo()
        await work.propose_own("Mine", "", {"mine.py": (None, "x = 1\n")})
        await until(lambda: quiet(work) and box.status == "waiting")
        await work.make_pr(pr())
        again = task.pr
        assert again is not None
        assert run_git(repo, "rev-parse", "hello^") == made.commit
        (tmp_path / "clone").mkdir()
        run_git(tmp_path / "clone", "clone", "-q", str(remote), ".")
        (tmp_path / "clone" / "x").write_text("x")
        run_git(tmp_path / "clone", "checkout", "-q", "hello")
        run_git(tmp_path / "clone", "add", "x")
        run_git(tmp_path / "clone", "commit", "-q", "-m", "Someone else's")
        run_git(tmp_path / "clone", "push", "-q", "origin", "hello")
        there = run_git(remote, "rev-parse", "hello")
        with pytest.raises(Refused, match="has changed there"):
            await work.push_pr(again.commit, str(remote))
        assert run_git(remote, "rev-parse", "hello") == there  # theirs was not lost
        run_git(remote, "update-ref", "refs/heads/hello", made.commit)
        await work.push_pr(again.commit, str(remote))
        assert run_git(remote, "rev-parse", "hello") == again.commit
        assert run_git(remote, "rev-list", "--count", "main..hello") == "2"

        # Deleting the task leaves the branch.
        copy = work.copy.folder
        await work.close()
        work.copy.remove()
        assert not copy.exists() and run_git(repo, "rev-parse", "hello") == again.commit

    after_the_steps(tmp_path, repo, then)


def test_not_before_every_step_is_accepted(tmp_path: Path, repo: Path, remote: Path) -> None:
    async def then(work: Work) -> None:
        with pytest.raises(Refused, match="every step"):
            await work.make_pr(pr())
        assert not (await work.pr_view("", ""))["ready"]
        work.stop()

    after_the_steps(tmp_path, repo, then, rest=False)


def test_names_that_are_taken_or_dangerous(tmp_path: Path, repo: Path, remote: Path) -> None:
    async def then(work: Work) -> None:
        run_git(repo, "branch", "Taken")
        for name in (
            "main",
            "MAIN",
            "taken",
            "-f",
            "a b",
            "a..b",
            "x:y",
            "stepwise/x",
            "HEAD",
            "@",
        ):
            with pytest.raises(Refused):
                await work.make_pr(pr(name))
        with pytest.raises(Refused, match="no remote"):
            await work.make_pr(pr(remote="--mirror"))
        assert work.task.pr is None
        assert run_git(repo, "branch", "--format=%(refname:short)", "--list", "[!s]*").split() == [
            "Taken",
            "main",
        ]
        # Already there, but not here: the other side refuses, as it must be new.
        run_git(remote, "update-ref", "refs/heads/theirs", "main")
        await work.make_pr(pr("theirs"))
        made = work.task.pr
        assert made is not None
        with pytest.raises(Refused, match="already there"):
            await work.push_pr(made.commit, str(remote))

        # Another name before it is sent is fine. One the person has changed or opened is not.
        await work.make_pr(pr("second"))
        second = work.task.pr
        assert second is not None
        run_git(repo, "branch", "-f", "second", "main")
        with pytest.raises(Refused, match="changed by someone else"):
            await work.push_pr(second.commit, str(remote))
        with pytest.raises(Refused, match="could not be set"):
            await work.make_pr(pr("second"))
        await work.make_pr(pr("third"))
        run_git(repo, "switch", "-q", "third")
        with pytest.raises(Refused, match="is open in one of your folders"):
            await work.make_pr(pr("third", title="New words"))

    after_the_steps(tmp_path, repo, then)


def test_what_comes_along_and_what_conflicts_is_said(
    tmp_path: Path, repo: Path, remote: Path
) -> None:
    (repo / "extra.py").write_text("x = 1\n")
    run_git(repo, "add", "extra.py")
    run_git(repo, "commit", "-q", "-m", "Not pushed yet")

    async def then(work: Work) -> None:
        tree = run_git(repo, "rev-parse", "origin/main")
        (tmp_path / "c").mkdir()
        run_git(tmp_path / "c", "clone", "-q", str(remote), ".")
        (tmp_path / "c" / "app.py").write_text("def greet():\n    return 'moin'\n")
        run_git(tmp_path / "c", "commit", "-qam", "Theirs")
        run_git(tmp_path / "c", "push", "-q", "origin", "main")
        run_git(repo, "fetch", "-q")
        assert tree != run_git(repo, "rev-parse", "origin/main")
        seen = await work.pr_view("", "")
        assert [line.split(" ", 1)[1] for line in seen["extra"]] == ["Not pushed yet"]
        assert seen["conflict"]

    after_the_steps(tmp_path, repo, then)


def test_without_a_remote_it_is_a_branch_and_nothing_nags(tmp_path: Path, repo: Path) -> None:
    run_git(repo, "config", "user.name", "Ann Example")

    async def then(work: Work) -> None:
        box = work.task.step("pr")
        assert box is not None and box.status == "planned"
        with pytest.raises(Refused, match="name and email"):
            run_git(repo, "config", "user.email", "")
            await work.make_pr(pr(remote=""))
        run_git(repo, "config", "user.email", "ann@localhost")
        await work.make_pr(pr(remote=""))
        assert box.status == "done" and work.task.pr is not None
        with pytest.raises(Refused):
            await work.push_pr(work.task.pr.commit, "")

    after_the_steps(tmp_path, repo, then)


def test_lfs_files_are_not_sent_half(tmp_path: Path, repo: Path, remote: Path) -> None:
    (repo / ".gitattributes").write_text("shout.py filter=lfs\n")
    run_git(repo, "add", ".gitattributes")
    run_git(repo, "commit", "-q", "-m", "Big files")

    async def then(work: Work) -> None:
        await work.make_pr(pr())
        made = work.task.pr
        assert made is not None
        with pytest.raises(Refused, match="LFS"):
            await work.push_pr(made.commit, str(remote))

    after_the_steps(tmp_path, repo, then)


def test_addresses(repo: Path) -> None:
    assert pull_request.masked("https://ann:secret@host/x.git") == "https://host/x.git"
    for url, start in {
        "https://ann:secret@github.com/a/b.git": "https://github.com/a/b/compare/main...a%26b?",
        "git@github.com:a/b.git": "https://github.com/a/b/compare/main...a%26b?",
        "ssh://git@gitlab.example.com:22/a/b": "https://gitlab.example.com/a/b/-/merge_requests/new?",
        "https://bitbucket.org/a/b": "https://bitbucket.org/a/b/pull-requests/new?source=a%26b&",
        "C:/somewhere/b.git": "",
        "https://github.com/a/b?x=<script>": "https://github.com/a/b/compare/",
        "javascript:alert(1)//github": "",
        "https://git hub.com/a": "",
    }.items():
        run_git(repo, "remote", "add", "r", "x")
        run_git(repo, "config", "remote.r.url", url)
        made = pull_request.link(repo, pr("a&b", remote="r", title='"><b>'))
        assert made.startswith(start) and bool(made) == bool(start), (url, made)
        assert "secret" not in made and "<" not in made
        run_git(repo, "remote", "remove", "r")


def test_the_settings_choose_a_remote_and_base_only_when_none_is_given(
    tmp_path: Path, repo: Path, remote: Path
) -> None:
    run_git(repo, "branch", "release")
    run_git(repo, "push", "-q", "origin", "release")
    run_git(repo, "remote", "add", "backup", str(remote))
    run_git(repo, "fetch", "-q", "backup")

    async def then(work: Work) -> None:
        plain = await work.pr_view("", "")
        assert (plain["remote"], plain["base"]) == ("origin", "main")
        liked = await work.pr_view("", "", ("backup", "release"))
        assert (liked["remote"], liked["base"]) == ("backup", "release")
        asked = await work.pr_view("origin", "main", ("backup", "release"))
        assert (asked["remote"], asked["base"]) == ("origin", "main")
        unknown = await work.pr_view("", "", ("nowhere", "nothing"))
        assert (unknown["remote"], unknown["base"]) == ("origin", "main")

    after_the_steps(tmp_path, repo, then)
