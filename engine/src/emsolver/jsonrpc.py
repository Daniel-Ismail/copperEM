"""JSON-RPC 2.0 over a text stream, one JSON object per line: the transport of `emsolver serve` and `emsolver link`.

An Endpoint parses each line, runs the request on its worker pool (so a slow method never blocks the reader) by
calling the method `m_<name>` of itself (`board.open` -> `m_board_open`), and writes the result or error. A method
named in Endpoint.inline (one that never blocks, such as a cancel) runs on the reader's thread instead, so it is
never queued behind workers that are all waiting. Every line, response or notification, is written whole under one
lock, so lines from different threads never interleave.
"""

from __future__ import annotations

import json
import sys
import threading
import traceback
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TextIO

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL = -32603


def use_utf8_stdio() -> None:
    """Read stdin and write stdout as UTF-8 whatever the locale (the app speaks UTF-8; Windows defaults to cp1252).

    Line framing and flushing are unchanged. stderr keeps its encoding but never fails on a character it lacks.
    """
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(errors="backslashreplace")


class RpcError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def need(params: dict, key: str, typ=str):
    """params[key], which must be present and of type `typ` (None: any type), else INVALID_PARAMS."""
    if key not in params:
        raise RpcError(INVALID_PARAMS, f"missing parameter '{key}'")
    v = params[key]
    if typ is not None and not isinstance(v, typ):
        raise RpcError(INVALID_PARAMS, f"parameter '{key}' has the wrong type")
    return v


class Endpoint:
    inline: frozenset[str] = frozenset()  # methods run on the reader's thread (they must never block): never queued

    def __init__(self, out: TextIO, workers: int, json_default: Callable[[Any], Any] | None = None):
        self.out = out
        self.lock = threading.Lock()  # one line at a time on `out`
        self.pool = ThreadPoolExecutor(max_workers=workers)  # requests
        self.json_default = json_default

    def encode(self, obj: dict) -> str:
        return json.dumps(obj, allow_nan=False, default=self.json_default)

    def send(self, obj: dict) -> None:
        text = self.encode(obj)
        with self.lock:
            self.out.write(text + "\n")
            self.out.flush()

    def notify(self, method: str, params: dict) -> None:
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    def submit(self, line: str) -> None:
        line = line.strip()
        if not line:
            return
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as e:
            self.send({"jsonrpc": "2.0", "id": None, "error": {"code": PARSE_ERROR, "message": str(e)}})
            return
        if not isinstance(msg, dict):
            self.send({"jsonrpc": "2.0", "id": None,
                       "error": {"code": INVALID_REQUEST, "message": "a request must be a JSON object"}})
            return
        method = msg.get("method")  # any JSON value: _handle answers a non-string with INVALID_REQUEST
        if isinstance(method, str) and method in self.inline:  # never queued behind the workers (module docstring)
            self._handle(msg)
            return
        self.pool.submit(self._handle, msg)

    def _handle(self, msg: dict) -> None:
        rid = msg.get("id")
        try:
            method = msg.get("method")
            if not isinstance(method, str):
                raise RpcError(INVALID_REQUEST, "'method' must be a string")
            fn = getattr(self, "m_" + method.replace(".", "_"), None)
            if fn is None:
                raise RpcError(METHOD_NOT_FOUND, f"unknown method {msg.get('method')!r}")
            params = msg.get("params") or {}
            if not isinstance(params, dict):
                raise RpcError(INVALID_PARAMS, "params must be an object")
            result = fn(params)
            if rid is not None:
                self.send({"jsonrpc": "2.0", "id": rid, "result": result})
        except Exception as e:  # noqa: BLE001 - every failure must become an error response
            code, text = self.classify_error(e)
            if rid is not None:
                self.send({"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": text}})

    def classify_error(self, e: Exception) -> tuple[int, str]:
        """(code, message) of the error response for an exception raised by a method."""
        if isinstance(e, RpcError):
            return e.code, e.message
        return INTERNAL, f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=3)}"
