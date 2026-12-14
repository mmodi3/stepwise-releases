"""Asks a language server that is already on this computer who uses a name. Installs nothing."""

import asyncio
import json
import os
import subprocess
import sys
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from stepwise_app.agent import AgentError
from stepwise_app.process_tree import ProcessTree, capture, start_options
from stepwise_app.programs import clean_env, find_program, search_folders

LIMIT = 25.0
"""Seconds for all questions about one change. After that, the text search has to do."""
_TRIES = 4
"""A server answers from what it has read so far, so a first answer can be too small."""


class NoServer(Exception):
    pass


@dataclass(frozen=True)
class Position:
    """Both from 0, as servers count."""

    line: int
    column: int


@dataclass(frozen=True)
class Place:
    path: str
    line: int


_LANGUAGES = {
    ".py": "python",
    ".ts": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".tsx": "typescriptreact",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".jsx": "javascriptreact",
    ".rs": "rust",
    ".go": "go",
    ".c": "c",
    ".h": "cpp",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".hpp": "cpp",
}


def language_of(path: str) -> str:
    return _LANGUAGES.get(Path(path).suffix.lower(), "")


SERVERS = Path(__file__).with_name("servers")
"""The servers that ship with the app."""


def command_for(language: str) -> list[str] | None:
    """How to start a server for this language, or None when there is none."""
    match language:
        case "python":
            return _node_server("pyright", "langserver.index.js")
        case "typescript" | "typescriptreact" | "javascript" | "javascriptreact":
            return _native_typescript() or _node_server("typescript-language-server", "lib/cli.mjs")
        case "rust" | "go" | "c" | "cpp":
            name = {"rust": "rust-analyzer", "go": "gopls"}.get(language, "clangd")
            program = find_program(name)
            return [str(program)] if program else None
        case _:
            return None


def _packages() -> Iterator[Path]:
    """Where a server can be: with the app, or installed for the whole computer.

    Never in the repo: what is there must not run just because a file was opened.
    """
    yield SERVERS / "node_modules"
    yield Path(__file__).parents[2] / "servers" / "node_modules"  # run from source
    for folder in search_folders():
        yield folder / "node_modules"


def _node_server(package: str, script: str) -> list[str] | None:
    # The script itself, not its wrapper: some wrappers download the server when it is missing.
    node = find_program("node")
    found = [packages / package / script for packages in _packages()]
    file = next((file for file in found if file.is_absolute() and file.is_file()), None)
    return [str(node), str(file), "--stdio"] if node and file else None


def _native_typescript() -> list[str] | None:
    kind = "win32" if sys.platform == "win32" else sys.platform
    name = "tsc.exe" if sys.platform == "win32" else "tsc"
    for packages in _packages():
        for program in packages.glob(f"@typescript/typescript-{kind}-*/lib/{name}"):
            return [str(program), "--lsp", "--stdio"]
    return None


class Pipe:
    """A running server, message by message. Always close it."""

    def __init__(self) -> None:
        self._process: asyncio.subprocess.Process | None = None
        self._tree: ProcessTree | None = None

    async def start(self, command: Sequence[str]) -> None:
        try:
            self._process = await asyncio.create_subprocess_exec(
                *command,
                # Not the repo: on Windows a program there could be taken for a tool.
                cwd=Path(command[0]).parent,
                env=_server_env(),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                limit=2**20,
                **start_options(),
            )
            self._tree = capture(self._process.pid)
        except (OSError, AgentError) as error:
            raise NoServer(str(error)) from error

    async def send(self, message: Mapping[str, Any]) -> None:
        assert self._process is not None and self._process.stdin is not None
        body = json.dumps({"jsonrpc": "2.0", **message}).encode()
        try:
            self._process.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
            await self._process.stdin.drain()
        except OSError as error:
            raise NoServer("The language server ended") from error

    async def read(self) -> Any:
        """The next message. Raises NoServer once there are no more."""
        assert self._process is not None and self._process.stdout is not None
        try:
            head = await self._process.stdout.readuntil(b"\r\n\r\n")
            sizes = [line for line in head.split(b"\r\n") if line.lower().startswith(b"content-l")]
            size = int(sizes[0].split(b":")[1])
            if size > 64_000_000:
                raise ValueError("too long")
            return json.loads(await self._process.stdout.readexactly(size))
        except (
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
            ValueError,
            IndexError,
            OSError,
        ) as error:
            raise NoServer("The language server ended") from error

    async def close(self) -> None:
        if self._tree is not None:
            self._tree.close()
        if self._process is not None:
            await self._process.wait()


def initialize(root: Path) -> dict[str, Any]:
    """What every server is told first, whoever asks."""
    return {
        "processId": os.getpid(),
        "rootUri": root.as_uri(),
        "workspaceFolders": [{"uri": root.as_uri(), "name": root.name}],
        "initializationOptions": {
            "disableAutomaticTypingAcquisition": True,  # it would download
            # Rust: nothing from the repo is built or run.
            "cargo": {"buildScripts": {"enable": False}, "noDeps": True},
            "procMacro": {"enable": False},
            "checkOnSave": False,
        },
    }


def settings(root: Path, message: Any) -> list[Any]:
    """The answer to a server that asks for its settings."""
    python: dict[str, Any] = {
        "typeCheckingMode": "basic",
        "diagnosticMode": "openFilesOnly",
        "autoSearchPaths": True,
        "useLibraryCodeForTypes": True,
        # Where the repo's own packages are, without running its Python to find out.
        "extraPaths": [str(p) for p in (root / ".venv").glob("[Ll]ib/**/site-packages")],
    }
    answers = {"python": {"analysis": python}, "python.analysis": python}
    items: list[Any] = message["params"]["items"] if "params" in message else []
    return [answers.get(item.get("section", "")) for item in items]


class Server:
    """One running server to ask questions. Always close it: it must not outlive them."""

    def __init__(self, root: Path) -> None:
        self._root = root
        self._pipe = Pipe()
        self._reading: asyncio.Task[None] | None = None
        self._number = 0
        self._asked: dict[int, asyncio.Future[Any]] = {}

    async def start(self, command: Sequence[str]) -> None:
        await self._pipe.start(command)
        self._reading = asyncio.create_task(self._read())
        await self.ask(
            "initialize",
            {
                **initialize(self._root),
                "capabilities": {
                    "workspace": {"configuration": True, "workspaceFolders": True},
                    "textDocument": {"references": {}, "synchronization": {}},
                },
            },
        )
        await self._tell("initialized", {})

    async def open(self, path: str, text: str) -> None:
        """Let the server see this file as the given text, whatever is on disk."""
        document = {"uri": self._uri(path), "languageId": language_of(path), "version": 1}
        await self._tell("textDocument/didOpen", {"textDocument": {**document, "text": text}})

    async def users(self, path: str, at: Position) -> list[Place]:
        """Where the name at this position is used."""
        where = {
            "textDocument": {"uri": self._uri(path)},
            "position": {"line": at.line, "character": at.column},
            "context": {"includeDeclaration": False},
        }
        places: list[Place] = []
        for attempt in range(_TRIES):
            found: list[Any] = await self.ask("textDocument/references", where) or []
            places = [place for item in found if (place := self._place(item))]
            if any(place.path != path for place in places):
                break
            if attempt < _TRIES - 1:
                await asyncio.sleep(0.5 * (attempt + 1))
        return places

    def _uri(self, path: str) -> str:
        return (self._root / path).as_uri()

    def _place(self, item: Any) -> Place | None:
        match item:
            case {"uri": str(uri), "range": {"start": {"line": int(line)}}}:
                text = unquote(urlsplit(uri).path)
                file = Path(text.lstrip("/") if sys.platform == "win32" else text)
                try:
                    inside = os.path.relpath(file, self._root)
                except ValueError:  # on another drive
                    return None
                if inside.startswith(".."):
                    return None
                return Place(inside.replace("\\", "/"), line + 1)
            case _:
                return None

    async def ask(self, method: str, params: Mapping[str, Any]) -> Any:
        self._number += 1
        future = asyncio.get_running_loop().create_future()
        self._asked[self._number] = future
        await self._pipe.send({"id": self._number, "method": method, "params": params})
        return await future

    async def _tell(self, method: str, params: Mapping[str, Any]) -> None:
        await self._pipe.send({"method": method, "params": params})

    async def _read(self) -> None:
        try:
            while True:
                await self._got(await self._pipe.read())
        except NoServer as error:
            for future in self._asked.values():
                if not future.done():
                    future.set_exception(error)
                    future.exception()  # whoever asked may already have given up

    async def _got(self, message: Any) -> None:
        match message:
            case {"id": number, "method": "workspace/configuration"}:
                await self._pipe.send({"id": number, "result": settings(self._root, message)})
            case {"id": number, "method": str()}:
                await self._pipe.send({"id": number, "result": None})
            case {"id": int(number)}:
                future = self._asked.pop(number, None)
                if future is not None and not future.done():
                    future.set_result(message.get("result"))
            case _:
                pass

    async def close(self) -> None:
        if self._reading is not None:
            self._reading.cancel()
        await self._pipe.close()


def _server_env() -> dict[str, str]:
    return {
        **clean_env(),
        "NoDefaultCurrentDirectoryInExePath": "1",
        "CARGO_NET_OFFLINE": "true",
        "GOPROXY": "off",
        "GOFLAGS": "-mod=readonly",
        "GOTOOLCHAIN": "local",
    }


async def who_uses(
    root: Path,
    language: str,
    texts: Mapping[str, str],
    names: Sequence[tuple[str, Position]],
) -> list[list[Place]]:
    """For each name in these files, where it is used. Raises NoServer when there is no answer."""
    command = command_for(language)
    if command is None:
        raise NoServer(f"No language server for {language}")
    server = Server(root)
    try:
        async with asyncio.timeout(LIMIT):
            await server.start(command)
            for path, text in texts.items():
                await server.open(path, text)
            return [await server.users(path, at) for path, at in names]
    except TimeoutError as error:
        raise NoServer("The language server took too long") from error
    finally:
        await server.close()
