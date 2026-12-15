"""`stepwise-app install-skill`, and the skill text it writes."""

import re
from pathlib import Path

import pytest

from stepwise_app import cli, pasted, skills


@pytest.fixture
def fake_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    assert Path.home() == tmp_path
    return tmp_path


CLAUDE = Path(".claude", "skills", "stepwise", "SKILL.md")
KIRO = Path(".kiro", "steering", "stepwise.md")


def test_both_are_written_with_their_folders(fake_home: Path, capsys: pytest.CaptureFixture[str]):
    assert cli.main(["install-skill", "--claude", "--kiro"]) == 0
    assert (fake_home / CLAUDE).read_text("utf-8") == skills.text("claude")
    assert (fake_home / KIRO).read_text("utf-8") == skills.text("kiro")
    out = capsys.readouterr().out
    assert f"Wrote {fake_home / CLAUDE}" in out and f"Wrote {fake_home / KIRO}" in out


def test_no_flags_means_the_agents_that_are_there(fake_home: Path):
    (fake_home / ".claude").mkdir()
    assert cli.main(["install-skill"]) == 0
    assert (fake_home / CLAUDE).is_file()
    assert not (fake_home / ".kiro").exists()


def test_no_flags_and_no_agent_writes_nothing(fake_home: Path, capsys: pytest.CaptureFixture[str]):
    assert cli.main(["install-skill"]) == 1
    assert not (fake_home / ".claude").exists() and "--claude" in capsys.readouterr().err


def test_our_own_file_is_updated(fake_home: Path, capsys: pytest.CaptureFixture[str]):
    path = fake_home / CLAUDE
    path.parent.mkdir(parents=True)
    path.write_text(f"old words\n{skills.MARKER}\n", "utf-8")
    assert cli.main(["install-skill", "--claude"]) == 0
    assert path.read_text("utf-8") == skills.text("claude")
    assert cli.main(["install-skill", "--claude"]) == 0
    assert "Up to date" in capsys.readouterr().out


def test_a_file_that_is_not_ours_is_kept_unless_forced(
    fake_home: Path, capsys: pytest.CaptureFixture[str]
):
    path = fake_home / KIRO
    path.parent.mkdir(parents=True)
    path.write_text("my own rules", "utf-8")
    assert cli.main(["install-skill", "--kiro"]) == 1
    assert path.read_text("utf-8") == "my own rules"
    assert "Skipped" in capsys.readouterr().out
    assert cli.main(["install-skill", "--kiro", "--force"]) == 0
    assert path.read_text("utf-8") == skills.text("kiro")


def test_print_shows_the_text_and_writes_nothing(
    fake_home: Path, capsys: pytest.CaptureFixture[str]
):
    assert cli.main(["install-skill", "--print", "claude"]) == 0
    assert capsys.readouterr().out == skills.text("claude")
    assert cli.main(["install-skill", "--print", "kiro"]) == 0
    assert capsys.readouterr().out == skills.text("kiro")
    assert list(fake_home.iterdir()) == []


def _front(text: str) -> dict[str, str]:
    found = re.match(r"---\n(.*?)\n---\n", text, re.DOTALL)
    assert found, "no front matter at the very top"
    return dict(line.split(": ", 1) for line in found[1].splitlines())


def test_the_skill_has_valid_front_matter():
    front = _front(skills.text("claude"))
    assert front["name"] == "stepwise"
    for phrase in ("start a stepwise for this change", "hand this to stepwise", "/stepwise"):
        assert phrase in front["description"]
    assert skills.MARKER in skills.text("claude")


def test_the_steering_file_has_valid_front_matter():
    front = _front(skills.text("kiro"))
    assert front["inclusion"] == "always" and front["name"] == "stepwise"
    assert "stepwise" in front["description"] and skills.MARKER in skills.text("kiro")


def test_the_skill_never_downloads_or_starts_work():
    for name in skills.TARGETS:
        words = skills.text(name)
        assert "curl" not in words.replace("Do not run the installer", "")
        assert "Do not make the change yourself" in words
        assert "Do not press anything in Stepwise" in words
        assert "Do not run the installer or download anything yourself" in words
        assert "Never try to accept, apply, answer or press anything yourself" in words


@pytest.mark.parametrize("name", ["claude", "kiro"])
def test_the_skill_passes_the_repos_real_commands(name: str):
    words = skills.text(name)
    for flag in ("--setup", "--check", "--no-setup", "--mode", "--json"):
        assert flag in words
    assert '--check "brazil-build release && npm test"' in words
    assert "ask the person one question rather than guessing" in words
    assert "The person still confirms both commands" in words
    assert 'stepwise status --repo "ROOT" --json' in words


@pytest.mark.parametrize("name", ["claude", "kiro"])
def test_the_skill_says_what_stepwise_is_for(name: str):
    words = skills.text(name)
    front = _front(words)
    assert "already decided, concrete code change in one repo" in front["description"]
    assert "Not for specs, design, research or deciding what to build" in front["description"]
    assert ": " not in front["description"]  # plain YAML
    assert "## What Stepwise is for" in words
    assert words.index("## What Stepwise is for") < words.index("## 1. Find the repo")
    assert "add retry with backoff to uploads" in words and "design the new service" in words


def test_an_older_file_of_ours_gets_the_new_text(fake_home: Path):
    path = fake_home / KIRO
    path.parent.mkdir(parents=True)
    path.write_text(f"---\ninclusion: auto\n---\n{skills.MARKER}\nold\n", "utf-8")
    assert cli.main(["install-skill", "--kiro"]) == 0
    assert _front(path.read_text("utf-8"))["inclusion"] == "always"


@pytest.mark.parametrize("name", ["claude", "kiro"])
def test_the_brief_is_no_plan_so_stepwise_plans_it(name: str):
    words = skills.text(name)
    brief = re.findall(r"```markdown\n(.*?)```", words, re.DOTALL)[0]
    found = pasted.read(brief)
    assert not found.is_plan and found.steps == []
    assert len(found.decisions) == 1
    assert 'stepwise new --repo "ROOT" --file "$brief"' in words
    assert "press Plan it" in words


@pytest.mark.parametrize("name", ["claude", "kiro"])
def test_the_plan_template_is_a_plan(name: str):
    blocks = re.findall(r"```markdown\n(.*?)```", skills.text(name), re.DOTALL)
    assert len(blocks) == 2
    plan = pasted.read(blocks[1])
    assert plan.is_plan
    assert [step.number for step in plan.steps] == [1, 2, 3]
    assert plan.steps[0].paths == ["src/example/thing.py"]
    assert plan.steps[1].paths == ["src/example/other.py", "src/example/routes.py"]
    assert plan.steps[2].paths == ["tests/test_thing.py"]
    assert [step.needs for step in plan.steps] == [[], [0], [1]]
    assert len(plan.decisions) == 1 and plan.questions == []
