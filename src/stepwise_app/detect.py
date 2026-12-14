"""Guesses how a repo is set up and tested. The person confirms or changes the guess."""

import json
import tomllib
from pathlib import Path


def detect(root: Path) -> tuple[str, str]:
    """The setup command and the check command, each empty when unknown."""

    def has(*names: str) -> bool:
        return any((root / name).is_file() for name in names)

    if has("package.json"):
        test = _has_test_script(root / "package.json")
        for lock, tool, setup in (
            ("pnpm-lock.yaml", "pnpm", "pnpm install --frozen-lockfile"),
            ("yarn.lock", "yarn", "yarn install --frozen-lockfile"),
            ("package-lock.json", "npm", "npm ci"),
        ):
            if has(lock):
                return setup, f"{tool} test" if test else ""
        return "", "npm test" if test else ""
    if has("Cargo.toml"):
        return "", "cargo test"
    if has("go.mod"):
        return "", "go test ./..."
    tests = (root / "tests").is_dir() or any(root.glob("test_*.py"))
    if has("uv.lock"):
        group = _test_group(root / "pyproject.toml")
        return f"uv sync --frozen{group}", f"uv run --frozen{group} pytest" if tests else ""
    if has("pyproject.toml", "pytest.ini", "setup.py", "requirements.txt") or tests:
        return "", "python -m pytest" if tests else ""
    if has("pom.xml"):
        return "", "mvn test"
    if has("build.gradle", "build.gradle.kts"):
        return "", "gradlew test" if has("gradlew.bat") else "gradle test"
    if any(root.glob("*.sln")) or any(root.glob("*.csproj")):
        return "", "dotnet test"
    return "", ""


def _test_group(file: Path) -> str:
    """What uv must be told to install what the tests need. It installs `dev` by itself."""
    try:
        match tomllib.loads(file.read_text("utf-8")):
            case {"dependency-groups": {**groups}} if not {"tests", "test"}.isdisjoint(groups):
                return f" --group {'tests' if 'tests' in groups else 'test'}"
            case {"project": {"optional-dependencies": {**extras}}} if not {
                "tests",
                "test",
            }.isdisjoint(extras):
                return f" --extra {'tests' if 'tests' in extras else 'test'}"
            case _:
                return ""
    except (OSError, ValueError, RecursionError):
        return ""


def _has_test_script(file: Path) -> bool:
    try:
        match json.loads(file.read_text("utf-8")):
            case {"scripts": {"test": str()}}:
                return True
            case _:
                return False
    except (OSError, ValueError, RecursionError):
        return False
