"""The person's own review command: its settings, its words, and a real run of a small program."""

import asyncio
import json
import os
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from conftest import begin, child_pid, gone, quiet, run_git, serving, until
from stepwise_app import review_command
from stepwise_app.engine import Refused, Work
from stepwise_app.models import PullRequest
from stepwise_app.review_command import ReviewRefused, first_url, substitute
from stepwise_app.settings import DEFAULTS, PLACEHOLDERS, BadSetting, Settings, check

TITLE = "Say \"hello\" to  the {world} 'now' $HOME; rm -rf *"

TOOL = """\
import json, sys
words = sys.argv[1:]
body = open(words[-1], encoding="utf-8").read() if words and words[-1].endswith(".md") else ""
print(json.dumps({"words": words, "body": body, "cwd": __import__("os").getcwd()}))
print("Review posted: https://review.example/reviews/123, thanks.")
"""


def exists(path: str) -> bool:
    return os.path.exists(path)


def pr(**more: Any) -> PullRequest:
    given: dict[str, Any] = {"title": "Say hello", "body": "It is nicer.", "remote": ""}
    given |= {"branch": "hello", "base": "main", "commit": "c" * 40, **more}
    return PullRequest(**given)


# The settings


@pytest.mark.parametrize(
    "command",
    [
        [],
        ["my-review-tool"],
        ["my-review-tool", "submit", "--base", "{base}", "--description-file", "{body_file}"],
        ["my-review-tool", "publish", "--branch", "{branch}"],
        ["x", "{repo}", "{branch}", "{base}", "{commit}", "{remote}", "{title}", "{body_file}"],
        ["x", "{{branch}}", "{}", "{ branch }", "{0}", "a{b"],
        ["x"] * 64,
    ],
)
def test_a_good_command_is_kept(tmp_path: Path, command: list[str]) -> None:
    settings = Settings(tmp_path)
    assert settings.update({"review_command": command})["review_command"] == command


@pytest.mark.parametrize(
    ("command", "words"),
    [
        (["x", "{nope}"], "{nope}"),
        (["x", "--a={Branch}"], "{Branch}"),
        ("my-review-tool submit main", "list"),
        ([1], "strings"),
        ([None], "strings"),
        (["x", ""], "empty"),
        (["x"] * 65, "64"),
        (["x", "a\nb"], "line break"),
        (["x", "a\rb"], "line break"),
        (["x", "a\0b"], "NUL"),
        (["  ", "x"], "first word"),
        (["x" * 2001], "2000"),
    ],
)
def test_a_bad_command_is_refused_and_nothing_is_kept(
    tmp_path: Path, command: Any, words: str
) -> None:
    settings = Settings(tmp_path)
    with pytest.raises(BadSetting, match=words):
        settings.update({"review_command": command, "review_label": "Other"})
    assert settings.current()["review_label"] == DEFAULTS["review_label"]


def test_the_defaults() -> None:
    assert DEFAULTS["review_command"] == []
    assert DEFAULTS["review_label"] == "Publish review"
    assert DEFAULTS["review_timeout"] == 300


@pytest.mark.parametrize("seconds", [10, 300, 3600])
def test_a_timeout_in_bounds(seconds: int) -> None:
    assert check({"review_timeout": seconds}) == {"review_timeout": seconds}


@pytest.mark.parametrize("seconds", [9, 0, -5, 3601, 1.5, "60", True, None])
def test_a_timeout_out_of_bounds(seconds: Any) -> None:
    with pytest.raises(BadSetting, match="review_timeout"):
        check({"review_timeout": seconds})


@pytest.mark.parametrize("label", ["", "  ", 5, "two\nlines", "x" * 41])
def test_a_bad_label(label: Any) -> None:
    with pytest.raises(BadSetting, match="review_label"):
        check({"review_label": label})


def test_a_label_with_spaces_is_fine() -> None:
    assert check({"review_label": " Send for review "}) == {"review_label": "Send for review"}


def test_a_hand_edit_with_an_unknown_placeholder_costs_only_that_setting(tmp_path: Path) -> None:
    (tmp_path / "settings.json").write_text(
        json.dumps({"review_command": ["x", "{what}"], "review_label": "Go"})
    )
    values = Settings(tmp_path).current()
    assert values["review_command"] == [] and values["review_label"] == "Go"


# The words


def test_each_placeholder_is_filled_in() -> None:
    values = {
        "repo": "/r",
        "branch": "b",
        "base": "main",
        "commit": "abc",
        "remote": "origin",
        "title": "T",
        "body_file": "/tmp/f.md",
    }
    command = ["x", *(f"--{name}={{{name}}}" for name in values)]
    assert substitute(command, values) == ["x", *(f"--{k}={v}" for k, v in values.items())]


def test_braces_that_are_not_placeholders_stay_and_doubled_ones_are_one() -> None:
    values: dict[str, str] = dict.fromkeys(PLACEHOLDERS, "V")
    got = substitute(["{{branch}}", "{}", "{0}", "a{{b}}c", "{branch}{branch}"], values)
    assert got == ["{branch}", "{}", "{0}", "a{b}c", "VV"]


def test_a_value_is_never_filled_in_again() -> None:
    values: dict[str, str] = dict.fromkeys(PLACEHOLDERS, "")
    values["title"] = "{branch} {nope}"
    assert substitute(["{title}"], values) == ["{branch} {nope}"]


def test_the_first_address_is_found() -> None:
    assert first_url("none") is None
    assert first_url("http://no.example https://a.example/x?y=1.") == "https://a.example/x?y=1"
    assert (
        first_url("see (https://a.example/reviews/1) and https://b.example")
        == "https://a.example/reviews/1"
    )


# Running it


def after_the_branch(
    tmp_path: Path, repo: Path, then: Callable[[Work], Awaitable[None]], made: bool = True
) -> None:
    async def run() -> None:
        async with serving(tmp_path / "home") as service:
            work = begin(service, repo, "Change the greeting")
            await until(lambda: len(work.task.code()) == 2 and quiet(work))
            work.start()
            work.accept_rest()
            await until(lambda: quiet(work) and all(s.status == "done" for s in work.task.code()))
            if made:
                run_git(repo, "config", "user.name", "Ann Example")
                run_git(repo, "config", "user.email", "ann@localhost")
                await work.make_pr(
                    PullRequest(
                        title=TITLE, body="It is\nnicer. é", branch="hello", base="main", remote=""
                    )
                )
            await then(work)

    asyncio.run(run())


def tool(tmp_path: Path, source: str = TOOL) -> Path:
    file = tmp_path / "tool.py"
    file.write_text(source, "utf-8")
    return file


def test_a_real_run_gets_each_word_whole_and_the_text_in_a_file(tmp_path: Path, repo: Path) -> None:
    script = tool(tmp_path)

    async def then(work: Work) -> None:
        made = work.task.pr
        assert made is not None
        command = [
            sys.executable,
            str(script),
            "{title}",
            "--on={base}:{branch}:{commit}:{remote}|{repo}",
            "{body_file}",
        ]
        shown = await work.run_review_command(made.commit, command, 60)
        assert shown["code"] == 0 and not shown["timed_out"]
        assert shown["url"] == "https://review.example/reviews/123"
        assert shown["seconds"] >= 0
        said = json.loads(shown["output"].splitlines()[0])
        title, on, body_file = said["words"]
        assert title == TITLE  # one word, nothing was split or expanded
        assert on == f"--on=main:hello:{made.commit}:|{repo}"
        assert said["body"] == f"{TITLE}\n\nIt is\nnicer. é\n"
        assert said["cwd"] == str(repo)
        assert not exists(body_file) and not exists(os.path.dirname(body_file))
        # Their checkout is as it was, and the run is kept with the branch.
        assert run_git(repo, "branch", "--show-current") == "main"
        assert run_git(repo, "status", "--porcelain") == ""
        last = work.task.pr.review  # pyright: ignore[reportOptionalMemberAccess]
        assert last is not None and last.code == 0 and last.commit == made.commit
        assert last.url == shown["url"] and "review.example" in last.output

    after_the_branch(tmp_path, repo, then)


def test_a_failing_exit_code_is_an_answer(tmp_path: Path, repo: Path) -> None:
    script = tool(tmp_path, "import sys\nprint('no good', file=sys.stderr)\nsys.exit(3)\n")

    async def then(work: Work) -> None:
        made = work.task.pr
        assert made is not None
        shown = await work.run_review_command(made.commit, [sys.executable, str(script)], 60)
        assert shown["code"] == 3 and shown["url"] is None and "no good" in shown["output"]
        assert work.task.pr.review.code == 3  # pyright: ignore[reportOptionalMemberAccess]

    after_the_branch(tmp_path, repo, then)


def test_a_slow_command_is_stopped_with_what_it_started(tmp_path: Path) -> None:
    script = tool(
        tmp_path,
        "import subprocess, sys, time\n"
        "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "print('child', c.pid, flush=True)\n"
        "time.sleep(60)\n",
    )

    async def go() -> None:
        began = asyncio.get_running_loop().time()
        ran = await review_command.run([sys.executable, str(script)], tmp_path, pr(), 1.5)
        assert asyncio.get_running_loop().time() - began < 20
        assert ran.timed_out and "longer than 2 seconds" in ran.output
        assert ran.code != 0
        assert gone(child_pid(ran.output))

    asyncio.run(go())


def test_output_is_capped_to_its_end(tmp_path: Path) -> None:
    script = tool(
        tmp_path,
        "import sys\nsys.stdout.write('a' * 500_000 + ' the end https://x.example/last')\n",
    )

    async def go() -> None:
        ran = await review_command.run([sys.executable, str(script)], tmp_path, pr(), 60)
        assert len(ran.output) < 200_100 and ran.output.endswith("last")
        assert ran.url == "https://x.example/last"

    asyncio.run(go())


def test_secrets_are_not_given_back(tmp_path: Path) -> None:
    from stepwise_app import logs

    logs.add_secret("s3cret-token-value")
    script = tool(tmp_path, "print('key s3cret-token-value https://x.example/a')\n")

    async def go() -> None:
        ran = await review_command.run([sys.executable, str(script)], tmp_path, pr(), 60)
        assert "s3cret" not in ran.output and "<secret>" in ran.output

    asyncio.run(go())


def test_a_missing_program_is_named(tmp_path: Path, repo: Path) -> None:
    async def then(work: Work) -> None:
        made = work.task.pr
        assert made is not None
        for name in ("no-such-review-tool-xyz", str(tmp_path / "nope" / "tool"), "./nope"):
            with pytest.raises(Refused, match="not found") as refused:
                await work.run_review_command(made.commit, [name, "{branch}"], 60)
            assert repr(name) in str(refused.value)
        with pytest.raises(Refused, match="No review command"):
            await work.run_review_command(made.commit, [], 60)
        assert work.task.pr.review is None  # pyright: ignore[reportOptionalMemberAccess]

    after_the_branch(tmp_path, repo, then)


def test_a_program_that_is_not_runnable_is_not_found(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.write_text("x")
    plain.chmod(0o644)
    if sys.platform != "win32":
        with pytest.raises(ReviewRefused, match="not found"):
            review_command.program_for(str(plain), tmp_path)


def test_a_program_is_found_on_the_path_and_in_the_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if sys.platform == "win32":
        pytest.skip("programs there are .exe files")
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    program = bin_ / "my-review-tool"
    program.write_text("#!/bin/sh\necho hi\n")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_))
    assert review_command.program_for("my-review-tool", tmp_path) == str(program)
    assert review_command.program_for("bin/my-review-tool", tmp_path) == str(program)


# When it may run


def test_not_before_the_branch_is_made(tmp_path: Path, repo: Path) -> None:
    async def then(work: Work) -> None:
        with pytest.raises(Refused, match="Make the branch first"):
            await work.run_review_command("c" * 40, [sys.executable, "-c", "pass"], 60)

    after_the_branch(tmp_path, repo, then, made=False)


def test_not_when_the_branch_is_stale(tmp_path: Path, repo: Path) -> None:
    marker = tmp_path / "ran"
    command = [sys.executable, "-c", f"open({str(marker)!r}, 'w').close()"]

    async def then(work: Work) -> None:
        made = work.task.pr
        assert made is not None
        with pytest.raises(Refused, match="not what you saw"):
            await work.run_review_command("0" * 40, command, 60)

        run_git(repo, "branch", "-f", "hello", "main")  # someone else moved it
        with pytest.raises(Refused, match="changed by someone else"):
            await work.run_review_command(made.commit, command, 60)
        run_git(repo, "update-ref", "refs/heads/hello", made.commit)

        await work.propose_own("Mine", "", {"mine.py": (None, "x = 1\n")})  # newer code
        await until(lambda: quiet(work))
        assert made.source != work.task.head
        with pytest.raises(Refused, match="Update the branch"):
            await work.run_review_command(made.commit, command, 60)
        assert not marker.exists()  # it never ran

    after_the_branch(tmp_path, repo, then)


def test_the_route_runs_only_on_the_press_and_uses_the_settings(tmp_path: Path, repo: Path) -> None:
    script = tool(tmp_path)
    ours = [sys.executable, str(script), "{title}", "{body_file}"]

    async def go() -> None:
        async with serving(tmp_path / "home") as service:
            work = begin(service, repo, "Change the greeting")
            await until(lambda: len(work.task.code()) == 2 and quiet(work))
            work.start()
            work.accept_rest()
            await until(lambda: quiet(work) and all(s.status == "done" for s in work.task.code()))
            run_git(repo, "config", "user.name", "Ann Example")
            run_git(repo, "config", "user.email", "ann@localhost")
            headers = {"Authorization": f"Bearer {service.token}"}
            async with httpx.AsyncClient(base_url=service.origin, headers=headers) as web:
                base = f"/api/tasks/{work.task.id}/pr"
                made = {"title": "Hi", "body": "b", "branch": "hello", "remote": "", "base": "main"}
                assert (await web.post(base, json=made)).status_code == 200
                commit = work.task.pr.commit  # pyright: ignore[reportOptionalMemberAccess]
                # Setting nothing is a plain refusal.
                none = await web.post(f"{base}/review-command", json={"commit": commit})
                assert none.status_code == 409 and "No review command" in none.json()["error"]
                saved = await web.post("/api/settings", json={"values": {"review_command": ours}})
                assert saved.json()["values"]["review_command"] == ours
                bad = await web.post("/api/settings", json={"values": {"review_command": ["{x}"]}})
                assert bad.status_code == 400 and "{x}" in bad.json()["error"]
                assert work.task.pr.review is None  # pyright: ignore[reportOptionalMemberAccess]
                got = await web.post(f"{base}/review-command", json={"commit": commit})
                assert got.status_code == 200
                body = got.json()
                assert set(body) >= {"code", "output", "seconds", "url"}
                assert body["code"] == 0 and body["url"] == "https://review.example/reviews/123"
                # The agent has no way to change it: the route takes no command.
                other = await web.post(
                    f"{base}/review-command", json={"commit": commit, "command": ["x"]}
                )
                assert other.status_code == 200
                wrong = await web.post(f"{base}/review-command", json={"commit": "0" * 40})
                assert wrong.status_code == 409

    asyncio.run(go())
