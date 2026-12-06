"""Bound request bodies and API traffic before dispatching application operations."""

from threading import Lock
from time import monotonic

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send


SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
BODY_LIMIT = 32_768


class ApiBodyLimit:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/") or scope["method"] in SAFE_METHODS:
            await self.app(scope, receive, send)
            return

        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > BODY_LIMIT:
                response = JSONResponse(
                    status_code=413,
                    content={"error": {"code": "request_too_large", "message": "The request body is too large.",
                                       "request_id": scope["state"]["request_id"]}},
                )
                await response(scope, receive, send)
                return
            body.extend(chunk)
            if not message.get("more_body", False):
                break

        pending = bytes(body)

        async def replay():
            nonlocal pending
            if pending is not None:
                chunk, pending = pending, None
                return {"type": "http.request", "body": chunk, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)


class MinuteLimits:
    """Per-process fixed windows with a bounded number of client entries."""

    def __init__(self):
        self._lock = Lock()
        self._window = -1
        self._counts: dict[tuple[str, str], int] = {}

    def take(self, group: str, client: str, limit: int) -> int:
        key = (group, client)
        with self._lock:
            window, offset = divmod(int(monotonic()), 60)
            if window != self._window:
                self._window = window
                self._counts.clear()
            count = self._counts.get(key, 0)
            if count >= limit or (not count and len(self._counts) >= 4096):
                return 60 - offset
            self._counts[key] = count + 1
        return 0
