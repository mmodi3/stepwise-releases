"""Prints plain release notes: the changes since the previous v* tag, or since the first commit.

    uv run scripts/release_notes.py [REF]

REF is the end of the range (default HEAD). If a v* tag is on REF itself, the one before it is
the start. Publishing the notes is done by hand.
"""

import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def git(*args: str) -> list[str]:
    done = subprocess.run(
        ["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=True
    )
    return done.stdout.splitlines()


def main() -> int:
    end = sys.argv[1] if len(sys.argv) > 1 else "HEAD"
    here = set(git("tag", "--points-at", end))
    tags = [t for t in git("tag", "--merged", end, "--list", "v*", "--sort=-v:refname")]
    before = next((t for t in tags if t not in here), None)
    if before is None:
        start, since = git("rev-list", "--max-parents=0", end)[-1], "the first commit"
        span = end
    else:
        start, since = before, before
        span = f"{before}..{end}"
    subjects = git("log", "--no-merges", "--reverse", "--pretty=format:%s", span)
    version = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
    print(f"Stepwise {version}")
    print(f"Changes since {since}:")
    print()
    for line in subjects:
        print(f"- {line}")
    if before is None:
        print(f"- {git('log', '-1', '--pretty=format:%s', start)[0]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
