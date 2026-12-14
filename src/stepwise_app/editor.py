"""What the code editor in the window needs: files, words, formatting, and a language server.

The server sees the safe copy with what the person is typing. It runs only while an editor is open.
"""

import asyncio
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, cast
from urllib.parse import quote, unquote, urlsplit

from stepwise_app import lsp
from stepwise_app.lsp import NoServer, Pipe
from stepwise_app.programs import clean_env, find_program
from stepwise_app.safe_copy import MAX_FILE, PathRefused, SafeCopy, read_text, safe_path

_FROM_WINDOW = re.compile(
    r"initialized|shutdown|exit|textDocument/(didOpen|didChange|didClose|didSave|completion|hover|"
    r"signatureHelp|definition|declaration|typeDefinition|implementation|references|rename|"
    r"prepareRename|documentHighlight|formatting|documentSymbol|diagnostic)|completionItem/resolve|\$/cancelRequest"
)
"""Everything else could make a server do something, so the window may not send it."""

_WORD = re.compile(r"[A-Za-z_$][\w$]{2,40}")
MAX_WORDS = 4000


def canonical(uri: str) -> str:
    """One spelling for each file: servers write drives and colons in different ways."""
    path = unquote(urlsplit(uri).path)
    if re.match(r"/[A-Za-z]:", path):
        path = "/" + path[1].upper() + path[2:]
    return "file://" + quote(path, safe="/:@!$&'()*+,;=~-._")


def rewrite(value: Any) -> Any:
    """The same message with every file address in its one spelling."""
    match value:
        case str() if value.startswith("file:///"):
            return canonical(value)
        case dict():
            found = cast(dict[str, Any], value)
            return {rewrite(key): rewrite(item) for key, item in found.items()}
        case list():
            return [rewrite(item) for item in cast(list[Any], value)]
        case _:
            return value


class Bridge:
    """Carries messages between the window and one language server."""

    def __init__(self, root: Path, send: Callable[[Any], Awaitable[None]]) -> None:
        self._root = root
        self._send = send
        self._pipe = Pipe()

    async def start(self, language: str) -> None:
        command = lsp.command_for(language)
        if command is None:
            raise NoServer(f"No language server for {language or 'this kind of file'}")
        await self._pipe.start(command)

    async def from_window(self, message: Any) -> None:
        match message:
            case {"method": "initialize", "id": number, "params": {"capabilities": capabilities}}:
                params = {**lsp.initialize(self._root), "capabilities": capabilities}
                await self._pipe.send({"id": number, "method": "initialize", "params": params})
            case {"method": str(method)} if _FROM_WINDOW.fullmatch(method):
                await self._pipe.send({k: v for k, v in message.items() if k != "jsonrpc"})
            case {"id": int() | str() as number, "method": str()}:
                await self._send({"jsonrpc": "2.0", "id": number, "result": None})
            case _:
                pass

    async def from_server(self) -> None:
        """Until the server ends, which raises NoServer."""
        while True:
            message = await self._pipe.read()
            match message:
                case {"id": number, "method": "workspace/configuration"}:
                    answer = lsp.settings(self._root, message)
                    await self._pipe.send({"id": number, "result": answer})
                case {"id": number, "method": str()}:  # such as an edit nobody asked for
                    await self._pipe.send({"id": number, "result": None})
                case _:
                    await self._send(await asyncio.to_thread(rewrite, message))

    async def close(self) -> None:
        await self._pipe.close()


def library_text(uri: str) -> str:
    """A file that belongs to a language server, such as the types of Python's own library."""
    path = Path(
        unquote(urlsplit(uri).path).lstrip("/" if sys.platform == "win32" else "")
    ).resolve()
    roots = [lsp.SERVERS.resolve(), (Path(__file__).parents[2] / "servers").resolve()]
    if not any(path.is_relative_to(root) for root in roots) or not path.is_file():
        raise PathRefused("That file is outside the repo.")
    return path.read_text("utf-8", "replace")


def words(copy: SafeCopy, path: str) -> list[str]:
    """The names used most in files of the same kind, for when there is no language server."""
    suffix = Path(path).suffix
    counts: Counter[str] = Counter()
    for other in [other for other in copy.files() if Path(other).suffix == suffix][:400]:
        try:
            counts.update(_WORD.findall(read_text(safe_path(copy.folder, other)) or ""))
        except PathRefused:
            continue
    return [word for word, _ in counts.most_common(MAX_WORDS)]


def formatter_for(copy: SafeCopy, path: str) -> list[str] | None:
    """The repo's own way of formatting this file, reading from stdin, or None."""
    if Path(path).suffix in (".py", ".pyi"):
        settings = read_text(copy.folder / "pyproject.toml") or ""
        ruff = "[tool.ruff" in settings or (copy.folder / "ruff.toml").is_file()
        black = "[tool.black" in settings
        for name, wanted, args in (
            ("ruff", ruff, ["format", "--stdin-filename", path, "-"]),
            ("black", black, ["-q", "--stdin-filename", path, "-"]),
        ):
            program = find_program(name)
            # What the confirmed setup command installed is as trusted as the check itself.
            inside = (
                copy.folder / ".venv" / "Scripts" / f"{name}.exe"
                if sys.platform == "win32"
                else copy.folder / ".venv" / "bin" / name
            )
            program = inside if inside.is_file() else program
            if wanted and program is not None:
                return [str(program), *args]
        return None
    script = copy.folder / "node_modules" / "prettier" / "bin" / "prettier.cjs"
    node = find_program("node")
    if script.is_file() and node is not None:
        return [str(node), str(script), "--stdin-filepath", path]
    return None


def formatted(copy: SafeCopy, path: str, text: str) -> str:
    safe_path(copy.folder, path)
    command = formatter_for(copy, path)
    if command is None:
        raise PathRefused("This repo has no formatter that Stepwise knows for this file.")
    if len(text) > MAX_FILE:
        raise PathRefused("The file is too big to format here.")
    try:
        done = subprocess.run(
            command,
            cwd=copy.folder,
            env=clean_env(),
            input=text.encode(),
            capture_output=True,
            timeout=30,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise PathRefused(f"The formatter did not run: {error}") from error
    if done.returncode != 0:
        raise PathRefused(done.stderr.decode("utf-8", "replace")[-500:] or "The formatter failed.")
    return done.stdout.decode("utf-8", "replace").replace("\r\n", "\n")
