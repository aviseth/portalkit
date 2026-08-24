"""Work out which software a portal runs.

Every backend gets asked, in an order that puts the cheap and unambiguous probes
first. A wrong guess is worse than no guess, so each probe checks for something
only that software returns, rather than for a 200.

Results are remembered for the life of the process. Portals do not change
software between two lines of a notebook.
"""

from __future__ import annotations

from typing import Any

from portalkit.backends import BACKENDS, BY_NAME
from portalkit.backends.base import Portal
from portalkit.cache import Cache
from portalkit.errors import PortalDetectionError
from portalkit.http import Client

_DETECTED: dict[str, str] = {}


def identify(url: str, *, client: Client | None = None) -> str:
    """Return the backend name for ``url``."""
    normalized = url.rstrip("/")
    if normalized in _DETECTED:
        return _DETECTED[normalized]

    owned = client is None
    probe = client or Client()
    try:
        for backend in BACKENDS:
            if backend.detect(normalized, probe):
                _DETECTED[normalized] = backend.name
                return backend.name
    finally:
        if owned:
            probe.close()

    raise PortalDetectionError(
        f"{url} does not answer like Socrata, CKAN, OpenDataSoft or ArcGIS. "
        "If you know what it runs, pass kind= to skip detection. If the portal is behind "
        "a login or a proxy, portalkit cannot reach it."
    )


def connect(
    url: str,
    *,
    kind: str | None = None,
    token: str | None = None,
    cache: bool = True,
    client: Client | None = None,
    cache_dir: Any = None,
) -> Portal:
    """Build the right :class:`~portalkit.backends.base.Portal` for ``url``."""
    shared = client or Client()
    try:
        name = kind or identify(url, client=shared)
        backend = BY_NAME.get(name)
        if backend is None:
            raise PortalDetectionError(
                f"unknown portal kind {name!r}; expected one of {', '.join(sorted(BY_NAME))}"
            )
    except Exception:
        # Only close what we opened. A caller-provided client is theirs to manage.
        if client is None:
            shared.close()
        raise
    return backend(
        url,
        client=shared,
        cache=Cache(cache_dir, enabled=cache),
        token=token,
    )


def forget() -> None:
    """Drop the remembered detection results."""
    _DETECTED.clear()
