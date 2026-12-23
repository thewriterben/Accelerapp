"""
Tools over the Model Context Protocol: a line of JSON in, a line of JSON out.

A server that offers tools and nothing else needs little of the protocol, and what it
needs is here. :mod:`.mcp_server` says which tools there are.
"""

import json
import traceback
from dataclasses import dataclass
from typing import Any, BinaryIO, Callable, Dict, Mapping, Optional, Sequence, Tuple

#: The versions of the protocol spoken here, the latest last. 2025-03-26 is not one:
#: only there can one line hold several messages. Nor is 2026-07-28, which has no
#: ``initialize``.
PROTOCOL_VERSIONS = ("2024-11-05", "2025-06-18", "2025-11-25")

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603


class ToolRefused(Exception):
    """A tool gives no result. The message is what the client is told."""


class _RequestRefused(Exception):
    """A request this server cannot answer, with the protocol's code for why."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Tool:
    """A tool, which changes nothing unless :attr:`adds` or :attr:`deletes` is true."""

    name: str
    description: str
    #: The JSON Schema of each argument, by the argument's name.
    properties: Mapping[str, Mapping[str, Any]]
    required: Tuple[str, ...]
    #: Takes the arguments by name. Returns what JSON can hold, or raises
    #: :class:`ToolRefused`.
    run: Callable[..., Any]
    #: Whether it adds files, and deletes or replaces none.
    adds: bool = False
    #: Whether it deletes files, as one that replaces them does. The client is told, so
    #: that it can ask a person before each call.
    deletes: bool = False

    def as_dict(self) -> Dict[str, Any]:
        """The tool as the client is told of it."""
        changes = self.adds or self.deletes
        hints = {"readOnlyHint": not changes, "openWorldHint": False}
        if changes:
            # A client takes it for true when it is left out.
            hints["destructiveHint"] = self.deletes
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": {
                "type": "object",
                "properties": self.properties,
                "required": list(self.required),
                "additionalProperties": False,
            },
            "annotations": hints,
        }

    def call(self, given: Mapping[str, Any]) -> Any:
        """Run the tool. An argument that is null counts as left out.

        Names, what is required and what must be text are checked here. Anything else
        about a value is for :attr:`run` to check.
        """
        for name in given:
            if name not in self.properties:
                takes = ", ".join(self.properties)
                raise ToolRefused(f"{self.name} has no argument {name!r}. It takes: {takes}")
        arguments = {name: value for name, value in given.items() if value is not None}
        for name in self.required:
            if name not in arguments:
                raise ToolRefused(f"{self.name} needs {name}")
        for name, value in arguments.items():
            if self.properties[name]["type"] == "string" and not isinstance(value, str):
                raise ToolRefused(f"{name} must be text, got {type(value).__name__}")
        return self.run(**arguments)


def _error(ident: Any, code: int, message: str) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": ident, "error": {"code": code, "message": message}}


class Server:
    """Answers one client, one message at a time."""

    def __init__(self, name: str, version: str, tools: Sequence[Tool]):
        self._about = {"name": name, "version": version}
        self._tools = {tool.name: tool for tool in tools}

    def serve(self, source: BinaryIO, out: BinaryIO) -> None:
        """Answer every line until the client closes ``source``."""
        for line in source:
            reply = self.answer(line) if line.strip() else None
            if reply is not None:
                # "replace", because text from JSON can hold half of a surrogate pair,
                # which UTF-8 has no bytes for.
                text = json.dumps(reply, ensure_ascii=False)
                out.write(text.encode("utf-8", "replace") + b"\n")
                out.flush()

    def answer(self, line: bytes) -> Optional[Dict[str, Any]]:
        """The reply to one line, or ``None`` when it asks for none."""
        try:
            message = json.loads(line.decode("utf-8"))
        except (ValueError, RecursionError) as error:
            return _error(None, PARSE_ERROR, f"not JSON: {error}")
        if not isinstance(message, dict):
            return _error(None, INVALID_REQUEST, "not a JSON-RPC 2.0 message")
        if "method" not in message and ("result" in message or "error" in message):
            return None  # A reply, and this server never asks.
        method, ident = message.get("method"), message.get("id")
        if isinstance(ident, bool) or not isinstance(ident, (str, int)):
            ident = None
        if message.get("jsonrpc") != "2.0":
            return _error(ident, INVALID_REQUEST, "not a JSON-RPC 2.0 message")
        if not isinstance(method, str):
            return _error(ident, INVALID_REQUEST, "method must be text")
        if "id" not in message:
            return None  # A notification.
        if ident is None:
            return _error(None, INVALID_REQUEST, "id must be text or a whole number")
        try:
            result = self._result(method, message.get("params"))
        except _RequestRefused as refused:
            return _error(ident, refused.code, str(refused))
        except Exception:
            traceback.print_exc()
            return _error(ident, INTERNAL_ERROR, "the server failed. Its error output says where")
        return {"jsonrpc": "2.0", "id": ident, "result": result}

    def _result(self, method: str, params: Any) -> Dict[str, Any]:
        params = {} if params is None else params
        if not isinstance(params, dict):
            raise _RequestRefused(INVALID_PARAMS, "params must be an object")
        if method == "initialize":
            asked = params.get("protocolVersion")
            return {
                "protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[-1],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": self._about,
            }
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": [tool.as_dict() for tool in self._tools.values()]}
        if method == "tools/call":
            return self._call(params)
        raise _RequestRefused(METHOD_NOT_FOUND, f"no method {method!r}")

    def _call(self, params: Mapping[str, Any]) -> Dict[str, Any]:
        name, given = params.get("name"), params.get("arguments")
        tool = self._tools.get(name) if isinstance(name, str) else None
        if tool is None:
            raise _RequestRefused(INVALID_PARAMS, f"no tool {name!r}")
        given = {} if given is None else given
        if not isinstance(given, dict):
            raise _RequestRefused(INVALID_PARAMS, "arguments must be an object")
        try:
            text, refused = json.dumps(tool.call(given), ensure_ascii=False), False
        except ToolRefused as error:
            text, refused = str(error), True
        return {"content": [{"type": "text", "text": text}], "isError": refused}
