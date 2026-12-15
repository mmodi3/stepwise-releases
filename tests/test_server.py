"""Who may use the local server, and what it refuses."""

import asyncio
import json
import logging
import os
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from conftest import begin, is_alive, quiet, serving, until
from stepwise_app import inbox, logs
from stepwise_app.claude import ClaudeCode
from stepwise_app.discover import Found
from stepwise_app.mcp import Tool, ToolError, answer
from stepwise_app.server import WEB, Service, make_app
from stepwise_app.settings import DEFAULTS
from stepwise_app.store import Store


def play(home: Path, scene: Callable[[Service, httpx.AsyncClient], Awaitable[None]]) -> None:
    async def go() -> None:
        async with serving(home) as service, httpx.AsyncClient(base_url=service.origin) as web:
            await scene(service, web)

    asyncio.run(go())


def auth(service: Service) -> dict[str, str]:
    return {"Authorization": f"Bearer {service.token}"}


def test_only_our_page_may_use_it(tmp_path: Path) -> None:
    async def scene(it: Service, web: httpx.AsyncClient) -> None:
        good = auth(it)
        assert (await web.get("/api/home", headers=good)).status_code == 200
        for bad in (
            {},
            {"Authorization": "Bearer wrong"},
            {"Authorization": "Bearer é".encode()},
            {**good, "Host": f"localhost:{it.port}"},
            {**good, "Host": "evil.example"},
            {**good, "Origin": "http://evil.example"},
            {**good, "Origin": "null"},
            {**good, "Origin": f"http://127.0.0.1:{it.port + 1}"},
        ):
            answer = await web.get("/api/home", headers=bad)  # pyright: ignore[reportArgumentType]
            assert answer.status_code == 403, bad
        rebound = await web.get("/", headers={"Host": f"evil.example:{it.port}"})
        assert rebound.status_code == 403

    play(tmp_path, scene)


def test_the_agents_door(tmp_path: Path, repo: Path) -> None:
    async def scene(it: Service, web: httpx.AsyncClient) -> None:
        ask = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        assert (await web.post("/mcp", json=ask)).status_code == 401
        # With no agent running, no secret works: not an empty one, not the window's.
        for token in ("", it.token):
            answer = await web.post(
                "/mcp", json=ask, headers={"Authorization": f"Bearer {token}".strip()}
            )
            assert answer.status_code == 401
        work = begin(it, repo, "ask me and linger")
        await until(lambda: work.token and work.task.step("tone"))
        mine = {"Authorization": f"Bearer {work.token}"}
        listed = (await web.post("/mcp", json=ask, headers=mine)).json()
        names = [tool["name"] for tool in listed["result"]["tools"]]
        assert names == [
            "decision",
            "plan",
            "propose_code",
            "propose_command",
            "no_change",
            "checked",
            "finish",
        ]
        page = {**mine, "Origin": it.origin}
        assert (await web.post("/mcp", json=ask, headers=page)).status_code == 403
        assert (await web.post("/mcp", content=b"{", headers=mine)).status_code == 400
        assert (await web.get("/api/home", headers=mine)).status_code == 403
        work.stop()
        await until(lambda: quiet(work))
        assert (await web.post("/mcp", json=ask, headers=mine)).status_code == 401

    play(tmp_path / "home", scene)


def test_the_live_socket(tmp_path: Path) -> None:
    async def scene(it: Service, web: httpx.AsyncClient) -> None:
        url = f"ws://127.0.0.1:{it.port}/api/live"
        hello = json.dumps({"token": it.token, "task": None})
        with pytest.raises(InvalidStatus):
            async with connect(url, origin="http://evil.example"):  # pyright: ignore
                pass
        async with connect(url, origin=it.origin) as socket:  # pyright: ignore
            await socket.send(json.dumps({"token": "wrong", "task": None}))
            with pytest.raises(ConnectionClosed):
                await socket.recv()
        async with connect(url, origin=it.origin) as socket:  # pyright: ignore
            await socket.send(hello)
            await until(lambda: it.pages == 1)
        await until(lambda: it.pages == 0)

    play(tmp_path, scene)


@pytest.mark.skipif(not WEB.exists(), reason="the window is not built")
def test_the_page_may_load_only_our_own_code(tmp_path: Path) -> None:
    async def scene(it: Service, web: httpx.AsyncClient) -> None:
        page = await web.get("/")
        policy = page.headers["content-security-policy"]
        assert "default-src 'none'" in policy
        assert "script-src 'self';" in policy
        assert "unsafe" not in policy
        assert it.token not in page.text
        for path in ("/assets/../index.html", "/assets/%2e%2e/%2e%2e/server.py", "/server.py"):
            assert (await web.get(path)).status_code == 404

    play(tmp_path, scene)


def test_a_task_through_the_window(tmp_path: Path, repo: Path) -> None:
    async def scene(it: Service, web: httpx.AsyncClient) -> None:
        web.headers.update(auth(it))

        async def post(to: str, **body: Any) -> httpx.Response:
            return await web.post(f"/api/{to}", json=body)

        opened = (await post("repo/open", path=str(repo / "."))).json()
        assert opened["check"] == "python -m pytest"
        assert not opened["confirmed"]
        assert (await post("tasks", path=str(repo), message="ask me")).status_code == 409
        assert (await post("repo/open", path="relative")).status_code == 409
        assert (await post("repo/open", path=str(tmp_path / "no"))).status_code == 400
        two_lines = await post("repo/confirm", path=str(repo), setup="", check="a\nb")
        assert two_lines.status_code == 422
        await post("repo/confirm", path=str(repo), setup="", check="")
        id = (await post("tasks", path=str(repo), message="ask me")).json()["id"]
        work = it.work(id)
        await until(lambda: work.task.waiting() and quiet(work))
        row = (await web.get("/api/home")).json()["tasks"][0]
        assert (row["waiting"], row["line"], row["applied"]) == (1, [], False)
        assert (await post(f"tasks/{id}/steps/tone/accept", revision=0)).status_code == 409
        assert (await post(f"tasks/{id}/steps/tone/answer", text="  ")).status_code == 422
        assert (await post(f"tasks/{id}/steps/tone/answer", text="Hey")).status_code == 200
        assert (await post(f"tasks/{id}/steps/tone/answer", text="Hey")).status_code == 409
        assert (await post("tasks/none/start")).status_code == 409
        assert (await web.get("/api/home")).json()["tasks"][0]["id"] == id
        assert (await web.get("/api/agent")).json()["problem"] == ""
        assert not work.task.auto

        # The mode a request from the command line asked for is set as the task starts.
        auto = (await post("tasks", path=str(repo), message="ask me", auto=True)).json()["id"]
        assert it.work(auto).task.auto
        assert ("auto", {"auto": True}) in it.store.events(auto)

    play(tmp_path / "home", scene)


def test_signed_out_is_said_plainly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def scene(it: Service, web: httpx.AsyncClient) -> None:
        async def problem() -> str:
            return (await web.get("/api/agent", headers=auth(it))).json()["problem"]

        monkeypatch.setenv("FAKE_SIGNED_OUT", "1")
        assert "not signed in" in await problem()
        monkeypatch.delenv("STEPWISE_CLAUDE")
        monkeypatch.setattr("stepwise_app.claude.candidates", lambda: iter(()))
        assert "not found" in await problem()

    play(tmp_path, scene)


def test_closing_the_app_ends_the_agent(tmp_path: Path, repo: Path) -> None:
    pids: list[int] = []

    async def scene(it: Service, web: httpx.AsyncClient) -> None:
        work = begin(it, repo, "ask me and linger")
        await until(lambda: work.agent_alive and work.task.step("tone"))
        pids.append(work._run._transport.get_pid())  # pyright: ignore
        assert is_alive(pids[0])

    play(tmp_path / "home", scene)
    assert not is_alive(pids[0])


def test_the_tool_protocol() -> None:
    async def call(arguments: Any) -> str:
        if not arguments:
            raise ToolError("say something")
        return f"got {arguments}"

    tools = [Tool("echo", "Says it back", {"type": "object"}, call)]

    def ask(method: str, **params: Any) -> Any:
        return asyncio.run(
            answer({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, tools)
        )

    assert (
        ask("initialize", protocolVersion="2025-06-18")["result"]["protocolVersion"] == "2025-06-18"
    )
    assert ask("initialize", protocolVersion="1999")["result"]["protocolVersion"] == "2025-11-25"
    assert ask("tools/list")["result"]["tools"][0]["name"] == "echo"
    assert not ask("tools/call", name="echo", arguments={"a": 1})["result"]["isError"]
    assert ask("tools/call", name="echo")["result"]["isError"]
    assert ask("tools/call", name="other")["error"]["code"] == -32601
    assert ask("server/discover")["error"]["code"] == -32601
    assert asyncio.run(answer({"method": "notifications/initialized"}, tools)) is None
    odds: list[Any] = [None, [], "x", 3, {}, {"id": 1}]
    for odd in odds:
        reply = asyncio.run(answer(odd, tools))
        assert reply is not None and "error" in reply


def test_settings_over_the_api(tmp_path: Path) -> None:
    async def scene(it: Service, web: httpx.AsyncClient) -> None:
        got = (await web.get("/api/settings", headers=auth(it))).json()
        assert set(got) == {"values", "defaults", "file", "restart"}
        assert got["values"] == got["defaults"] == DEFAULTS
        assert got["file"] == str(tmp_path / "settings.json") and got["restart"] == ["debug"]
        sent = {"values": {"model": "opus", "theme": "dark", "extra_args": ["--max-turns", "3"]}}
        kept = (await web.post("/api/settings", json=sent, headers=auth(it))).json()
        assert kept["values"] == {**DEFAULTS, **sent["values"]}
        assert kept == (await web.get("/api/settings", headers=auth(it))).json()
        assert json.loads((tmp_path / "settings.json").read_text("utf-8"))["model"] == "opus"
        for bad, message in (
            ({"values": {"nothing": 1}}, "not a setting"),
            ({"values": {"theme": "pink"}}, "theme must be one of"),
            ({"values": {"extra_args": ["--tools", "Bash"]}}, "loosen"),
            ({"values": {"model": "ok", "log_level": "LOUD"}}, "log_level"),
            ({"values": {"update_repo": "x"}}, "owner/name"),
        ):
            answer = await web.post("/api/settings", json=bad, headers=auth(it))
            assert answer.status_code == 400, bad
            assert message in answer.json()["error"] and "detail" not in answer.json()
        assert (
            await web.post("/api/settings", json={"values": 5}, headers=auth(it))
        ).status_code == 422
        assert (await web.get("/api/settings")).status_code == 403
        assert (await web.get("/api/settings", headers=auth(it))).json()["values"][
            "model"
        ] == "opus"
        # The theme the page first paints with follows the setting, whichever way it was set.
        await web.post("/api/theme", json={"theme": "light"}, headers=auth(it))
        assert it.settings.current()["theme"] == "light"

    play(tmp_path, scene)


def test_a_hand_edit_is_picked_up_by_the_running_app(tmp_path: Path, written: None) -> None:
    async def scene(it: Service, web: httpx.AsyncClient) -> None:
        logs.setup(tmp_path, "INFO")
        file = tmp_path / "settings.json"
        file.write_text('{"model": "by-hand", "log_level": "DEBUG"}', "utf-8")
        got = (await web.get("/api/settings", headers=auth(it))).json()
        assert got["values"]["model"] == "by-hand"
        assert it.agent.tune().model == "by-hand"  # the next run uses it
        assert logging.getLogger("stepwise_app").level == logging.DEBUG
        file.write_text("{ broken", "utf-8")
        os.utime(file, ns=(1, 1))
        assert (await web.get("/api/settings", headers=auth(it))).json()["values"] == DEFAULTS
        assert it.agent.tune().model == ""
        assert logging.getLogger("stepwise_app").level == logging.INFO

    play(tmp_path, scene)


def test_the_settings_file_is_watched_without_anyone_asking(tmp_path: Path, written: None) -> None:
    async def scene(it: Service, web: httpx.AsyncClient) -> None:
        logs.setup(tmp_path, "INFO")
        (tmp_path / "settings.json").write_text('{"log_level": "WARNING"}', "utf-8")
        await until(lambda: logging.getLogger("stepwise_app").level == logging.WARNING, 8)

    play(tmp_path, scene)


def test_the_claude_path_follows_the_agent_choice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    program = tmp_path / "bin" / "claude"
    program.parent.mkdir()
    program.write_text("")
    other = tmp_path / "bin" / "other"
    other.write_text("")

    def look_at(path: Path) -> Found | None:
        return Found("claude", "Claude Code", "1.0.0", str(path)) if path == program else None

    monkeypatch.setattr("stepwise_app.service.look_at", look_at)

    async def scene(it: Service, web: httpx.AsyncClient) -> None:
        refused = await web.post(
            "/api/settings", json={"values": {"claude_path": str(other)}}, headers=auth(it)
        )
        assert refused.status_code == 400 and "as Claude Code does" in refused.json()["error"]
        assert it.settings.current()["claude_path"] == "" and not it.settings.file.exists()
        good = {"values": {"claude_path": str(program), "model": "m"}}
        got = (await web.post("/api/settings", json=good, headers=auth(it))).json()
        assert got["values"]["claude_path"] == str(program)
        assert it.store.setting("agent") == str(program) and it.agent.chosen == str(program)
        cleared = {"values": {"claude_path": ""}}
        await web.post("/api/settings", json=cleared, headers=auth(it))
        assert it.store.setting("agent") == "" and it.agent.chosen == ""
        # The other way round: the agent chosen in the window lands in the file.
        await web.post("/api/agent/use", json={"path": str(program)}, headers=auth(it))
        assert it.settings.current()["claude_path"] == str(program)
        # And a hand edit that names it, or empties it, is followed.
        it.settings.file.write_text('{"claude_path": ""}', "utf-8")
        os.utime(it.settings.file, ns=(7, 7))
        await web.get("/api/settings", headers=auth(it))
        assert it.store.setting("agent") == ""

    play(tmp_path, scene)


def test_what_was_chosen_before_the_file_existed_is_kept(tmp_path: Path) -> None:
    Store(tmp_path / "stepwise.db").set("agent", "/some/claude")
    Store(tmp_path / "stepwise.db").set("theme", "dark")
    service = Service(tmp_path, ClaudeCode())
    assert service.settings.current()["claude_path"] == "/some/claude"
    assert service.settings.current()["theme"] == "dark"
    assert service.agent.chosen == "/some/claude"
    asyncio.run(service.close())


def test_logs_over_the_api(tmp_path: Path, written: None) -> None:
    async def scene(it: Service, web: httpx.AsyncClient) -> None:
        logs.setup(tmp_path, "DEBUG")
        log = logging.getLogger("stepwise_app.test")
        log.info("one")
        log.debug("two")
        try:
            raise ValueError("bad")
        except ValueError:
            log.exception("three")
        for handler in logging.getLogger().handlers:
            handler.flush()
        got = (await web.get("/api/logs", headers=auth(it))).json()
        assert got["file"] == str(tmp_path / "logs" / "stepwise.log")
        lines = got["lines"]
        assert [m["message"].splitlines()[0] for m in lines if m["logger"].endswith("test")] == [
            "one",
            "three",
        ]
        assert all(set(m) == {"time", "level", "logger", "message"} for m in lines)
        assert "ValueError: bad" in lines[-1]["message"]
        everything = (await web.get("/api/logs?lines=2&level=debug", headers=auth(it))).json()
        assert len(everything["lines"]) == 2 and everything["lines"][-1]["message"].startswith(
            "three"
        )
        errors = (await web.get("/api/logs?level=ERROR", headers=auth(it))).json()["lines"]
        assert [m["message"].splitlines()[0] for m in errors] == ["three"]
        bad = await web.get("/api/logs?level=LOUD", headers=auth(it))
        assert bad.status_code == 400 and "level must be" in bad.json()["error"]
        assert (await web.get("/api/logs")).status_code == 403

    play(tmp_path, scene)


def test_the_folders_are_opened_by_the_opener(tmp_path: Path) -> None:
    opened: list[Path] = []

    async def scene(it: Service, web: httpx.AsyncClient) -> None:
        for which, where in (("logs", "logs"), ("data", ""), ("diagnostics", "diagnostics")):
            answer = await web.post("/api/open", json={"which": which}, headers=auth(it))
            assert answer.status_code == 200 and answer.json() is None
            assert opened[-1] == tmp_path / where and opened[-1].is_dir()
        assert (
            await web.post("/api/open", json={"which": "etc"}, headers=auth(it))
        ).status_code == 422
        assert len(opened) == 3

        def fail(_: Path) -> None:
            raise OSError("no file manager")

        it.opener = fail
        broken = await web.post("/api/open", json={"which": "logs"}, headers=auth(it))
        assert broken.status_code == 400 and "no file manager" in broken.json()["error"]

    async def go() -> None:
        service_args: dict[str, Any] = {"opener": opened.append}
        service = Service(tmp_path, ClaudeCode(), **service_args)
        server = uvicorn.Server(uvicorn.Config(make_app(service), port=0, log_level="warning"))
        running = asyncio.create_task(server.serve())
        await until(lambda: server.started)
        service.port = server.servers[0].sockets[0].getsockname()[1]
        try:
            async with httpx.AsyncClient(base_url=service.origin) as web:
                await scene(service, web)
        finally:
            server.should_exit = True
            await running

    asyncio.run(go())


def test_errors_are_logged_and_tracebacks_shown_only_in_debug(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    caplog.set_level(logging.INFO, logger="stepwise_app")

    async def scene(it: Service, web: httpx.AsyncClient) -> None:
        gone = await web.post("/api/tasks/nothing/start", headers=auth(it))
        assert gone.status_code == 409 and gone.json() == {
            "error": "That task is not there any more."
        }
        assert "That task is not there any more." in caplog.text

        working = it.store.tasks

        def broken() -> Any:
            raise RuntimeError("deep trouble")

        monkeypatch.setattr(it.store, "tasks", broken)
        crashed = await web.get("/api/home", headers=auth(it))
        assert crashed.status_code == 500 and crashed.json() == {"error": "deep trouble"}
        assert "Traceback" in caplog.text and "deep trouble" in caplog.text
        await web.post("/api/settings", json={"values": {"debug": True}}, headers=auth(it))
        shown = await web.get("/api/home", headers=auth(it))
        assert shown.json()["error"] == "deep trouble"
        assert "RuntimeError: deep trouble" in shown.json()["detail"]
        monkeypatch.setattr(it.store, "tasks", working)
        refused = await web.post("/api/tasks/nothing/start", headers=auth(it))
        assert "detail" in refused.json() and refused.json()["error"].startswith("That task")

    play(tmp_path, scene)


def test_the_inbox(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="stepwise_app")
    where = str(tmp_path.resolve())

    async def scene(it: Service, web: httpx.AsyncClient) -> None:
        for method, path in (("GET", "/api/inbox"), ("POST", "/api/inbox/x/done")):
            assert (await web.request(method, path)).status_code == 403
            wrong = {"Authorization": "Bearer wrong"}
            assert (await web.request(method, path, headers=wrong)).status_code == 403
        assert (await web.get("/api/inbox", headers=auth(it))).json() is None

        first = inbox.write(it.home, tmp_path, "Secret words of the task", True)
        second = inbox.write(it.home, tmp_path, "later", False)
        for _ in range(2):  # asking twice changes nothing, and is logged once
            found = (await web.get("/api/inbox", headers=auth(it))).json()
            assert found == {
                "id": first,
                "path": where,
                "message": "Secret words of the task",
                "plan": True,
                "setup": None,
                "check": None,
                "mode": None,
                "newest": second,
            }
        assert caplog.text.count(f"task request received for {where}") == 1
        assert "Secret words" not in caplog.text

        done = await web.post(f"/api/inbox/{first}/done", headers=auth(it))
        assert done.status_code == 200
        again = await web.post(f"/api/inbox/{first}/done", headers=auth(it))
        assert again.status_code == 409
        assert (await web.get("/api/inbox", headers=auth(it))).json()["id"] == second

        third = inbox.write(
            it.home, tmp_path, "with commands", False, setup="", check="make test", mode="approve"
        )
        await web.post(f"/api/inbox/{second}/done", headers=auth(it))
        found = (await web.get("/api/inbox", headers=auth(it))).json()
        assert found["id"] == third
        assert (found["setup"], found["check"], found["mode"]) == ("", "make test", "approve")
        second = third

        outside = tmp_path / "x.json"
        outside.write_text("{}")
        for bad in ("..", "..%2Fx", "x", f"{second}.json"):
            answer = await web.post(f"/api/inbox/{bad}/done", headers=auth(it))
            assert answer.status_code in (404, 409), bad
        assert outside.exists()
        assert (await web.get("/api/inbox", headers=auth(it))).json()["id"] == second

    play(tmp_path / "home", scene)
