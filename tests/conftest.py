"""A tiny fake portal, so the tests never touch the network.

``httpx`` ships a mock transport, which is enough here and saves a test-only
dependency. Routes are matched on path and can inspect query parameters, which
is the point: most of what this library does is get the query parameters right,
so the tests need to assert on them.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest

from portalkit.cache import Cache
from portalkit.http import Client

Handler = Callable[[httpx.Request], Any]


@dataclass
class FakePortal:
    """Routes keyed by path, plus a log of every request that arrived."""

    routes: dict[str, Handler] = field(default_factory=dict)
    requests: list[httpx.Request] = field(default_factory=list)

    def route(self, path: str, handler: Handler | Any) -> None:
        self.routes[path] = handler if callable(handler) else (lambda _r, h=handler: h)

    def transport(self) -> httpx.MockTransport:
        def dispatch(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            handler = self.routes.get(request.url.path)
            if handler is None:
                return httpx.Response(404, json={"error": f"no route {request.url.path}"})
            result = handler(request)
            if isinstance(result, httpx.Response):
                return result
            return httpx.Response(
                200, content=json.dumps(result), headers={"content-type": "application/json"}
            )

        return httpx.MockTransport(dispatch)

    def client(self, **kwargs: Any) -> Client:
        return Client(transport=self.transport(), sleep=lambda _s: None, **kwargs)

    def params_for(self, path: str) -> list[dict[str, str]]:
        """Query parameters of every request that hit ``path``, in order."""
        return [dict(request.url.params) for request in self.requests if request.url.path == path]


@pytest.fixture
def portal() -> FakePortal:
    return FakePortal()


@pytest.fixture
def no_cache(tmp_path) -> Cache:
    return Cache(tmp_path / "cache", enabled=False)


def rows(count: int, start: int = 0, **extra: Any) -> list[dict[str, Any]]:
    """``count`` simple rows, numbered from ``start``."""
    return [{"id": str(i), "value": str(i * 2), **extra} for i in range(start, start + count)]
