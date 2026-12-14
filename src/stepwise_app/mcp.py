"""The part of MCP the agent's tools need: JSON-RPC requests in, JSON answers out."""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any

_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    schema: dict[str, Any]
    call: Callable[[Any], Awaitable[str]]
    """Takes the arguments as sent. Raises ToolError to tell the agent what to change."""


class ToolError(Exception):
    """A problem the agent can fix, in words it can act on."""


async def answer(request: Any, tools: Sequence[Tool]) -> dict[str, Any] | None:
    """One JSON-RPC answer, or None when the message wants no answer."""
    match request:
        case {"id": str() | int() as number, "method": str(method)}:
            params: Any = request.get("params") or {}
            try:
                result = await _result(method, params, tools)
            except LookupError as error:
                return _reply(number, error={"code": -32601, "message": str(error)})
            return _reply(number, result=result)
        case {"method": str()}:
            return None
        case _:
            return _reply(None, error={"code": -32600, "message": "Not a request"})


def _reply(number: str | int | None, **body: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": number, **body}


async def _result(method: str, params: Any, tools: Sequence[Tool]) -> dict[str, Any]:
    match method:
        case "initialize":
            match params:
                case {"protocolVersion": str(asked)} if asked in _VERSIONS:
                    version = asked
                case _:
                    version = _VERSIONS[0]
            return {
                "protocolVersion": version,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "stepwise", "version": "1"},
            }
        case "ping":
            return {}
        case "tools/list":
            return {
                "tools": [
                    {"name": t.name, "description": t.description, "inputSchema": t.schema}
                    for t in tools
                ]
            }
        case "tools/call":
            return await _call(params, tools)
        case _:
            raise LookupError(f"Unknown method {method}")


async def _call(params: Any, tools: Sequence[Tool]) -> dict[str, Any]:
    match params:
        case {"name": str(name), **rest}:
            arguments: Any = rest.get("arguments") or {}
        case _:
            raise LookupError("No tool was named")
    tool = next((tool for tool in tools if tool.name == name), None)
    if tool is None:
        raise LookupError("Unknown tool")
    failed = False
    try:
        text = await tool.call(arguments)
    except ToolError as error:
        failed, text = True, str(error)
    return {"content": [{"type": "text", "text": text}], "isError": failed}
