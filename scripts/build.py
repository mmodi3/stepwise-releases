"""Builds the window, compiles the app into one folder, then tests the result.

On a Mac the folder is Stepwise.app, and a disk image (.dmg) is made from it.
With --ui, only builds the window. With --no-test, skips the tests of the result.
"""

import os
import re
import shutil
import subprocess
import sys
import time
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build"
MAC = sys.platform == "darwin"
BUNDLE = BUILD / "Stepwise.app"
# On a Mac, Nuitka puts the program and its files inside the bundle.
FOLDER = BUNDLE / "Contents" / "MacOS" if MAC else BUILD / "stepwise_app.dist"
APP = FOLDER / ("stepwise-app" if MAC else "stepwise-app.exe")
UI = ROOT / "ui"
LONG = "\\\\?\\"
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
STAMP = ROOT / "src" / "stepwise_app" / "_version.py"
SERVERS = ROOT / "servers"
SHIPPED = FOLDER / "stepwise_app" / "servers"


def build_window() -> int:
    npm = shutil.which("npm")
    if npm is None:
        print("Node.js is needed to build the window.")
        return 1
    # No scripts: a package must not run code here just by being installed.
    steps = (["ci", "--ignore-scripts", "--no-fund", "--no-audit"], ["run", "build"])
    return next(
        (code for step in steps if (code := subprocess.run([npm, *step], cwd=UI).returncode)), 0
    )


def stamp_version() -> None:
    """A compiled app has no package metadata, so the app carries its version as code."""
    text = STAMP.read_text("utf-8")
    stamped = re.sub(r'^VERSION = ".*"$', f'VERSION = "{VERSION}"', text, flags=re.M)
    if stamped != text:
        STAMP.write_text(stamped, "utf-8", newline="\n")


def long_path(path: Path) -> str:
    """Windows cuts paths at 260 letters, unless they are written like this."""
    return LONG + str(path) if sys.platform == "win32" else str(path)


def fetch_servers() -> int:
    """Put the pinned language servers where the app ships them."""
    npm = shutil.which("npm")
    assert npm is not None  # building the window found it
    command = [npm, "ci", "--ignore-scripts", "--no-fund", "--no-audit"]
    if failed := subprocess.run(command, cwd=SERVERS).returncode:
        return failed
    shipped = long_path(SHIPPED)
    shutil.rmtree(shipped, ignore_errors=True)
    packages = SERVERS / "node_modules"
    wanted = [packages / "pyright", *(packages / "@typescript").iterdir()]
    for package in wanted:
        inside = package.relative_to(packages)
        shutil.copytree(long_path(package), os.path.join(shipped, "node_modules", inside))
    return 0


def disk_image() -> int:
    """Stepwise-<version>.dmg: the app beside a link to Applications, to drag it there."""
    # Apple silicon runs no unsigned program, and Nuitka signs what it makes for use on this
    # kind of Mac ("ad-hoc"). It is not signed again here: codesign takes the program for the
    # whole bundle and refuses the language servers' files beside it.
    stage = BUILD / "dmg"
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir()
    subprocess.run(["ditto", str(BUNDLE), str(stage / BUNDLE.name)], check=True)
    (stage / "Applications").symlink_to("/Applications")
    image = BUILD / f"Stepwise-{VERSION}.dmg"
    image.unlink(missing_ok=True)
    made = subprocess.run(
        [
            *("hdiutil", "create", "-volname", "Stepwise", "-srcfolder", str(stage)),
            *("-ov", "-format", "UDZO", str(image)),
        ]
    )
    shutil.rmtree(stage, ignore_errors=True)
    if made.returncode == 0:
        print(f"Disk image: {image}", flush=True)
    return made.returncode


def speed() -> list[str]:
    """Careful with memory, unless STEPWISE_BUILD_FAST=1 says this computer has plenty."""
    if os.environ.get("STEPWISE_BUILD_FAST") == "1":
        return [f"--jobs={os.cpu_count() or 4}", "--lto=no"]
    return ["--jobs=4", "--low-memory"]


def main() -> int:
    if (failed := build_window()) or "--ui" in sys.argv:
        return failed
    began = time.monotonic()
    stamp_version()
    if MAC:
        system = [
            "--mode=app",
            "--macos-app-name=Stepwise",
            f"--macos-app-version={VERSION}",
            "--macos-signed-app-name=app.stepwise.desktop",
            "--include-package=webview.platforms.cocoa",  # pywebview picks it by name
            f"--macos-app-icon={ROOT / 'assets' / 'Stepwise.icns'}",
            # Changes made to other packages' code as it is compiled (see the file).
            f"--user-package-configuration-file={ROOT / 'scripts' / 'nuitka-packages.yml'}",
        ]
    else:
        # The Microsoft compiler must already be here. With no one to say yes, Nuitka's
        # offers to download other tools are refused.
        system = [
            "--mode=standalone",
            "--msvc=latest",
            "--experimental=force-dependencies-pefile",  # else it wants to download a tool
            "--windows-console-mode=attach",  # no black window when double-clicked
        ]
    if MAC:
        shutil.rmtree(BUNDLE, ignore_errors=True)
    built = subprocess.run(
        [
            *(sys.executable, "-m", "nuitka"),
            *system,
            # A Mac has no compiler to refuse a download for; Nuitka may fetch a helper there.
            *(["--assume-yes-for-downloads"] if MAC else []),
            "--remove-output",  # its work folder holds a copy of the environment, secrets too
            "--python-flag=-m",
            "--include-package-data=stepwise_app",
            # uvicorn finds these by name while it runs
            "--include-package=uvicorn",
            "--include-package=websockets",
            "--nofollow-import-to=webview.platforms.android",
            "--product-name=Stepwise",
            "--file-description=Stepwise",
            "--company-name=Stepwise",
            f"--product-version={VERSION}",
            *speed(),
            f"--output-dir={BUILD}",
            f"--output-filename={APP.name}",
            str(ROOT / "src" / "stepwise_app"),
        ],
        stdin=subprocess.DEVNULL,
    )
    if built.returncode != 0:
        return built.returncode
    if MAC and not APP.is_file():
        made = next(BUILD.glob("*.app"), None)  # older Nuitka names the bundle after the code
        if made is None:
            print("Nuitka made no .app")
            return 1
        made.rename(BUNDLE)
    if failed := fetch_servers():
        return failed
    subprocess.run([sys.executable, str(ROOT / "scripts" / "third_party.py")], check=True)
    shutil.copy(ROOT / "THIRD_PARTY.md", FOLDER)
    shutil.copy(BUILD / "THIRD_PARTY_LICENSES.txt", FOLDER)
    size = sum(file.stat().st_size for file in FOLDER.rglob("*") if file.is_file())
    print(
        f"Built in {time.monotonic() - began:.0f} seconds, {size / 1e6:.0f} MB: {FOLDER}",
        flush=True,
    )
    if MAC and (failed := disk_image()):
        return failed
    if "--no-test" in sys.argv:
        return 0
    return subprocess.run(
        [sys.executable, "-m", "pytest", "tests/test_app.py", "tests/test_window.py"],
        cwd=ROOT,
        env={**os.environ, "STEPWISE_APP": str(APP)},
    ).returncode


if __name__ == "__main__":
    raise SystemExit(main())
