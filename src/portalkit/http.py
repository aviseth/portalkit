"""One HTTP client with the manners a public data portal deserves.

Municipal portals are frequently a single box behind a CDN, run by a team of
two. So: a real user agent, a modest connection limit, retries on the failures
that are worth retrying, and respect for ``Retry-After`` when the portal asks
for a break.
"""

from __future__ import annotations

import random
import time
from datetime import datetime
from typing import Any

import httpx

from portalkit.errors import PortalHTTPError

USER_AGENT = "portalkit/0.1.0 (+https://github.com/aviseth/portalkit)"
RETRY_STATUSES = frozenset({408, 425, 429, 500, 502, 503, 504})
DEFAULT_TIMEOUT = 60.0
MAX_ATTEMPTS = 4


def _retry_after_seconds(value: str | None) -> float | None:
    """Read a ``Retry-After`` header, which may be seconds or an HTTP date."""
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    from email.utils import parsedate_to_datetime

    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    now = datetime.now(when.tzinfo) if when.tzinfo else datetime.now()
    return max(0.0, (when - now).total_seconds())


class Client:
    """A thin wrapper over ``httpx.Client`` that retries and raises useful errors."""

    def __init__(
        self,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        headers: dict[str, str] | None = None,
        transport: httpx.BaseTransport | None = None,
        max_attempts: int = MAX_ATTEMPTS,
        sleep: Any = time.sleep,
    ) -> None:
        self.max_attempts = max_attempts
        self._sleep = sleep
        self._client = httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT, **(headers or {})},
            transport=transport,
            limits=httpx.Limits(max_connections=4),
        )

    def get(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("GET", url, **kwargs)

    def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        last: Exception | None = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                response = self._client.request(method, url, **kwargs)
            except httpx.TransportError as error:
                last = error
                if attempt == self.max_attempts:
                    break
                self._back_off(attempt)
                continue

            if response.status_code in RETRY_STATUSES and attempt < self.max_attempts:
                self._back_off(attempt, response.headers.get("Retry-After"))
                continue
            if response.status_code >= 400:
                raise PortalHTTPError(
                    f"{method} {url} returned {response.status_code}: "
                    f"{response.text.strip()[:300]}",
                    status=response.status_code,
                    url=url,
                )
            return response

        raise PortalHTTPError(f"{method} {url} failed after {self.max_attempts} attempts: {last}")

    def json(self, url: str, **kwargs: Any) -> Any:
        response = self.get(url, **kwargs)
        try:
            return response.json()
        except ValueError as error:
            raise PortalHTTPError(
                f"{url} did not return JSON: {response.text.strip()[:200]}", url=url
            ) from error

    def _back_off(self, attempt: int, retry_after: str | None = None) -> None:
        wait = _retry_after_seconds(retry_after)
        if wait is not None:
            self._sleep(min(wait, 60.0))
            return
        # Full jitter. Several notebooks hitting the same portal at once should
        # not all come back at the same moment.
        self._sleep(random.uniform(0, min(2**attempt * 0.5, 8.0)))

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> Client:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
