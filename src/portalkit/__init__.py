"""One API for open data portals.

    >>> import portalkit as pk
    >>> portal = pk.open("https://data.cityofchicago.org")
    >>> portal.search("311")[0]
    >>> df = portal.dataset("v6vf-nfxy").to_pandas(limit=1000)

Or, when you just want the data and not the archaeology:

    >>> df = pk.load("chicago/311", limit=1000)
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from portalkit.errors import (
    DatasetNotFound,
    MissingDependency,
    PortalDetectionError,
    PortalHTTPError,
    PortalkitError,
)

if TYPE_CHECKING:
    import pandas as pd

    from portalkit.backends.base import Dataset, Portal
    from portalkit.models import DatasetInfo

__version__ = "0.1.0"

__all__ = [
    "DatasetNotFound",
    "MissingDependency",
    "PortalDetectionError",
    "PortalHTTPError",
    "PortalkitError",
    "__version__",
    "dataset",
    "load",
    "open",
    "search",
]


def open(
    url: str,
    *,
    kind: str | None = None,
    token: str | None = None,
    cache: bool = True,
    **kwargs: Any,
) -> Portal:
    """Connect to a portal, working out what software it runs.

    Pass ``kind`` (``"socrata"``, ``"ckan"``, ``"arcgis"``, ``"opendatasoft"``)
    to skip detection, which saves a round trip when you already know.
    """
    from portalkit.detect import connect

    return connect(url, kind=kind, token=token, cache=cache, **kwargs)


def dataset(ref: str, **kwargs: Any) -> Dataset:
    """A dataset handle from a catalog reference such as ``"nyc/311"``."""
    from portalkit.catalog import resolve

    entry = resolve(ref)
    # An explicit kind wins over the catalog's, which is what someone is asking
    # for when a portal has been migrated and the entry is out of date.
    kwargs.setdefault("kind", entry.kind)
    portal = open(entry.portal, **kwargs)
    return portal.dataset(entry.dataset)


def load(ref: str, **kwargs: Any) -> pd.DataFrame:
    """Fetch a catalog dataset straight into a DataFrame."""
    open_kwargs = {k: kwargs.pop(k) for k in ("token", "cache", "kind") if k in kwargs}
    return dataset(ref, **open_kwargs).to_pandas(**kwargs)


def search(url: str, query: str = "", *, limit: int = 20, **kwargs: Any) -> list[DatasetInfo]:
    """Search one portal without holding on to a connection."""
    return open(url, **kwargs).search(query, limit=limit)
