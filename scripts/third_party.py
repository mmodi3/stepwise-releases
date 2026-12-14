"""Lists the packages the app ships: THIRD_PARTY.md, and all license texts beside the app."""

import json
import re
import subprocess
from importlib.metadata import Distribution, distribution
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent

INTRO = """# Third-party packages

Made by `uv run scripts/third_party.py`. The packages below ship inside the app. Their full license
texts are in `THIRD_PARTY_LICENSES.txt` beside the built app.

All are permissive (clr-loader is MIT). pyright and TypeScript are the language servers of the
editor. They run as programs of their own, unchanged.

The app also contains Python itself (PSF license), compiled with Nuitka (Apache-2.0, build only).
It starts, but does not contain, Claude Code, Git and the WebView2 runtime.

| Package | Version | License | From |
|---|---|---|---|
"""


def main() -> None:
    rows: list[tuple[str, str, str, str, str]] = [
        *python_packages(),
        *npm_packages("ui"),
        *npm_packages("servers"),
    ]
    rows.sort(key=lambda row: row[0].lower())
    table = "".join(f"| {' | '.join(row[:4])} |\n" for row in rows)
    (ROOT / "THIRD_PARTY.md").write_text(INTRO + table, "utf-8", newline="\n")
    texts = "\n\n".join(f"{'=' * 80}\n{row[0]} {row[1]}\n\n{row[4].strip()}" for row in rows)
    (ROOT / "build").mkdir(exist_ok=True)
    (ROOT / "build" / "THIRD_PARTY_LICENSES.txt").write_text(texts, "utf-8")
    print(f"{len(rows)} packages; without a license text: {[r[0] for r in rows if not r[4]]}")


def python_packages() -> list[tuple[str, str, str, str, str]]:
    listed = subprocess.run(
        ["uv", "export", "--frozen", "--no-dev", "--no-emit-project", "--no-hashes"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    rows: list[tuple[str, str, str, str, str]] = []
    for line in listed.splitlines():
        if found := re.match(r"([\w.-]+)==([^\s;]+)", line):
            try:
                package = distribution(found[1])
            except ModuleNotFoundError:
                continue  # only for another system
            rows.append((found[1], found[2], python_license(package), "PyPI", text_of(package)))
    return rows


def python_license(package: Distribution) -> str:
    meta = package.metadata
    for key in ("License-Expression", "License"):
        if key in meta and len(meta[key]) < 60:
            return meta[key]
    kinds = [c for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
    return ", ".join(kind.split(" :: ")[-1] for kind in kinds) or "see its text"


def text_of(package: Distribution) -> str:
    files = [
        f for f in package.files or [] if re.search(r"licen[sc]e|copying|notice", f.name, re.I)
    ]
    return "\n\n".join(
        Path(str(package.locate_file(f))).read_text("utf-8", "replace")
        for f in files
        if not f.name.endswith((".py", ".pyc"))
    )


def npm_packages(where: str) -> list[tuple[str, str, str, str, str]]:
    lock: dict[str, Any] = json.loads((ROOT / where / "package-lock.json").read_text("utf-8"))
    rows: list[tuple[str, str, str, str, str]] = []
    for path, entry in lock["packages"].items():
        folder = ROOT / where / path
        if not path or entry.get("dev") or entry.get("devOptional") or not folder.is_dir():
            continue
        texts = [
            f for f in folder.iterdir() if re.match(r"licen[sc]e|copying|notice", f.name, re.I)
        ]
        text = "\n\n".join(f.read_text("utf-8", "replace") for f in texts if f.is_file())
        name = path.split("node_modules/")[-1]
        rows.append((name, entry["version"], entry.get("license", "see its text"), "npm", text))
    return rows


if __name__ == "__main__":
    main()
