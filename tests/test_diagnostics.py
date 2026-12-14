"""The diagnostics bundle: what helps whoever reads it, and nothing that must stay secret."""

import json
import logging
import sys
import zipfile
from pathlib import Path
from typing import Any

import httpx
import pytest

from conftest import begin, until
from stepwise_app import __version__, logs
from stepwise_app.diagnostics import redact_args, redact_settings
from stepwise_app.server import Service
from test_server import auth, play

SECRET = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4"


def read(path: str) -> dict[str, Any]:
    with zipfile.ZipFile(path) as zipped:
        return {name: zipped.read(name).decode("utf-8") for name in zipped.namelist()}


def test_what_looks_like_a_secret_is_hidden() -> None:
    assert redact_args(["--max-turns", "5", "--verbose"]) == ["--max-turns", "5", "--verbose"]
    assert redact_args([SECRET]) == ["<redacted>"]
    assert redact_args(["--api-key", "hunter2"]) == ["--api-key", "<redacted>"]
    assert redact_args(["--api-key=hunter2", "--debug=api"]) == [
        "--api-key=<redacted>",
        "--debug=api",
    ]
    assert redact_args(["--header", "Bearer abcdefghij"]) == ["--header", "<redacted>"]
    assert redact_args([12]) == ["<redacted>"]
    shown = redact_settings({"extra_args": [SECRET], "model": "opus", "api_token": "x"})
    assert shown == {"extra_args": ["<redacted>"], "model": "opus", "api_token": "<redacted>"}


def test_the_bundle(
    tmp_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, written: None
) -> None:
    monkeypatch.setenv("STEPWISE_CLAUDE_FLAVOUR", "tasty")
    monkeypatch.setenv("STEPWISE_SECRET_THING", "do-not-show-me")
    monkeypatch.setenv("STEPWISE_DEBUG", "1")

    async def scene(it: Service, web: httpx.AsyncClient) -> None:
        logs.setup(tmp_path, "INFO")
        work = begin(it, repo, "ask me and linger")
        await until(lambda: work.token and work.task.step("tone"))
        agent_token = work.token
        log = logging.getLogger("stepwise_app.test")
        log.info("window address http://127.0.0.1:1/#%s", it.token)  # a slip must not leak
        log.warning("agent used %s", agent_token)
        for handler in logging.getLogger().handlers:
            handler.flush()
        (tmp_path / "logs" / "stepwise.log.1").write_text(
            "2026-01-01T00:00:00.000 | INFO | old | rotated file\n", "utf-8"
        )
        # A hand-edited file may hold anything, including a secret in the extra words.
        it.settings.file.write_text(
            json.dumps({"model": "opus", "extra_args": ["--max-turns", "4", SECRET]}), "utf-8"
        )

        plain = await web.post("/api/diagnostics", json={"include_tasks": False}, headers=auth(it))
        assert plain.status_code == 200, plain.text
        path = plain.json()["path"]
        assert Path(path).parent == tmp_path / "diagnostics"
        assert Path(path).name.startswith("stepwise-diagnostics-") and path.endswith(".zip")
        digits = Path(path).stem.removeprefix("stepwise-diagnostics-")
        assert len(digits) == 15 and digits[8] == "-"
        files = read(path)
        assert set(files) == {
            "logs/stepwise.log",
            "logs/stepwise.log.1",
            "settings.json",
            "about.json",
            "tasks.json",
        }
        about = json.loads(files["about.json"])
        assert about["version"] == __version__
        assert about["data"] == str(tmp_path) and about["debug"] is True
        assert {"platform", "python", "claude", "programs", "git", "env"} <= set(about)
        assert {"found", "missing"} == set(about["programs"])
        assert about["claude"] == {
            "path": about["claude"]["path"],
            "version": about["claude"]["version"],
        }
        assert about["env"]["STEPWISE_CLAUDE_FLAVOUR"] == "tasty"
        assert about["env"]["STEPWISE_SECRET_THING"] == "<redacted>"
        assert "STEPWISE_CLAUDE" in about["env"] and "STEPWISE_HOME" in about["env"]
        settings = json.loads(files["settings.json"])
        assert settings == {"model": "opus", "extra_args": ["--max-turns", "4", "<redacted>"]}
        tasks = json.loads(files["tasks.json"])
        assert [t["id"] for t in tasks] == [work.task.id]
        assert tasks[0]["repo"] == str(repo) and tasks[0]["step_count"] == len(work.task.steps)
        assert {"id", "type", "status"} == set(tasks[0]["steps"][0])
        assert "events" not in tasks[0]
        assert "rotated file" in files["logs/stepwise.log.1"]
        assert "agent used" in files["logs/stepwise.log"]

        full = await web.post("/api/diagnostics", json={"include_tasks": True}, headers=auth(it))
        more = read(full.json()["path"])
        events = json.loads(more["tasks.json"])[0]["events"]
        assert events[0]["kind"] == "new" and all({"kind", "body"} == set(e) for e in events)
        assert full.json()["path"] != path  # never over an earlier bundle

        for everything in (files, more):
            joined = "\n".join(everything.values())
            for forbidden in (it.token, agent_token, SECRET, "do-not-show-me"):
                assert forbidden not in joined
        assert it.token not in more["logs/stepwise.log"]

    play(tmp_path, scene)


def test_a_corrupt_settings_file_is_still_bundled(tmp_path: Path) -> None:
    async def scene(it: Service, web: httpx.AsyncClient) -> None:
        it.settings.file.write_text('{"model": "x", token: "' + SECRET[:10] + '" nope', "utf-8")
        answer = await web.post("/api/diagnostics", json={}, headers=auth(it))
        files = read(answer.json()["path"])
        settings = json.loads(files["settings.json"])
        assert "not valid JSON" in settings["file"]
        assert settings["text"].startswith('{"model": "x"')
        assert json.loads(files["tasks.json"]) == []
        assert "logs/stepwise.log" not in files  # nothing was ever logged here

    play(tmp_path, scene)


def test_about(tmp_path: Path) -> None:
    async def scene(it: Service, web: httpx.AsyncClient) -> None:
        found = (await web.get("/api/about", headers=auth(it))).json()
        assert set(found) == {"version", "platform", "python", "claude", "data", "debug"}
        assert found["version"] == __version__
        assert found["python"].startswith("3.")
        assert found["data"] == str(tmp_path) and found["debug"] is False
        assert found["claude"]["path"] == sys.executable  # what STEPWISE_CLAUDE names first
        assert found["claude"]["version"] is None  # and it is not Claude Code
        assert (await web.get("/api/about")).status_code == 403

    play(tmp_path, scene)


def test_the_version_in_the_code_is_the_one_in_pyproject() -> None:
    import tomllib

    root = Path(__file__).resolve().parent.parent
    wanted = tomllib.loads((root / "pyproject.toml").read_text("utf-8"))["project"]["version"]
    assert __version__ == wanted  # scripts/build.py stamps it before compiling
