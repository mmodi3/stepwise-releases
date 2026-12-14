"""Starts a built Stepwise the way a person's computer would, and asks it a few things.

    uv run scripts/smoke.py PATH_TO_stepwise-app [--full]

It runs `open --serve` with STEPWISE_HOME in a new temporary folder, reads the address of the
page and its secret from what the app prints, and talks to the local server as the window does.
Basic: the app starts and answers /api/home. --full also asks for the version, the settings, the
log, a diagnostics file and the check for a newer version. Exits 1, saying what failed, if any
of that fails. Nothing here touches the person's own data.
"""

import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import tomllib
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
START = 90
"""Seconds the app has to print its address."""
WIN = sys.platform == "win32"


class Failed(Exception):
    pass


def check(condition: object, message: str) -> None:
    if not condition:
        raise Failed(message)


def launch(exe: Path, home: Path) -> subprocess.Popen[str]:
    env = {**os.environ, "STEPWISE_HOME": str(home)}
    command = [str(exe), "open", "--serve"]
    if sys.platform == "win32":  # spelled out so the type checker follows it
        return subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            env=env,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,  # so Ctrl+Break reaches only it
        )
    return subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        encoding="utf-8",
        env=env,
        start_new_session=True,
    )


def address(app: subprocess.Popen[str], seen: list[str]) -> str:
    """The first line the app prints that is an address; every line is kept in `seen`."""
    assert app.stdout
    found: list[str] = []
    ready = threading.Event()

    def read() -> None:
        assert app.stdout
        for line in app.stdout:
            seen.append(line.rstrip())
            if not found and line.startswith("http://") and "#" in line:
                found.append(line.strip())
                ready.set()
        ready.set()  # the app ended without an address

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    ready.wait(START)
    check(found, f"the app printed no address within {START} s; it printed: {seen or 'nothing'}")
    return found[0]


class Client:
    def __init__(self, url: str) -> None:
        parts = urlsplit(url)
        self.origin = f"{parts.scheme}://{parts.netloc}"
        self.token = parts.fragment

    def call(self, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(
            self.origin + path,
            data=data,
            method=method,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Origin": self.origin,
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                status, raw = response.status, response.read()
        except urllib.error.HTTPError as error:
            status, raw = error.code, error.read()
        try:
            return status, json.loads(raw)
        except ValueError:
            return status, raw.decode("utf-8", "replace")

    def ok(self, method: str, path: str, body: Any = None) -> Any:
        status, answer = self.call(method, path, body)
        check(status == 200, f"{method} {path} answered {status}: {str(answer)[:300]}")
        return answer


def find(value: object, key: str) -> list[object]:
    """Every value under the name `key`, however deep."""
    found: list[object] = []
    if isinstance(value, dict):
        for name, inner in cast("dict[str, object]", value).items():
            if name == key:
                found.append(inner)
            found += find(inner, key)
    elif isinstance(value, list):
        for inner in cast("list[object]", value):
            found += find(inner, key)
    return found


def strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in cast("dict[str, object]", value).values() for s in strings(v)]
    if isinstance(value, list):
        return [s for v in cast("list[object]", value) for s in strings(v)]
    return []


def basic(client: Client) -> None:
    home = client.ok("GET", "/api/home")
    check(isinstance(home, dict), f"/api/home did not answer an object: {home!r}"[:300])
    print("ok  GET /api/home", flush=True)
    # The guard must refuse a call without the secret.
    plain = urllib.request.Request(client.origin + "/api/home")
    try:
        urllib.request.urlopen(plain, timeout=30)
        raise Failed("/api/home answered without the secret")
    except urllib.error.HTTPError as error:
        check(error.code == 403, f"/api/home without the secret answered {error.code}, not 403")
    print("ok  /api/home refuses a call without the secret", flush=True)


def full(client: Client, home: Path) -> None:
    wanted = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
    about = client.ok("GET", "/api/about")
    versions = find(about, "version")
    check(wanted in versions, f"/api/about says version {versions}, pyproject says {wanted}")
    print(f"ok  GET /api/about (version {wanted})", flush=True)

    client.ok("GET", "/api/settings")
    client.ok("POST", "/api/settings", {"values": {"log_level": "DEBUG"}})
    after = client.ok("GET", "/api/settings")
    levels = find(after, "log_level")
    check(
        any(x == "DEBUG" or "DEBUG" in strings(x) for x in levels),
        f"GET /api/settings after the change shows log_level {levels}",
    )
    print("ok  settings: log_level DEBUG is kept", flush=True)

    logs = client.ok("GET", "/api/logs?lines=50")
    check(any(s.strip() for s in strings(logs)), f"/api/logs is empty: {logs!r}"[:300])
    print("ok  GET /api/logs", flush=True)

    made = client.ok("POST", "/api/diagnostics", {"include_tasks": False})
    files = [s for s in strings(made) if s.lower().endswith(".zip")]
    check(files, f"/api/diagnostics names no .zip: {made!r}"[:300])
    path = Path(files[0])
    if not path.is_absolute():
        path = home / path
    check(path.is_file(), f"the diagnostics file {path} does not exist")
    with zipfile.ZipFile(path) as bundle:
        names = bundle.namelist()
    check("about.json" in names, f"{path.name} has no about.json; it has {names}")
    check(any(n.startswith("logs/") for n in names), f"{path.name} has no logs/; it has {names}")
    print(f"ok  POST /api/diagnostics ({path.name}: {len(names)} files)", flush=True)

    status, update = client.call("GET", "/api/update?force=false")
    check(status == 200, f"/api/update?force=false answered {status}: {str(update)[:300]}")
    print("ok  GET /api/update (a network error in its answer is fine)", flush=True)


def stop(app: subprocess.Popen[str]) -> str:
    """Ends the app the way a person's Ctrl+C (Ctrl+Break on Windows) does."""
    if app.poll() is not None:
        return f"the app had already ended, with code {app.returncode}"
    if sys.platform == "win32":
        app.send_signal(signal.CTRL_BREAK_EVENT)
    else:
        app.send_signal(signal.SIGINT)
    try:
        app.wait(30)
    except subprocess.TimeoutExpired:
        app.kill()
        app.wait(30)
        return "the app did not end within 30 s of the interrupt, so it was killed"
    return ""


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = {a for a in sys.argv[1:] if a.startswith("--")}
    if len(args) != 1 or flags - {"--full"}:
        print(__doc__)
        return 2
    exe = Path(args[0]).resolve()
    if not exe.is_file():
        print(f"SMOKE FAILED: {exe} is not a file")
        return 1
    seen: list[str] = []
    with tempfile.TemporaryDirectory(prefix="stepwise-smoke-") as folder:
        home = Path(folder) / "home"
        app = launch(exe, home)
        problem = ""
        try:
            client = Client(address(app, seen))
            print(f"app is up at {client.origin}", flush=True)
            basic(client)
            if "--full" in flags:
                full(client, home)
        except Failed as error:
            problem = str(error)
        except OSError as error:
            problem = f"{type(error).__name__}: {error}"
        finally:
            note = stop(app)
        if problem:
            print(f"SMOKE FAILED: {problem}")
            print("what the app printed:\n  " + "\n  ".join(seen[-40:]))
            return 1
        if note:
            print(f"note: {note}")
            if not WIN:  # on Windows a program that is not told to catch Ctrl+Break just ends
                print("SMOKE FAILED: the app did not stop cleanly")
                return 1
    print("SMOKE OK" + (" (full)" if "--full" in flags else " (basic)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
