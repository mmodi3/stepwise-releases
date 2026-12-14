"""The safe copy: a git worktree outside the person's folder, where everything is written.

The person's own folder is only ever written by `apply`, which changes all files or none.
"""

import codecs
import os
import re
import shutil
import stat
import sys
import tempfile
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from stepwise_app.git import GitError, git, text
from stepwise_app.models import FileChange

MAX_FILE = 1_000_000
MAX_BINARY = 20_000_000
_RESERVED = re.compile(r"(con|prn|aux|nul|conin\$|conout\$|com\d|lpt\d)(\..*)?", re.IGNORECASE)
_BAD = re.compile(r'[<>:"|?*\\\x00-\x1f\x7f]')


def hides_text(text: str) -> bool:
    """Has marks that make it look like something else, such as reversed writing."""
    return any(unicodedata.category(letter) in ("Cc", "Cf", "Zl", "Zp") for letter in text)


class PathRefused(Exception):
    """A path that must not be written, and why."""


class Conflict(Exception):
    """The person's own files are in the way."""


@dataclass(frozen=True)
class RepoInfo:
    root: Path
    head: str
    dirty: bool


def open_repo(folder: Path) -> RepoInfo:
    if not folder.is_dir():
        raise GitError(f"This folder does not exist: {folder}")
    try:
        root = Path(text(folder, "rev-parse", "--show-toplevel")).resolve()
    except GitError as error:
        if "not a git repository" in str(error):
            raise GitError("This folder is not a git repo. Run `git init` there first.") from error
        raise
    try:
        head = text(root, "rev-parse", "--verify", "HEAD")
    except GitError as error:
        raise GitError("This repo has no commits yet. Make a first commit.") from error
    return RepoInfo(root, head, bool(text(root, "status", "--porcelain")))


def safe_path(root: Path, path: str) -> Path:
    """Where a repo path really is, or PathRefused. `path` uses forward slashes."""
    parts = path.split("/")
    for part in parts:
        if part in ("", ".", "..") or part != part.rstrip(". "):
            raise PathRefused(f"{path!r} is not a plain path inside the repo")
        # git~1 is another name Windows can give .git
        if part.lower() == ".git" or re.fullmatch(r"git~\d+", part.lower()):
            raise PathRefused(f"{path!r} is inside git's own folder")
        if _BAD.search(part) or _RESERVED.fullmatch(part) or hides_text(part):
            raise PathRefused(f"{path!r} cannot be a file name everywhere")
    place = root
    for part in parts:
        if place.is_file():
            raise PathRefused(f"{path!r} goes through a file")
        place = place / part
        if place.is_symlink() or place.is_junction():
            raise PathRefused(f"{path!r} goes through a link")
    if place.exists() and not place.is_file():
        raise PathRefused(f"{path!r} is not a file")
    return place


def read_text(place: Path) -> str | None:
    """The file with plain line ends, or None if there is no file."""
    if not place.exists():
        return None
    if place.stat().st_size > MAX_FILE:
        raise PathRefused(f"{place.name} is too big to change here")
    return _decode(place.read_bytes(), place.name)


def _decode(data: bytes, name: str) -> str:
    try:
        found = data.removeprefix(codecs.BOM_UTF8).decode("utf-8")
    except UnicodeDecodeError as error:
        raise PathRefused(f"{name} is not a text file") from error
    if "\0" in found:
        raise PathRefused(f"{name} is not a text file")
    return found.replace("\r\n", "\n")


def _encode(new: str, place: Path, crlf: bool) -> bytes:
    """Text as bytes, with the line ends and mark the file already has."""
    before = place.read_bytes() if place.exists() else b""
    if before:
        crlf = b"\r\n" in before
    data = new.replace("\r\n", "\n")
    if crlf:
        data = data.replace("\n", "\r\n")
    mark = codecs.BOM_UTF8 if before.startswith(codecs.BOM_UTF8) else b""
    return mark + data.encode("utf-8")


def merge(base: str, mine: str, theirs: str, folder: Path) -> str | None:
    """Both changes together, or None when they touch the same lines."""
    with tempfile.TemporaryDirectory(dir=folder) as place:
        names = [Path(place) / name for name in ("mine", "base", "theirs")]
        for name, body in zip(names, (mine, base, theirs), strict=True):
            name.write_text(body, "utf-8", newline="\n")
        try:
            merged = git(Path(place), "merge-file", "-p", "-q", *(str(name) for name in names))
        except GitError:
            return None
    return merged.decode("utf-8")


def remove_tree(folder: Path) -> None:
    """Delete a folder of ours. A link inside is removed, never followed."""

    def writable(remove: Callable[[str], object], path: str, _: BaseException) -> None:
        os.chmod(path, stat.S_IWRITE)  # git marks its files read-only
        remove(path)

    if folder.is_symlink() or folder.is_junction():
        raise GitError(f"{folder} is a link, so it is not removed")
    for attempt in range(20):
        try:
            if folder.exists():
                shutil.rmtree(folder, onexc=writable)
            return
        except OSError:  # Windows needs a moment to let go of what a program just used
            if attempt == 19:
                raise
            time.sleep(0.25)


class SafeCopy:
    def __init__(self, repo: Path, folder: Path, branch: str) -> None:
        self.repo = repo
        self.folder = folder.resolve()
        self.branch = branch
        self._link = ""

    def create(self, base: str) -> None:
        if self.folder.is_dir() and self._mend():
            return
        remove_tree(self.folder)  # the repo has forgotten it, so nothing can be saved from here
        self.folder.parent.mkdir(parents=True, exist_ok=True)
        if git(self.repo, "branch", "--list", self.branch):  # only the folder was lost
            git(self.repo, "worktree", "add", "--force", str(self.folder), self.branch)
        else:
            git(self.repo, "worktree", "add", "-b", self.branch, str(self.folder), base)

    def remove(self) -> None:
        """Delete the copy and its branch. Both must be Stepwise's own."""
        if self.folder.parent.name != "copies" or not self.branch.startswith("stepwise/"):
            raise GitError("That is not a safe copy of Stepwise's.")
        remove_tree(self.folder)
        if not self.repo.is_dir():
            return
        git(self.repo, "worktree", "remove", "--force", str(self.folder), check=False)
        git(self.repo, "branch", "-D", self.branch, check=False)
        kept = git(self.repo, "for-each-ref", "--format=%(refname)", f"{self._refs}/", check=False)
        for ref in kept.decode().split():
            git(self.repo, "update-ref", "-d", ref)

    @property
    def _refs(self) -> str:
        return f"refs/stepwise/{self.folder.name}"

    def exists(self) -> bool:
        return (self.folder / ".git").is_file()

    def _pointer(self) -> str:
        """What .git in the copy must say, or empty when the repo has forgotten the copy."""
        if not self._link:
            common = Path(
                text(self.repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
            )
            mine = os.path.normcase(self.folder / ".git")
            for known in common.glob("worktrees/*/gitdir"):
                if os.path.normcase(Path(known.read_text("utf-8").strip())) == mine:
                    self._link = f"gitdir: {known.parent.as_posix()}\n"
        return self._link

    def _mend(self) -> bool:
        """Code under test could remove or change .git here. Put it back as it was."""
        link, place = self._pointer(), self.folder / ".git"
        if not link or not Path(link.removeprefix("gitdir: ").strip()).is_dir():
            self._link = ""
            return False
        if place.is_dir():
            remove_tree(place)
        if not place.is_file() or place.read_text("utf-8", "replace").strip() != link.strip():
            place.write_text(link, "utf-8", newline="\n")
        return True

    def _git(self, *args: str, check: bool = True) -> bytes:
        # Without its .git, git would use a repo further up, and `clean` would throw away the
        # person's own work there.
        if not self._mend():
            raise GitError(f"The safe copy is damaged: {self.folder}")
        return git(self.folder, *args, check=check, here_only=True)

    def _text(self, *args: str) -> str:
        return self._git(*args).decode("utf-8", "replace").strip()

    def head(self) -> str:
        return self._text("rev-parse", "HEAD")

    def clean(self) -> None:
        """Drop everything not saved, keeping what git ignores (installed packages, builds)."""
        self._git("reset", "--hard", "--quiet")
        self._git("clean", "-fdq")

    def go_back(self, commit: str) -> None:
        self._git("reset", "--hard", "--quiet", commit)
        self._git("clean", "-fdq")

    def outside(self) -> list[str]:
        """Files that are not as they were saved."""
        out = self._git("status", "--porcelain", "-z", "--no-renames", "--untracked-files=all")
        return [line[3:] for line in out.decode("utf-8", "replace").split("\0") if line]

    def files(self) -> list[str]:
        out = self._git("ls-files", "-z", "--cached", "--others", "--exclude-standard")
        return sorted({path for path in out.decode("utf-8", "replace").split("\0") if path})

    def text_at(self, commit: str, path: str) -> str | None:
        blob = self._blob(commit, path)
        return _decode(self._git("cat-file", "blob", blob), path) if blob else None

    def _dirty(self) -> bool:
        return bool(self._text("status", "--porcelain"))

    def ignored(self, path: str) -> bool:
        return bool(self._git("check-ignore", "--no-index", "--", path, check=False))

    def _blob(self, commit: str, path: str) -> str:
        """What git calls the file's contents, or empty when there is no file."""
        found = self._text("ls-tree", commit, "--", f":(literal){path}").split()
        return found[2] if found else ""

    def _is_at(self, place: Path, file: FileChange, text: str | None, blob: str) -> bool:
        if file.source:
            return self._blob("HEAD", file.path) == blob
        return read_text(place) == text

    def write(self, files: list[FileChange], message: str) -> str:
        """Write the files and save them as a commit. All or nothing."""
        places = [(safe_path(self.folder, file.path), file) for file in files]
        if not self._dirty() and all(self._is_at(p, f, f.new, f.new_blob) for p, f in places):
            return self.head()  # the app closed right after writing this
        for place, file in places:
            if not self._is_at(place, file, file.old, file.old_blob):
                raise Conflict(f"{file.path} is not what this change was made for")
        crlf = self._text("config", "--default", "", "core.autocrlf") == "true"
        try:
            for place, file in places:
                if file.source and file.new_blob:
                    self._git("checkout", file.source, "--", f":(literal){file.path}")
                elif file.new is None:
                    place.unlink()
                else:
                    place.parent.mkdir(parents=True, exist_ok=True)
                    place.write_bytes(_encode(file.new, place, crlf))
            self._git("add", "-A", "--", *(f":(literal){file.path}" for file in files))
            self._commit(message)
        except (OSError, GitError):
            self.clean()
            raise
        return self.head()

    def _commit(self, message: str) -> None:
        self._git(
            *("-c", "user.name=Stepwise", "-c", "user.email=stepwise@localhost"),
            *("commit", "--quiet", "--no-verify", "--allow-empty", "-m", message),
        )

    def changed_files(self, name: str) -> tuple[list[FileChange], list[str]]:
        """What a command changed, and the paths that cannot be kept.

        Files that are not text stay in a commit of their own until the person has decided.
        """
        before = self.head()
        self._git("add", "-A")
        self._commit("Files changed by a command")
        after = self.head()
        listed = self._git("diff", "--no-renames", "--name-only", "-z", before, after)
        changes: list[FileChange] = []
        left_out: list[str] = []
        for path in listed.decode("utf-8", "replace").split("\0"):
            if not path:
                continue
            try:
                place = safe_path(self.folder, path)
            except PathRefused:
                left_out.append(path)
                continue
            old_blob, new_blob = self._blob(before, path), self._blob(after, path)
            try:
                new = read_text(place)
                body = self._git("cat-file", "blob", old_blob) if old_blob else None
                old = None if body is None else _decode(body, path)
                changes.append(FileChange(path=path, old=old, new=new))
            except PathRefused:
                size = place.stat().st_size if place.is_file() else 0
                if size > MAX_BINARY:
                    left_out.append(path)
                    continue
                changes.append(
                    FileChange(
                        path=path,
                        old=None,
                        new=None,
                        source=after,
                        old_blob=old_blob,
                        new_blob=new_blob,
                        size=size,
                    )
                )
        if any(change.source for change in changes):
            self._git("update-ref", f"{self._refs}/{name}", after)
        self._git("reset", "--hard", "--quiet", before)
        return changes, left_out

    def changes(self, since: str, until: str) -> list[str]:
        out = git(self.repo, "diff", "--no-renames", "--name-only", "-z", since, until)
        return [path for path in out.decode("utf-8", "replace").split("\0") if path]

    def apply(self, since: str, until: str) -> list[str]:
        """Bring the changes into the person's folder, or raise Conflict having changed nothing."""
        paths = self.changes(since, until)
        if not paths:
            return []
        try:
            places = [safe_path(self.repo, path) for path in paths]
        except PathRefused as error:
            raise Conflict(str(error)) from error
        patch = git(
            self.repo,
            *("diff", "--no-renames", "--no-ext-diff", "--no-textconv", "--no-color"),
            *("--src-prefix=a/", "--dst-prefix=b/", "--binary", "--full-index", since, until),
        )
        how = ("apply", "--whitespace=nowarn", "-p1")
        try:
            git(self.repo, *how, "--check", "-", stdin=patch)
        except GitError as error:
            raise Conflict(str(error)) from error
        before = {place: place.read_bytes() if place.exists() else None for place in places}
        try:
            git(self.repo, *how, "-", stdin=patch)
        except GitError as error:
            _restore(before)
            raise Conflict(str(error)) from error
        return paths


def _restore(before: dict[Path, bytes | None]) -> None:
    for place, data in before.items():
        if data is None:
            place.unlink(missing_ok=True)
        elif not place.exists() or place.read_bytes() != data:
            place.parent.mkdir(parents=True, exist_ok=True)
            place.write_bytes(data)


def home() -> Path:
    if chosen := os.environ.get("STEPWISE_HOME"):
        return Path(chosen).resolve()
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Stepwise"
    local = os.environ.get("LOCALAPPDATA")
    return Path(local) / "Stepwise" if local else Path.home() / ".stepwise"
