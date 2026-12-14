"""One pull request per change: a branch in the person's repo, and a push only when they press it.

Nothing here touches the person's files or the branch they are on. Only `push` leaves this computer.
"""

import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

from stepwise_app.git import GitError, git, text
from stepwise_app.models import PullRequest, Task
from stepwise_app.safe_copy import hides_text

PUSH_LIMIT = 180.0


class PullRefused(Exception):
    """Why the branch was not made or pushed."""


@dataclass(frozen=True)
class Remote:
    name: str
    url: str
    """Where a push goes, without any password in it."""


def remotes(repo: Path) -> list[Remote]:
    names = text(repo, "remote").splitlines()
    found: list[Remote] = []
    for name in names:
        urls = text(repo, "remote", "get-url", "--push", "--all", "--", name).splitlines()
        found.append(Remote(name, ", ".join(masked(url) for url in urls)))
    return sorted(found, key=lambda remote: (remote.name != "origin", remote.name))


def masked(url: str) -> str:
    """Without the password or token some people keep in the address."""
    return re.sub(r"(?<=://)[^/@]*@", "", url)


def _branches(repo: Path, place: str) -> list[str]:
    listed = text(repo, "for-each-ref", "--format=%(refname)", f"{place}/")
    names = [line.removeprefix(f"{place}/") for line in listed.splitlines()]
    return [name for name in names if name != "HEAD"]


def _default_base(repo: Path, remote: str, known: list[str]) -> str:
    place = f"refs/remotes/{remote}"
    head = git(repo, "symbolic-ref", "-q", f"{place}/HEAD", check=False).decode().strip()
    current = git(repo, "symbolic-ref", "-q", "--short", "HEAD", check=False).decode().strip()
    for name in (head.removeprefix(f"{place}/"), "main", "master", current):
        if name and (name in known or not known):
            return name
    return current or "main"


def _branch_name(task: Task) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", task.title.lower())[:40].strip("-")
    return slug or f"change-{task.id[:6]}"


def body(task: Task) -> str:
    """What is in the change, from its boxes. No agent writes it."""
    steps = [step for step in task.code() if step.written]
    decided = [step for step in task.steps if step.type == "decision" and step.answer]
    lines = ["## What changes", "", *(f"- {step.title}" for step in steps)]
    if decided:
        lines += ["", "## Decisions", ""]
        lines += [f"- {step.title}: {step.answer}" for step in decided]
    if task.check and task.head == task.good:
        lines += ["", "The repo's check passed."]  # the command can name private folders
    return "\n".join(lines)


def view(
    repo: Path, task: Task, remote: str, base: str, prefer: tuple[str, str] = ("", "")
) -> dict[str, Any]:
    """Everything to look at before the press, without going on the network.

    `prefer` is the remote and base the settings name, used when none is given and none is made.
    """
    all_ = remotes(repo)
    made = task.pr
    names = [known.name for known in all_]
    if remote not in names:
        remote = (
            made.remote if made else prefer[0] if prefer[0] in names else names[0] if names else ""
        )
    bases = _branches(repo, f"refs/remotes/{remote}") if remote else _branches(repo, "refs/heads")
    if base not in bases:
        base = (
            made.base
            if made
            else prefer[1]
            if prefer[1] in bases
            else _default_base(repo, remote, bases)
        )
    place = f"refs/remotes/{remote}/{base}" if remote else f"refs/heads/{base}"
    known = git(repo, "rev-parse", "-q", "--verify", f"{place}^{{commit}}", check=False)
    onto = known.decode().strip()
    title = " ".join(task.title.split())
    return {
        "remotes": [asdict(known) for known in all_],
        "remote": remote,
        "base": base,
        "bases": bases[:200],
        "branch": made.branch if made else _branch_name(task),
        "title": made.title if made else title,
        "body": made.body if made else body(task),
        "author": _author(repo),
        "files": _paths(repo, task.base, task.head),
        "passed": bool(task.check) and task.head == task.good,
        # Commits of the person's own that are not there yet and would come along.
        "extra": _extra(repo, onto, task.base) if onto else [],
        "known": bool(onto),
        "conflict": bool(onto) and _conflicts(repo, onto, task.head),
        "link": link(repo, made) if made and made.pushed else "",
    }


def _author(repo: Path) -> str:
    name, email = (
        git(repo, "config", key, check=False).decode("utf-8", "replace").strip()
        for key in ("user.name", "user.email")
    )
    return f"{name} <{email}>" if name and email else ""


def _paths(repo: Path, since: str, until: str) -> list[str]:
    out = git(repo, "diff", "--no-renames", "--name-only", "-z", since, until)
    return [path for path in out.decode("utf-8", "replace").split("\0") if path]


def _extra(repo: Path, onto: str, base: str) -> list[str]:
    return text(repo, "log", "--max-count=20", "--format=%h %s", f"{onto}..{base}").splitlines()


def _conflicts(repo: Path, onto: str, head: str) -> bool:
    how = ("merge-tree", "--write-tree", "--name-only", "--no-messages")
    return len(git(repo, *how, onto, head, check=False).splitlines()) > 1  # a tree, then files


def _refuse_name(repo: Path, branch: str, base: str, own: bool) -> None:
    fits = re.fullmatch(r"[^\s~^:?*\[\\-][^\s~^:?*\[\\]{0,99}", branch) and not hides_text(branch)
    ref = f"refs/heads/{branch}"
    plain = git(repo, "check-ref-format", "--normalize", ref, check=False).decode().strip()
    if not fits or plain != ref or branch.upper() in ("HEAD", "@"):
        raise PullRefused(f"{branch!r} cannot be the name of a branch.")
    if branch.casefold() == base.casefold() or branch.lower().startswith(("stepwise/", "refs/")):
        raise PullRefused("Choose another name for the branch.")
    # Windows cannot keep two names apart that differ only in big and small letters.
    taken = {name.casefold() for name in _branches(repo, "refs/heads")}
    if not own and branch.casefold() in taken:
        raise PullRefused(f"There is already a branch {branch}. Choose another name.")


def make(repo: Path, task: Task, pr: PullRequest) -> PullRequest:
    """Put the accepted code on a branch of its own, as one commit by the person."""
    before, head = task.pr, task.head
    same = before is not None and before.branch == pr.branch
    if before is not None and before.pushed and not (same and before.remote == pr.remote):
        raise PullRefused("It is pushed already, so its branch and remote stay the same.")
    _refuse_name(repo, pr.branch, pr.base, own=same)
    if f"branch refs/heads/{pr.branch}\n" in text(repo, "worktree", "list", "--porcelain") + "\n":
        raise PullRefused(f"The branch {pr.branch} is open in one of your folders. Leave it first.")
    if not _author(repo):
        raise PullRefused("Git does not know your name and email. Set user.name and user.email.")
    parent = before.pushed if before is not None and before.pushed else task.base
    commit = git(
        repo,
        *("-c", "user.useConfigOnly=true", "commit-tree", f"{head}^{{tree}}", "-p", parent),
        stdin=f"{pr.title}\n\n{pr.body}\n".encode(),
    )
    new = commit.decode().strip()
    ref = f"refs/heads/{pr.branch}"
    old = before.commit if same and before is not None else "0" * len(new)
    try:
        git(repo, "update-ref", "-m", "Stepwise", ref, new, old)
    except GitError as error:
        raise PullRefused(
            f"The branch {pr.branch} could not be set. Someone else changed it, or a branch with a "
            f"name like it is in the way. It was left as it is.\n{error}"
        ) from error
    return pr.model_copy(
        update={"commit": new, "source": head, "pushed": before.pushed if before else ""}
    )


def push(repo: Path, pr: PullRequest, shown: str) -> None:
    """Send the branch. `shown` is the address the person saw when they pressed."""
    remote = next((known for known in remotes(repo) if known.name == pr.remote), None)
    if remote is None:
        raise PullRefused(f"There is no remote {pr.remote} any more.")
    if remote.url != shown:
        raise PullRefused(f"{pr.remote} is another address now: {remote.url}. Look again first.")
    ref = f"refs/heads/{pr.branch}"
    if text(repo, "rev-parse", "-q", "--verify", ref) != pr.commit:
        raise PullRefused(f"The branch {pr.branch} was changed by someone else. Nothing was sent.")
    _refuse_lfs(repo, pr)
    try:
        # Refused by the other side if the branch is not exactly as we left it, or not new.
        git(
            repo,
            *("push", "--no-verify", "--no-follow-tags", "--no-signed"),
            *("--recurse-submodules=no", f"--force-with-lease={ref}:{pr.pushed}"),
            *("--", pr.remote, f"{pr.commit}:{ref}"),
            limit=PUSH_LIMIT,
        )
    except GitError as error:
        if "stale info" in str(error):
            there = "has changed there" if pr.pushed else "is already there"
            raise PullRefused(f"The branch {pr.branch} {there}. Nothing was sent.") from error
        raise


def _refuse_lfs(repo: Path, pr: PullRequest) -> None:
    """Such files are sent by a hook, and no hook of the repo runs here."""
    paths = _paths(repo, f"{pr.commit}^", pr.commit)
    said = git(repo, "check-attr", "-z", "--stdin", "filter", stdin="\0".join(paths).encode())
    if b"\0lfs\0" in said:
        raise PullRefused(
            f"This change has Git LFS files, which Stepwise cannot send. Run: git push "
            f"{pr.remote} {pr.branch}"
        )


def link(repo: Path, pr: PullRequest) -> str:
    """The page that opens the pull request, or empty when the server is not a known kind."""
    raw = git(repo, "remote", "get-url", "--", pr.remote, check=False).decode().strip()
    if "://" not in raw and (short := re.fullmatch(r"(?:[^@/\\:]+@)?([^/\\:]{2,}):(.+)", raw)):
        raw = f"ssh://{short[1]}/{short[2]}"
    try:
        parts = urlsplit(raw)
        host = parts.hostname or ""
    except ValueError:
        return ""
    path = parts.path.strip("/").removesuffix(".git")
    if parts.scheme not in ("https", "http", "ssh") or not re.fullmatch(r"[\w./~-]+", path):
        return ""
    if not re.fullmatch(r"[a-z0-9.-]+", host):
        return ""
    page = f"https://{host}/{path}"

    def q(words: str) -> str:
        return quote(words, safe="")

    # shortcut: the page is opened for the person to send. Upgrade to `gh pr create` once there
    # is a way to test it without publishing.
    if "github" in host:
        said = f"&title={q(pr.title)}&body={q(pr.body[:1500])}"
        return f"{page}/compare/{q(pr.base)}...{q(pr.branch)}?expand=1{said}"
    if "gitlab" in host:
        return (
            f"{page}/-/merge_requests/new?merge_request%5Bsource_branch%5D={q(pr.branch)}"
            f"&merge_request%5Btarget_branch%5D={q(pr.base)}"
            f"&merge_request%5Btitle%5D={q(pr.title)}"
        )
    if host == "bitbucket.org":
        return f"{page}/pull-requests/new?source={q(pr.branch)}&dest={q(pr.base)}"
    return ""
