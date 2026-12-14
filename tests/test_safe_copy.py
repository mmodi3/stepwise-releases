"""The safe copy keeps the person's files safe, and refuses paths that lead out of it."""

import contextlib
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import run_git
from stepwise_app.detect import detect
from stepwise_app.git import GitError
from stepwise_app.models import FileChange
from stepwise_app.safe_copy import (
    Conflict,
    PathRefused,
    SafeCopy,
    merge,
    open_repo,
    read_text,
    safe_path,
)

OLD = "def greet():\n    return 'hi'\n"
NEW = "def greet():\n    return 'hello'\n"


@pytest.fixture
def copy(tmp_path: Path, repo: Path) -> SafeCopy:
    made = SafeCopy(repo, tmp_path / "copies" / "one", "stepwise/one")
    made.create("HEAD")
    return made


def change(copy: SafeCopy, *files: FileChange) -> str:
    return copy.write(list(files), "A step")


@pytest.mark.parametrize(
    "path",
    [
        "../x",
        "a/../../x",
        "/etc/passwd",
        "C:/x",
        "C:x",
        "a\\..\\x",
        "//server/share",
        ".git/config",
        ".GIT/hooks/pre-commit",
        ".git./config",
        "git~1/config",
        "sub/.git/config",
        "x:stream",
        "nul",
        "COM1.txt",
        "a/./b",
        "a//b",
        "",
        "x\0y",
        "x ",
        "app.py/x",
        "x\u202eyp.exe",
    ],
)
def test_paths_that_are_refused(copy: SafeCopy, path: str) -> None:
    with pytest.raises(PathRefused):
        safe_path(copy.folder, path)


def test_plain_paths_are_fine(copy: SafeCopy) -> None:
    for path in ("app.py", "new/deep/file.py", ".github/x.yml", "gitlab.py", ".gitignore"):
        assert safe_path(copy.folder, path) == copy.folder / path


def make_link(link: Path, target: Path) -> None:
    """A link to a folder: a junction on Windows (it needs no special rights), else a symlink."""
    if sys.platform == "win32":
        subprocess.run(["cmd", "/c", "mklink", "/J", link, target], check=True, capture_output=True)
    else:
        link.symlink_to(target, target_is_directory=True)


def test_links_are_refused(copy: SafeCopy, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "x.py").write_text("secret")
    link = copy.folder / "link"
    make_link(link, outside)
    with pytest.raises(PathRefused, match="link"):
        change(copy, FileChange(path="link/x.py", old="secret", new="gone"))
    assert (outside / "x.py").read_text() == "secret"


def test_a_write_is_all_or_nothing(copy: SafeCopy) -> None:
    with pytest.raises(Conflict):
        change(
            copy,
            FileChange(path="app.py", old=OLD, new=NEW),
            FileChange(path="test_app.py", old="not this", new="x"),
        )
    assert read_text(copy.folder / "app.py") == OLD


def test_write_twice_is_one_commit(copy: SafeCopy) -> None:
    first = change(copy, FileChange(path="app.py", old=OLD, new=NEW))
    assert change(copy, FileChange(path="app.py", old=OLD, new=NEW)) == first


def test_odd_names_are_not_patterns(copy: SafeCopy) -> None:
    (copy.folder / "stray.txt").write_text("not ours")
    change(copy, FileChange(path="[s]tray.txt", old=None, new="ours"))
    assert "stray.txt" in run_git(copy.folder, "status", "--porcelain")


def test_line_ends_and_mark_are_kept(copy: SafeCopy) -> None:
    place = copy.folder / "win.txt"
    place.write_bytes(b"\xef\xbb\xbfa\r\nb\r\n")
    change(copy, FileChange(path="win.txt", old="a\nb\n", new="a\nc\n"))
    assert place.read_bytes() == b"\xef\xbb\xbfa\r\nc\r\n"


def test_hooks_do_not_run(copy: SafeCopy, repo: Path, tmp_path: Path) -> None:
    for name in ("pre-commit", "post-commit", "post-checkout"):
        hook = repo / ".git" / "hooks" / name
        hook.write_text(f"#!/bin/sh\ntouch '{(tmp_path / 'ran').as_posix()}'\n")
    change(copy, FileChange(path="app.py", old=OLD, new=NEW))
    SafeCopy(repo, tmp_path / "copies" / "two", "stepwise/two").create("HEAD")
    assert not (tmp_path / "ran").exists()


def test_a_damaged_copy_never_reaches_a_repo_above(copy: SafeCopy, tmp_path: Path) -> None:
    run_git(tmp_path, "init", "-q")
    (tmp_path / "precious.txt").write_text("mine")
    (copy.folder / ".git").unlink()
    copy.clean()  # puts .git back as it was
    (copy.folder / ".git").write_text(f"gitdir: {tmp_path.as_posix()}/.git")
    copy.clean()
    (copy.folder / ".git").unlink()
    (copy.folder / ".git").mkdir()
    assert copy.head() == run_git(copy.repo, "rev-parse", "HEAD")
    assert (tmp_path / "precious.txt").read_text() == "mine"


def test_a_copy_the_repo_forgot_is_made_again(copy: SafeCopy) -> None:
    head = change(copy, FileChange(path="app.py", old=OLD, new=NEW))
    (copy.folder / ".git").unlink()
    run_git(copy.repo, "worktree", "prune", "--expire", "now")
    again = SafeCopy(copy.repo, copy.folder, copy.branch)
    with pytest.raises(GitError, match="damaged"):
        again.clean()
    again.create("HEAD")
    assert again.head() == head


def test_remove_takes_only_our_own(copy: SafeCopy, repo: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "x.py").write_text("precious")
    link = copy.folder / "link"
    make_link(link, outside)
    copy.clean()
    assert (outside / "x.py").read_text() == "precious"
    with contextlib.suppress(FileExistsError, subprocess.CalledProcessError):
        make_link(link, outside)
    copy.remove()
    assert (outside / "x.py").read_text() == "precious"
    assert not copy.folder.exists()
    assert "stepwise" not in run_git(repo, "branch", "--all")
    assert "copies" not in run_git(repo, "worktree", "list")
    with pytest.raises(GitError, match="not a safe copy"):
        SafeCopy(repo, repo, "main").remove()
    assert (repo / "app.py").exists()


def test_files_that_are_not_text(copy: SafeCopy) -> None:
    (copy.folder / "pic.bin").write_bytes(b"\0\xff1")
    (copy.folder / "a.txt").write_text("text")
    changes, left_out = copy.changed_files("one")
    assert left_out == []
    assert not (copy.folder / "pic.bin").exists()
    kept = change(copy, *changes)
    assert (copy.folder / "pic.bin").read_bytes() == b"\0\xff1"
    assert change(copy, *changes) == kept
    (copy.folder / "pic.bin").unlink()
    gone, _ = copy.changed_files("two")
    change(copy, *gone)
    assert not (copy.folder / "pic.bin").exists()
    with pytest.raises(Conflict):
        change(
            copy,
            *gone[:0],
            FileChange(path="pic.bin", old=None, new=None, source=kept, old_blob="x", new_blob="y"),
        )


def test_merge(tmp_path: Path) -> None:
    base = "a\nb\nc\nd\ne\n"
    assert (
        merge(base, base.replace("a", "1"), base.replace("e", "5"), tmp_path) == "1\nb\nc\nd\n5\n"
    )
    assert merge(base, base.replace("a", "1"), base.replace("a", "2"), tmp_path) is None


def test_a_lost_folder_is_made_again_with_the_work(copy: SafeCopy) -> None:
    head = change(copy, FileChange(path="app.py", old=OLD, new=NEW))
    run_git(copy.repo, "worktree", "remove", "--force", str(copy.folder))
    copy.create("HEAD")
    assert copy.head() == head


def test_apply_keeps_other_local_changes(copy: SafeCopy, repo: Path) -> None:
    base = copy.head()
    head = change(
        copy,
        FileChange(path="app.py", old=OLD, new=NEW),
        FileChange(path="sub/new.py", old=None, new="x = 1\n"),
    )
    (repo / "notes.txt").write_text("mine")
    (repo / "test_app.py").write_text("my own edit")
    run_git(repo, "add", "notes.txt")
    assert sorted(copy.apply(base, head)) == ["app.py", "sub/new.py"]
    assert read_text(repo / "app.py") == NEW
    assert (repo / "notes.txt").read_text() == "mine"
    assert (repo / "test_app.py").read_text() == "my own edit"
    assert run_git(repo, "diff", "--cached", "--name-only") == "notes.txt"


def test_apply_merges_other_parts_of_the_same_file(copy: SafeCopy, repo: Path) -> None:
    long = "".join(f"line {n}\n" for n in range(40))
    base = change(copy, FileChange(path="long.txt", old=None, new=long))
    head = change(
        copy, FileChange(path="long.txt", old=long, new=long.replace("line 3\n", "three\n"))
    )
    mine = long.replace("line 35\n", "mine\n")
    (repo / "long.txt").write_text(mine)
    copy.apply(base, head)
    assert (repo / "long.txt").read_text() == mine.replace("line 3\n", "three\n")


@pytest.mark.parametrize("crlf", ["true", "false", "input"])
def test_apply_with_windows_line_ends(tmp_path: Path, crlf: str) -> None:
    folder = tmp_path / "win"
    folder.mkdir()
    run_git(folder, "init", "-q")
    run_git(folder, "config", "core.autocrlf", crlf)
    (folder / "a.txt").write_bytes(b"one\r\ntwo\r\nthree\r\n")
    run_git(folder, "add", "-A")
    run_git(folder, "commit", "-q", "-m", "First")
    copy = SafeCopy(folder, tmp_path / "copies" / "win", "stepwise/win")
    copy.create("HEAD")
    base = copy.head()
    head = change(copy, FileChange(path="a.txt", old="one\ntwo\nthree\n", new="one\n2\nthree\n"))
    copy.apply(base, head)
    assert (folder / "a.txt").read_bytes().replace(b"\r\n", b"\n") == b"one\n2\nthree\n"
    if crlf != "input":
        assert (folder / "a.txt").read_bytes() == b"one\r\n2\r\nthree\r\n"


def test_apply_refuses_to_overwrite(copy: SafeCopy, repo: Path) -> None:
    base = copy.head()
    head = change(
        copy,
        FileChange(path="app.py", old=OLD, new=NEW),
        FileChange(path="new.py", old=None, new="theirs\n"),
    )
    for path, text in (("app.py", "def greet():\n    return 'mine'\n"), ("new.py", "mine")):
        (repo / path).write_text(text)
        with pytest.raises(Conflict):
            copy.apply(base, head)
        assert (repo / path).read_text() == text
        run_git(repo, "checkout", "-q", "--", "app.py")
    assert read_text(repo / "app.py") == OLD


def test_apply_puts_everything_back_if_it_fails_halfway(copy: SafeCopy, repo: Path) -> None:
    base = copy.head()
    head = change(
        copy,
        FileChange(path="app.py", old=OLD, new=NEW),
        FileChange(
            path="test_app.py", old=read_text(copy.folder / "test_app.py"), new="changed = 1\n"
        ),
    )
    before = (repo / "test_app.py").read_bytes()
    with (repo / "test_app.py").open("rb"):  # on Windows an open file cannot be replaced
        try:
            copy.apply(base, head)
        except Conflict:
            assert read_text(repo / "app.py") == OLD
            assert (repo / "test_app.py").read_bytes() == before


def test_what_is_not_a_usable_repo(tmp_path: Path) -> None:
    with pytest.raises(GitError, match="does not exist"):
        open_repo(tmp_path / "nothing")
    with pytest.raises(GitError, match="not a git repo"):
        open_repo(tmp_path)
    run_git(tmp_path, "init", "-q")
    with pytest.raises(GitError, match="no commits"):
        open_repo(tmp_path)


@pytest.mark.parametrize(
    ("files", "found"),
    [
        (
            {"package.json": '{"scripts": {"test": "x"}}', "package-lock.json": ""},
            ("npm ci", "npm test"),
        ),
        ({"package.json": "{broken"}, ("", "")),
        ({"Cargo.toml": ""}, ("", "cargo test")),
        ({"go.mod": ""}, ("", "go test ./...")),
        ({"test_a.py": ""}, ("", "python -m pytest")),
        ({"readme.md": ""}, ("", "")),
    ],
)
def test_detect(tmp_path: Path, files: dict[str, str], found: tuple[str, str]) -> None:
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    assert detect(tmp_path) == found
