"""The local server behind the window, and the agent's way to our tools.

Only this computer can reach it, only our own page may use it, and each side has its own secret:
the window's is made once per start, the agent's once per run.
"""

import asyncio
import contextlib
import json
import logging
import mimetypes
import secrets
import time
import traceback
from collections.abc import AsyncGenerator, Awaitable, Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI, Request, Response, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.websockets import WebSocketDisconnect

from stepwise_app import (
    api_app,
    api_tasks,
    editor,
    logs,
    lsp,
    mcp,
)
from stepwise_app import settings as configuration
from stepwise_app.api_common import service_of
from stepwise_app.engine import Refused, Work
from stepwise_app.git import GitError
from stepwise_app.lsp import NoServer
from stepwise_app.safe_copy import Conflict, PathRefused
from stepwise_app.service import Service
from stepwise_app.settings import BadSetting

__all__ = ["WEB", "Service", "make_app"]

# Windows can have other ideas about these, and the page would then refuse its own code.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")

WEB = Path(__file__).with_name("web")
log = logging.getLogger(__name__)


class Guard:
    """Refuses what did not come from our own page or our own agent."""

    def __init__(self, app: ASGIApp, service: Service) -> None:
        self._app = app
        self._service = service

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket") and not self._allowed(scope):
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            else:
                await JSONResponse({"error": "Refused"}, 403)(scope, receive, send)
            return
        await self._app(scope, receive, send)

    def _allowed(self, scope: Scope) -> bool:
        headers = Headers(scope=scope)
        origin = headers.get("origin")
        path: str = scope["path"]
        if headers.getlist("host") != [f"127.0.0.1:{self._service.port}"]:
            return False  # another name for this computer: a page elsewhere may be behind it
        if path == "/mcp":
            return origin is None  # programs send none, web pages always do
        if origin not in (None, self._service.origin):
            return False
        if scope["type"] == "websocket":
            return origin is not None  # its secret comes as the first message
        if path.startswith("/api/"):
            given = headers.get("authorization", "")
            return secrets.compare_digest(given.encode(), f"Bearer {self._service.token}".encode())
        return True


sockets = APIRouter(prefix="/api")


async def _hello(socket: WebSocket, it: Service) -> tuple[Work | None, str] | None:
    """The first message names the secret and what it is about. None when it was refused."""
    await socket.accept()
    try:
        match json.loads(await asyncio.wait_for(socket.receive_text(), 10)):
            case {"token": str(token), "task": str() | None as task, **rest} if (
                secrets.compare_digest(token.encode(), it.token.encode())
            ):
                path = rest.get("path")
                return it.work(task) if task else None, path if isinstance(path, str) else ""
            case _:
                await socket.close(1008)
    except (ValueError, TimeoutError, WebSocketDisconnect):
        with contextlib.suppress(RuntimeError):
            await socket.close(1008)
    except Refused as error:
        await socket.send_json({"gone": str(error)})
        await socket.close(1000)
    return None


@sockets.websocket("/live")
async def live(socket: WebSocket) -> None:
    """Every change of one task, as it happens."""
    it: Service = socket.app.state.service
    hello = await _hello(socket, it)
    if hello is None:
        return
    work, _ = hello
    it.pages += 1
    sending = asyncio.create_task(_send(socket, it, work))
    try:
        while True:
            await socket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        it.pages -= 1
        it.last_page = time.monotonic()
        sending.cancel()


@sockets.websocket("/edit")
async def edit(socket: WebSocket) -> None:
    """Between an open editor and a language server, which ends with the editor."""
    it: Service = socket.app.state.service
    hello = await _hello(socket, it)
    if hello is None:
        return
    work, path = hello
    if work is None or not work.copy.exists():
        await socket.close(1008)
        return
    language = lsp.language_of(path)
    bridge = editor.Bridge(work.copy.folder, socket.send_json)
    try:
        await bridge.start(language)
        root = editor.canonical(work.copy.folder.as_uri())
        await socket.send_json({"root": root, "language": language})
        reading = asyncio.create_task(bridge.from_server())
        try:
            while not reading.done():
                await bridge.from_window(json.loads(await socket.receive_text()))
        finally:
            reading.cancel()
        await socket.close(1000)
    except NoServer as error:
        with contextlib.suppress(RuntimeError, WebSocketDisconnect):
            await socket.send_json({"none": str(error)})
            await socket.close(1000)
    except (WebSocketDisconnect, RuntimeError, ValueError):
        pass
    finally:
        await bridge.close()


async def _send(socket: WebSocket, it: Service, work: Work | None) -> None:
    if work is None:
        return
    with it.following() as changed, contextlib.suppress(WebSocketDisconnect, RuntimeError):
        while True:
            changed.clear()
            await socket.send_json({"task": work.view(), "output": work.output[-8000:]})
            await asyncio.sleep(0.1)  # a chatty command must not flood the page
            await changed.wait()


async def agent_mcp(request: Request) -> Response:
    """The agent's tools. Its secret works only while that run lasts."""
    given = request.headers.get("authorization", "").removeprefix("Bearer ")
    it = service_of(request)
    if it.work_with(given) is None:
        return JSONResponse({"error": "Refused"}, 401)
    try:
        asked: Any = await request.json()
    except (ValueError, RecursionError):
        return JSONResponse({"error": "Not JSON"}, 400)
    # Again, as an edit can have ended the run while the rest of the request came in.
    work = it.work_with(given)
    if work is None:
        return JSONResponse({"error": "Refused"}, 401)
    answer = await mcp.answer(asked, work.tools.all())
    return Response(status_code=202) if answer is None else JSONResponse(answer)


def _theme(it: Service) -> str:
    """What the page's first paint uses; empty follows the computer."""
    chosen: str = it.settings.current()["theme"]
    return "" if chosen == "system" else chosen


async def index(request: Request) -> Response:
    nonce = secrets.token_urlsafe(16)
    try:
        page = (WEB / "index.html").read_text("utf-8")
    except OSError:
        return HTMLResponse("The window was not built. Run `uv run scripts/build.py --ui`.", 500)
    response = HTMLResponse(
        page.replace("__NONCE__", nonce).replace("__THEME__", _theme(service_of(request)))
    )
    port = service_of(request).port
    response.headers["Content-Security-Policy"] = "; ".join(
        (
            "default-src 'none'",
            "script-src 'self'",
            # The code editor adds its own style sheets and marks them with the nonce.
            f"style-src 'self' 'nonce-{nonce}'",
            "img-src 'self' data:",
            "font-src 'self'",
            f"connect-src 'self' ws://127.0.0.1:{port}",
            "base-uri 'none'",
            "form-action 'none'",
            "frame-ancestors 'none'",
        )
    )
    return response


def _failed(status: int, level: int) -> Callable[[Request, Exception], Awaitable[Response]]:
    async def respond(request: Request, error: Exception) -> Response:
        log.log(
            level, "%s %s: %s: %s", request.method, request.url.path, type(error).__name__, error
        )
        return _error(request, error, status)

    return respond


def _error(request: Request, error: BaseException, status: int) -> Response:
    body: dict[str, Any] = {"error": str(error)}
    if configuration.effective_debug(service_of(request).settings.current()):
        body["detail"] = "".join(traceback.format_exception(error))
    return JSONResponse(body, status)


async def _invalid(request: Request, error: Exception) -> Response:
    assert isinstance(error, RequestValidationError)
    message = "; ".join(p["msg"] for p in error.errors())
    log.info("%s %s: refused: %s", request.method, request.url.path, message)
    response = JSONResponse({"error": message}, 422)
    return response


async def _watch_settings(service: Service) -> None:
    """A hand edit of the settings file counts within seconds, even when nobody asks."""
    while True:
        await asyncio.sleep(2)
        try:
            await service.apply_settings()
        except Exception:
            log.exception("could not apply the settings")


def make_app(service: Service) -> FastAPI:
    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
        logs.watch(asyncio.get_running_loop())
        with contextlib.suppress(Exception):
            await service.apply_settings()
        watching = asyncio.create_task(_watch_settings(service))
        yield
        watching.cancel()
        log.info("the local server is stopping")
        await service.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.service = service
    app.include_router(api_app.router)
    app.include_router(api_tasks.router)
    app.include_router(sockets)
    app.add_route("/mcp", agent_mcp, methods=["POST"])
    app.add_route("/", index, methods=["GET"])
    if (WEB / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=WEB / "assets"))
    app.add_exception_handler(RequestValidationError, _invalid)
    for kind in (GitError, PathRefused, Conflict, BadSetting):
        app.add_exception_handler(kind, _failed(400, logging.WARNING))
    app.add_exception_handler(Refused, _failed(409, logging.INFO))

    @app.middleware("http")
    async def headers(  # pyright: ignore[reportUnusedFunction]
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        try:
            response = await call_next(request)
        except Exception as error:
            log.exception("%s %s failed", request.method, request.url.path)
            response = _error(request, error, 500)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        return response

    app.add_middleware(Guard, service=service)
    return app
