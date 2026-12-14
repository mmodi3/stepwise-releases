"""Replays old commits to measure how well code outside a plan is found. No agent is used.

    uv run python scripts/benchmark.py RESULTS.jsonl CLONE...

Each clone must be a scratch clone with its history: it is checked out over and over, and nothing
in it is ever run. The rules were written down before the first run:

- A commit counts if it is no merge, changes 1 to 20 Python files, and changes or removes at least
  one definition that was there before, in a file that is not a test. The file with most such
  definitions is the seed (the first by name if equal). The newest 120 such commits per repo.
- The finder is given the repo as it was before the commit and the change of the seed alone. All
  other changes of the commit are hidden from it.
- Which definitions changed is told by Python's own parser, not by the finder's code.
- A hidden file is REALLY AFFECTED if the commit changed or removed at least one old line of it
  that uses the name of a changed definition. A file that only got new lines does not count.
- A warning (a file the finder lists) is RIGHT if the commit changed that file at all. The stricter
  count is given too: right only if really affected.
- Names shorter than 3 letters are not used for the labels.
"""

import ast
import asyncio
import json
import re
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from stepwise_app import reach
from stepwise_app.git import git, text
from stepwise_app.models import FileChange

COMMITS = 120
MOST_FILES = 20


def read(repo: Path, commit: str, path: str) -> str | None:
    if not text(repo, "ls-tree", commit, "--", f":(literal){path}"):
        return None
    body = git(repo, "cat-file", "blob", f"{commit}:{path}").decode("utf-8", "replace")
    return body.replace("\r\n", "\n")


def is_test(path: str) -> bool:
    parts = path.lower().split("/")
    name = parts[-1]
    return bool({"test", "tests"} & set(parts)) or name.startswith(("test_", "conftest"))


def definitions(body: str) -> dict[str, list[str]]:
    """Each definition by name, with what is its own: not what is nested in it."""
    found: dict[str, list[str]] = {}

    def own(node: ast.AST) -> str:
        inner = [
            child
            for child in ast.walk(node)
            if child is not node
            and isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
        ]
        whole = ast.dump(node)
        for child in inner:
            whole = whole.replace(ast.dump(child), "")
        return whole

    def visit(node: ast.AST, top: bool) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                found.setdefault(child.name, []).append(own(child))
                visit(child, isinstance(child, ast.ClassDef))
            elif isinstance(child, ast.Assign | ast.AnnAssign) and top:
                targets = child.targets if isinstance(child, ast.Assign) else [child.target]
                for target in targets:
                    if isinstance(target, ast.Name):
                        found.setdefault(target.id, []).append(ast.dump(child))
            elif not isinstance(child, ast.expr):
                visit(child, top)

    visit(ast.parse(body), True)
    return found


def changed(old: str, new: str | None) -> set[str]:
    before, after = definitions(old), definitions(new or "")
    return {
        name
        for name, parts in before.items()
        if len(name) >= 3 and sorted(parts) != sorted(after.get(name, []))
    }


def old_lines(repo: Path, parent: str, commit: str, path: str) -> list[str]:
    """Lines of the file that the commit changed or removed."""
    out = git(
        repo,
        *("diff", "--no-ext-diff", "--no-textconv", "--no-renames", "-U0", parent, commit),
        *("--", f":(literal){path}"),
    ).decode("utf-8", "replace")
    return [line[1:] for line in out.split("\n") if line.startswith("-") and line[:3] != "---"]


def uses(line: str, names: set[str]) -> bool:
    bare = re.sub(r"\"[^\"]*\"|'[^']*'", "''", line).split("#")[0]
    return bool(set(re.findall(r"[A-Za-z_]\w*", bare)) & names)


def cases(repo: Path) -> Iterator[dict[str, Any]]:
    """The commits that count, newest first, with what was hidden."""
    count = 0
    for line in text(repo, "log", "--no-merges", "--format=%H %P", "refs/benchmark").splitlines():
        commit, *parents = line.split()
        if len(parents) != 1:
            continue
        parent = parents[0]
        listed = git(repo, "diff", "--no-renames", "--name-status", "-z", parent, commit)
        parts = listed.decode("utf-8", "replace").split("\0")
        files = {path: kind for kind, path in zip(parts[::2], parts[1::2], strict=False)}
        python = {path: kind for path, kind in files.items() if path.endswith(".py")}
        if not 1 <= len(python) <= MOST_FILES:
            continue
        best: tuple[int, str, set[str]] | None = None
        for path in sorted(python):
            if python[path] == "A" or is_test(path):
                continue
            old, new = read(repo, parent, path), read(repo, commit, path)
            try:
                names = changed(old or "", new)
            except (SyntaxError, ValueError, RecursionError):
                continue
            if names and (best is None or len(names) > best[0]):
                best = (len(names), path, names)
        if best is None:
            continue
        _, seed, names = best
        hidden = sorted(path for path, kind in python.items() if path != seed and kind != "A")
        affected = [
            path
            for path in hidden
            if any(uses(line, names) for line in old_lines(repo, parent, commit, path))
        ]
        yield {
            "commit": commit,
            "parent": parent,
            "seed": seed,
            "names": sorted(names),
            "hidden": hidden,
            "affected": affected,
        }
        count += 1
        if count == COMMITS:
            return


async def replay(repo: Path, case: dict[str, Any]) -> list[dict[str, str]]:
    git(repo, "checkout", "-q", "-f", "--detach", case["parent"])
    git(repo, "clean", "-ffdxq")
    seed: str = case["seed"]
    old, new = read(repo, case["parent"], seed), read(repo, case["commit"], seed)
    found = await reach.find(repo, [FileChange(path=seed, old=old, new=new)], {seed.casefold()})
    return [{"path": place.path, "label": place.label} for place in found]


def main() -> int:
    out = Path(sys.argv[1])
    with out.open("w", encoding="utf-8", newline="\n") as file:
        for clone in sys.argv[2:]:
            repo = Path(clone).resolve()
            git(repo, "update-ref", "refs/benchmark", "origin/HEAD")
            number = 0
            for number, case in enumerate(cases(repo), 1):
                case["found"] = asyncio.run(replay(repo, case))
                file.write(json.dumps({"repo": repo.name, **case}) + "\n")
                file.flush()
                if number % 20 == 0:
                    print(repo.name, number, flush=True)
            print(repo.name, "done:", number, flush=True)
    summary(out)
    return 0


def share(part: int, whole: int) -> str:
    """With the range that a sample of this size leaves open (95%, Wilson)."""
    if not whole:
        return "0 of 0"
    p, z = part / whole, 1.96
    middle = (p + z * z / (2 * whole)) / (1 + z * z / whole)
    reach_ = z * (p * (1 - p) / whole + z * z / (4 * whole * whole)) ** 0.5 / (1 + z * z / whole)
    return f"{part} of {whole} = {p:.0%} ({max(0, middle - reach_):.0%} to {middle + reach_:.0%})"


def any_file(_: str) -> bool:
    return True


def no_test(path: str) -> bool:
    return not is_test(path)


def summary(file: Path) -> None:
    rows: list[dict[str, Any]] = [json.loads(line) for line in file.read_text("utf-8").splitlines()]
    print("\n| Repo | Commits | Affected files found | Warnings right | Right, strict |")
    print("|---|---|---|---|---|")
    for name in [*dict.fromkeys(row["repo"] for row in rows), "all"]:
        mine = [row for row in rows if name in (row["repo"], "all")]
        print(f"| {name} | {len(mine)} | " + " | ".join(numbers(mine, any_file)) + " |")
    print("\n| Kind | Affected files found | Warnings right | Right, strict |")
    print("|---|---|---|---|")
    print("| no tests | " + " | ".join(numbers(rows, no_test)) + " |")
    print("| only tests | " + " | ".join(numbers(rows, is_test)) + " |")
    for label in ("Found in code", "Maybe"):
        print(f"| {label} | " + " | ".join(numbers(rows, any_file, label)) + " |")


def numbers(rows: list[dict[str, Any]], keep: Callable[[str], bool], label: str = "") -> list[str]:
    found_of = wanted = right = strict = warned = 0
    for row in rows:
        found = {f["path"] for f in row["found"] if keep(f["path"]) and label in ("", f["label"])}
        affected = {path for path in row["affected"] if keep(path)}
        wanted += len(affected)
        found_of += len(affected & found)
        warned += len(found)
        right += len(found & set(row["hidden"]))
        strict += len(found & affected)
    return [share(found_of, wanted), share(right, warned), share(strict, warned)]


if __name__ == "__main__":
    sys.exit(main())
