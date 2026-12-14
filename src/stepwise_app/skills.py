"""The skill and steering file that teach Claude Code and Kiro to hand a plan to Stepwise."""

from dataclasses import dataclass
from pathlib import Path

MARKER = "<!-- installed by Stepwise; stepwise-app install-skill updates it -->"
FOLDER = Path(__file__).with_name("agent_skills")


@dataclass(frozen=True)
class Target:
    name: str
    source: Path
    """Where the text is in the package."""
    folder: str
    """The agent's folder in the home folder, there when the agent is."""
    place: tuple[str, ...]
    """The file, below that folder."""


TARGETS = {
    "claude": Target(
        "claude",
        FOLDER / "claude" / "stepwise" / "SKILL.md",
        ".claude",
        ("skills", "stepwise", "SKILL.md"),
    ),
    "kiro": Target("kiro", FOLDER / "kiro" / "stepwise.md", ".kiro", ("steering", "stepwise.md")),
}


def text(name: str) -> str:
    return TARGETS[name].source.read_text("utf-8")


def is_ours(path: Path) -> bool:
    try:
        return MARKER in path.read_text("utf-8")
    except (OSError, UnicodeDecodeError):
        return False


def install(names: list[str], force: bool, out: list[str]) -> int:
    """Writes the files, adding what it did to `out`. 0 if all went well."""
    failed = 0
    for name in names:
        target = TARGETS[name]
        path = Path.home().joinpath(target.folder, *target.place)
        if path.exists() and not force and not is_ours(path):
            out.append(f"Skipped {path}: it is not Stepwise's. Use --force to replace it.")
            failed = 1
            continue
        new = text(name)
        try:
            if path.exists() and path.read_text("utf-8") == new:
                out.append(f"Up to date: {path}")
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(new, "utf-8", newline="\n")
        except (OSError, UnicodeError) as error:
            out.append(f"Could not write {path}: {error}")
            failed = 1
            continue
        out.append(f"Wrote {path}")
    return failed


def present() -> list[str]:
    """The agents that have a folder in the home folder."""
    return [name for name, target in TARGETS.items() if (Path.home() / target.folder).is_dir()]
