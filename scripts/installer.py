"""Packs the compiled app into one Windows installer (.msi), with nothing but Python's own tools.

It installs for this person only, so it needs no administrator. Windows itself does the copying,
the undoing when something fails, and the uninstalling. Run scripts/build.py first.

STEPWISE_SIGN can name a command that signs a file, with {file} where its path goes. The app is
signed before it is packed, and the installer after.
"""

import msilib
import os
import subprocess
import sys
import tomllib
from msilib import schema, sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
FOLDER = ROOT / "build" / "stepwise_app.dist"
APP = FOLDER / "stepwise-app.exe"
EXE = APP.name
UPGRADE = "{6B0E5F0C-2C0B-4E5B-9B44-2B7B3B0A6D51}"
"""What all versions have in common. It must never change."""
NO_ADMIN = 8
"""Says in the file's summary that no administrator is needed."""


def sign(file: Path) -> None:
    if command := os.environ.get("STEPWISE_SIGN"):
        subprocess.run(command.replace("{file}", str(file)), shell=True, check=True)


def version() -> str:
    with (ROOT / "pyproject.toml").open("rb") as file:
        return tomllib.load(file)["project"]["version"]


def pack(app: Path, target: Path, version: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    database = msilib.init_database(
        str(target), schema, "Stepwise", msilib.gen_uuid(), version, "Stepwise"
    )
    summary = database.GetSummaryInformation(20)
    summary.SetProperty(msilib.PID_TITLE, f"Stepwise {version}")
    summary.SetProperty(msilib.PID_APPNAME, "Stepwise")
    summary.SetProperty(msilib.PID_WORDCOUNT, 2 | NO_ADMIN)
    summary.Persist()
    msilib.add_tables(database, sequence)
    msilib.add_data(
        database,
        "Property",
        [
            ("UpgradeCode", UPGRADE),
            ("ARPNOMODIFY", "1"),
            ("ARPNOREPAIR", "1"),
            ("SecureCustomProperties", "OLDER;NEWER"),
            # a: copy every file. Else Windows leaves out one it thinks is there in this version,
            # although the older app, and that file with it, is removed first.
            ("REINSTALLMODE", "amus"),
        ],
    )
    msilib.add_data(
        database,
        "Upgrade",
        [
            # 256 and 512: the named versions themselves count too. 2: only look, do not remove.
            (UPGRADE, "0.0.0", version, None, 256 | 512, None, "OLDER"),
            (UPGRADE, version, None, None, 2, None, "NEWER"),
        ],
    )
    msilib.add_data(
        database,
        "LaunchCondition",
        [("NOT NEWER OR Installed", "A newer Stepwise is installed already.")],
    )
    add_actions(database)

    cab = msilib.CAB("stepwise.cab")
    feature = msilib.Feature(database, "Stepwise", "Stepwise", "The app", 1, directory="INSTALLDIR")
    feature.set_current()
    msilib.Directory(database, cab, None, str(app.parent), "TARGETDIR", "SourceDir")
    menu = [("ProgramMenuFolder", "TARGETDIR", "."), ("LocalAppDataFolder", "TARGETDIR", ".")]
    msilib.add_data(database, "Directory", menu)
    msilib.add_data(database, "Directory", [("ProgramsHere", "LocalAppDataFolder", "Programs")])
    folders = {app: msilib.Directory(database, cab, None, str(app), "INSTALLDIR", "Stepwise")}
    run(
        database,
        "UPDATE Directory SET Directory_Parent='ProgramsHere' WHERE Directory='INSTALLDIR'",
    )
    for place, names, files in os.walk(app):
        here = Path(place)
        names.sort()
        if here != app:
            above = folders[here.parent]
            short = above.make_short(here.name)
            folders[here] = msilib.Directory(
                database, cab, above, here.name, f"D{len(folders)}", f"{short}|{here.name}"
            )
        folder = folders[here]
        if files:
            key = EXE if EXE in files else sorted(files)[0]
            folder.start_component(f"C{len(folders)}", feature, 0, key)
            for name in sorted(files):
                folder.add_file(name)
    main = folders[app].component
    msilib.add_data(
        database,
        "Shortcut",
        [
            (
                *("StartMenu", "ProgramMenuFolder", "Stepwise", main, f"[INSTALLDIR]{EXE}"),
                *(None, "Plan, review and build a change", None, None, None, None, "INSTALLDIR"),
            )
        ],
    )
    cab.commit(database)
    database.Commit()


def add_actions(database: Any) -> None:
    # 34: start a program from a folder. 192: do not wait for it.
    start = ("OpenIt", 34 | 192, "INSTALLDIR", f'"[INSTALLDIR]{EXE}"')
    msilib.add_data(database, "CustomAction", [start])
    opens = ("OpenIt", "NOT Installed AND UILevel>2 AND NOT NOOPEN", 6700)
    msilib.add_data(database, "InstallExecuteSequence", [opens])
    # Other versions are looked for before that is asked about, and the older one goes first, so
    # that none of its files are left between the new ones.
    for table, name, number in (
        ("InstallUISequence", "FindRelatedProducts", 25),
        ("InstallExecuteSequence", "FindRelatedProducts", 25),
        ("InstallExecuteSequence", "RemoveExistingProducts", 1450),
    ):
        run(database, f"UPDATE {table} SET Sequence={number} WHERE Action='{name}'")


def run(database: Any, sql: str) -> None:
    view = database.OpenView(sql)
    view.Execute(None)
    view.Close()


def main() -> int:
    if not APP.is_file():
        print("Run scripts/build.py first.")
        return 1
    sign(APP)
    target = ROOT / "build" / f"Stepwise-{version()}.msi"
    # The long way of writing a path, as Windows cuts the short one at 260 letters.
    pack(Path(rf"\\?\{FOLDER}"), target, version())
    sign(target)
    print(f"{target}: {target.stat().st_size / 1e6:.0f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
