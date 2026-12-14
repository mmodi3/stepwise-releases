"""Finding agents, tools and language servers, and what is never run or shown."""

import asyncio
import sys
from pathlib import Path
from typing import Any

import pytest

from conftest import run_git
from stepwise_app import claude, editor, lsp, programs
from stepwise_app.detect import detect
from stepwise_app.discover import discover, look_at
from stepwise_app.lsp import Position, who_uses
from stepwise_app.models import FileChange
from stepwise_app.reach import find
from stepwise_app.safe_copy import PathRefused, SafeCopy


def test_only_agents_that_run_are_shown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    broken = tmp_path / "claude.exe"
    broken.write_bytes(b"not a program")
    monkeypatch.setattr(claude, "candidates", lambda: iter([broken, Path(sys.executable)]))
    assert discover() == []
    assert look_at(broken) is None
    assert look_at(Path(sys.executable)) is None  # runs, but is something else
    versions = {sys.executable: "9.9.9"}
    monkeypatch.setattr(claude, "version_of", lambda program: versions.get(str(program), ""))  # pyright: ignore
    from stepwise_app import discover as module

    monkeypatch.setattr(
        module,
        "KINDS",
        (
            module.Kind(
                "claude", "Claude Code", claude.candidates, lambda p: versions.get(str(p), "")
            ),
        ),
    )
    assert [(a.name, a.version, a.path) for a in discover()] == [
        ("Claude Code", "9.9.9", sys.executable)
    ]


def test_programs_are_found_with_a_thin_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool = tmp_path / "bin" / ("sometool.exe" if sys.platform == "win32" else "sometool")
    tool.parent.mkdir()
    tool.write_bytes(b"")
    monkeypatch.setenv("PATH", ".")
    monkeypatch.chdir(tool.parent)
    monkeypatch.setattr(programs, "extra_folders", [])
    assert programs.find_program("sometool") is None  # never from the current folder
    assert programs.missing_programs("sometool x", tmp_path) == ["sometool"]
    monkeypatch.setattr(programs, "_saved_path", lambda: [str(tool.parent)])
    assert programs.find_program("sometool") == tool
    assert str(tool.parent) in programs.clean_env()["PATH"]
    assert programs.missing_programs("sometool x && cd a", tmp_path) == []


@pytest.mark.parametrize(
    ("line", "missing"),
    [
        ("nope1 a | nope2 b", ["nope1", "nope2"]),
        ('"C:/no such/x.exe" test', ["C:/no such/x.exe"]),
        ("cd sub && echo hi", []),
        ("set A=1 && nope1", ["nope1"]),
        ("A=1 nope1", ["nope1"]),
        ("%TOOL% x", []),
        ("", []),
    ],
)
def test_missing_programs(tmp_path: Path, line: str, missing: list[str]) -> None:
    assert programs.missing_programs(line, tmp_path) == missing


@pytest.mark.parametrize(
    ("project", "found"),
    [
        ('[dependency-groups]\ntests = ["pytest"]', " --group tests"),
        ('[project.optional-dependencies]\ntest = ["pytest"]', " --extra test"),
        ('[dependency-groups]\ndev = ["pytest"]', ""),
        ("broken [", ""),
    ],
)
def test_a_uv_project(tmp_path: Path, project: str, found: str) -> None:
    (tmp_path / "pyproject.toml").write_text(project)
    (tmp_path / "uv.lock").write_text("")
    (tmp_path / "tests").mkdir()
    assert detect(tmp_path) == (f"uv sync --frozen{found}", f"uv run --frozen{found} pytest")


def test_servers_are_never_taken_from_the_repo(tmp_path: Path) -> None:
    for language in ("python", "typescript"):
        command = lsp.command_for(language)
        assert command is not None
        assert str(tmp_path) not in " ".join(command)
    assert lsp.command_for("") is None
    assert lsp.command_for("cobol") is None


def test_the_window_can_only_ask_a_server_for_help(tmp_path: Path) -> None:
    async def play() -> list[Any]:
        sent: list[Any] = []

        async def nothing(_: Any) -> None:
            pass

        bridge = editor.Bridge(tmp_path, nothing)

        async def send(message: Any) -> None:
            sent.append(message)

        bridge._pipe.send = send  # pyright: ignore
        messages: list[Any] = [
            {"id": 1, "method": "workspace/executeCommand", "params": {}},
            {"id": 2, "method": "textDocument/hover", "params": {}},
            {
                "id": 3,
                "method": "initialize",
                "params": {"capabilities": {}, "rootUri": "file:///x"},
            },
            {"method": "workspace/didChangeConfiguration", "params": {}},
            {"method": "textDocument/hoverX"},
            [],
            "x",
        ]
        for message in messages:
            await bridge.from_window(message)
        return sent

    sent = asyncio.run(play())
    assert [message["method"] for message in sent] == ["textDocument/hover", "initialize"]
    assert sent[1]["params"]["rootUri"] == tmp_path.as_uri()  # ours, not the window's


def test_one_spelling_for_each_file() -> None:
    for uri in ("file:///c%3A/a%20b/x.py", "file:///C:/a%20b/x.py"):
        assert editor.canonical(uri) == "file:///C:/a%20b/x.py"
    assert editor.rewrite({"file:///c%3A/x": [{"uri": "file:///c%3A/x"}]}) == {
        "file:///C:/x": [{"uri": "file:///C:/x"}]
    }


def test_files_of_the_server_only(tmp_path: Path) -> None:
    (tmp_path / "secret.txt").write_text("x")
    with pytest.raises(PathRefused):
        editor.library_text((tmp_path / "secret.txt").as_uri())


def test_the_repos_own_formatter(repo: Path, tmp_path: Path) -> None:
    copy = SafeCopy(repo, tmp_path / "copies" / "f", "stepwise/f")
    copy.create("HEAD")
    with pytest.raises(PathRefused, match="no formatter"):
        editor.formatted(copy, "app.py", "x=1")
    (copy.folder / "pyproject.toml").write_text("[tool.ruff]\n")
    if programs.find_program("ruff"):
        assert editor.formatted(copy, "app.py", "x=1") == "x = 1\n"
    assert "greet" in editor.words(copy, "app.py")


def test_a_server_finds_users_and_a_search_stands_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "r"
    folder.mkdir()
    (folder / "a.py").write_text("def can(x):\n    return x\n")
    (folder / "b.py").write_text("from a import can\n\ncan(1)\n")
    (folder / "c.py").write_text("# can\nname = 'can'\n")
    run_git(folder, "init", "-q")
    run_git(folder, "add", "-A")
    run_git(folder, "commit", "-q", "-m", "x")
    text = (folder / "a.py").read_text()
    change = FileChange(path="a.py", old=text, new=text.replace("(x)", "(x, y)"))

    async def play() -> None:
        used = await who_uses(
            folder.resolve(), "python", {"a.py": text}, [("a.py", Position(0, 4))]
        )
        assert {place.path for place in used[0]} >= {"b.py"}
        sure = await find(folder.resolve(), [change], set())
        assert [(f.path, f.label) for f in sure] == [("b.py", "Found in code")]
        monkeypatch.setattr(lsp, "command_for", lambda _: None)  # pyright: ignore
        unsure = await find(folder.resolve(), [change], set())
        assert [(f.path, f.label) for f in unsure] == [("b.py", "Maybe")]
        assert await find(folder.resolve(), [change], {"b.py"}) == []

    asyncio.run(play())


def test_a_login_shell_path_is_read_from_noisy_output() -> None:
    noisy = "Welcome!\n__stepwise_path__/a/bin:/Users/me/.nvm/versions/node/v22/bin:"
    noisy += "__stepwise_path__"
    assert programs.path_in_output(noisy) == ["/a/bin", "/Users/me/.nvm/versions/node/v22/bin"]
    assert programs.path_in_output("no marks here") == []


def test_a_tool_managers_hidden_folder_is_searched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Programs that a tool manager keeps in ~/.<name>/bin are found from Finder too."""
    if sys.platform == "win32":
        pytest.skip("a Mac and Linux place")
    (tmp_path / ".some-tool" / "bin").mkdir(parents=True)
    (tmp_path / ".empty").mkdir()
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    folders = programs.search_folders()
    assert tmp_path / ".some-tool" / "bin" in folders
    assert tmp_path / ".empty" / "bin" not in folders
