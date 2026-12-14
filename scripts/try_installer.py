"""Installs, updates and removes the app for real, in a new folder, and leaves nothing behind.

Writes a Start menu entry and an entry in the list of apps while it runs. Does nothing if
Stepwise is installed already. Anything to run with the installed app can be given as a command,
with {app} where its path goes.
"""

import contextlib
import filecmp
import os
import subprocess
import sys
import tempfile
import winreg
from pathlib import Path

from installer import EXE, FOLDER, ROOT, pack, version

UNINSTALL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
MENU = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Stepwise.lnk"


def entries() -> list[str]:
    """The versions of Stepwise in Windows' list of apps."""
    found: list[str] = []
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        with winreg.OpenKey(root, UNINSTALL) as key:
            for number in range(winreg.QueryInfoKey(key)[0]):
                with (
                    contextlib.suppress(OSError),
                    winreg.OpenKey(key, winreg.EnumKey(key, number)) as app,
                ):
                    if winreg.QueryValueEx(app, "DisplayName")[0] == "Stepwise":
                        found.append(str(winreg.QueryValueEx(app, "DisplayVersion")[0]))
    return found


def msi(what: str, file: Path, *more: str) -> int:
    """What Windows' own installer answers: 0 when it worked."""
    log = file.with_suffix(".log")
    command = ["msiexec", what, str(file), "/qn", "/norestart", "/l*", str(log), *more]
    return subprocess.run(command).returncode


def long(path: Path) -> Path:
    return Path("\\\\?\\" + str(path))


def files(folder: Path) -> set[str]:
    return {
        os.path.relpath(os.path.join(place, name), long(folder))
        for place, _, names in os.walk(long(folder))
        for name in names
    }


def main() -> int:
    if entries() or MENU.exists():
        print("Stepwise is installed already, so nothing was tried.")
        return 1
    place = Path(tempfile.mkdtemp(dir=os.environ.get("KIROCREW_SCRATCH"), prefix="inst"))
    target = place / "App"
    first = ROOT / "build" / f"Stepwise-{version()}.msi"
    newer = place / "newer.msi"
    small = place / "small"  # the newer version has other files, so a left-over would show
    small.mkdir()
    kept = {EXE, "python312.dll"}  # these have a version, which Windows could go by
    for name in kept:
        (small / name).write_bytes((FOLDER / name).read_bytes())
    pack(small, newer, "99.0.0")
    try:
        assert msi("/i", first, f"INSTALLDIR={target}") == 0
        assert entries() == [version()] and MENU.is_file()
        wanted = files(FOLDER)
        assert files(target) == wanted
        assert all(
            filecmp.cmp(long(FOLDER) / name, long(target) / name, shallow=False) for name in wanted
        )
        print(f"installed: {len(wanted)} files, all the same as built")
        subprocess.run([target / EXE, "--help"], check=True, stdout=subprocess.DEVNULL)
        if sys.argv[1:]:
            subprocess.run(
                [a.replace("{app}", str(target / EXE)) for a in sys.argv[1:]], check=True
            )
        (target / "mine.txt").write_text("the person's own")

        assert msi("/i", first, f"INSTALLDIR={target}") == 0
        assert entries() == [version()]
        print("installed again over itself: one entry")
        assert msi("/i", newer, f"INSTALLDIR={target}") == 0
        assert entries() == ["99.0.0"] and files(target) == {*kept, "mine.txt"}
        print("updated: the old files are gone, the person's own file is not")
        assert msi("/i", first, f"INSTALLDIR={target}") != 0
        assert entries() == ["99.0.0"]
        print("an older one over a newer one: refused")
    finally:
        for file in (newer, first):
            msi("/x", file)
    assert entries() == [] and not MENU.exists()
    assert files(target) == {"mine.txt"}
    print("removed: no entry, no shortcut, only the person's own file is left")
    return 0


if __name__ == "__main__":
    sys.exit(main())
