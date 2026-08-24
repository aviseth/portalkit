"""The interface every portal backend implements, and the parts none of them should repeat.

A backend's job is small: say whether a URL is one of yours, list datasets,
describe one, and yield pages of rows. Caching, dtype coercion, geometry and the
row limit are handled once, here, so four backends cannot drift into four
slightly different behaviours.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import pandas as pd

from portalkit import frames
from portalkit.cache import Cache, key_for
from portalkit.http import Client
from portalkit.models import DatasetInfo

#: Rows per request. Large enough that a big table is not a thousand round
#: trips, small enough that a struggling portal is not asked for 50 MB at once.
PAGE_SIZE = 5000

#: Geometry types that are only ever a single point, so they lose to a real shape.
POINT_TYPES = frozenset({"point", "geo_point_2d", "location"})

#: Called with the running row count after each page. A full geometry download
#: from a slow municipal server can take a quarter of an hour, and a progress
#: line is the difference between waiting and assuming it has hung.
Progress = Callable[[int], None]


@dataclass
class Query:
    """The parts of a request that change the answer, and therefore the cache key."""

    where: str | None = None
    select: str | None = None
    order: str | None = None
    limit: int | None = None
    params: dict[str, Any] | None = None

    def as_key(self) -> dict[str, Any]:
        return {
            "where": self.where,
            "select": self.select,
            "order": self.order,
            "limit": self.limit,
            "params": self.params,
        }


class Portal(ABC):
    """A data portal, whatever software is behind it."""

    #: Shown in ``DatasetInfo.kind`` and in the CLI.
    name: str = "portal"

    def __init__(
        self,
        url: str,
        *,
        client: Client | None = None,
        cache: Cache | None = None,
        token: str | None = None,
    ) -> None:
        self.url = url.rstrip("/")
        self.client = client or Client()
        self.cache = cache if cache is not None else Cache()
        self.token = token

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self.url}>"

    # --- what a backend must provide ------------------------------------------------

    @classmethod
    @abstractmethod
    def detect(cls, url: str, client: Client) -> bool:
        """True if ``url`` is served by this portal software."""

    @abstractmethod
    def search(self, query: str = "", *, limit: int = 20) -> list[DatasetInfo]:
        """Datasets matching ``query``, most relevant first."""

    @abstractmethod
    def describe(self, dataset_id: str) -> DatasetInfo:
        """Metadata for one dataset, including its columns."""

    @abstractmethod
    def pages(self, dataset_id: str, query: Query) -> Iterator[list[dict[str, Any]]]:
        """Yield pages of rows. Pagination and its per-portal traps live here."""

    # --- what every backend gets for free -------------------------------------------

    def dataset(self, dataset_id: str) -> Dataset:
        """A handle you can pull data from."""
        return Dataset(self, dataset_id)

    def rows(
        self, dataset_id: str, query: Query, *, progress: Progress | None = None
    ) -> list[dict[str, Any]]:
        """All rows for a query, respecting ``query.limit``."""
        if query.limit is not None:
            if query.limit < 0:
                raise ValueError(f"limit cannot be negative, got {query.limit}")
            if query.limit == 0:
                # Asking for nothing should not cost the portal a request.
                return []
        collected: list[dict[str, Any]] = []
        for page in self.pages(dataset_id, query):
            if not page:
                break
            collected.extend(page)
            if progress is not None:
                progress(len(collected))
            if query.limit is not None and len(collected) >= query.limit:
                return collected[: query.limit]
        return collected

    def frame(
        self,
        dataset_id: str,
        query: Query,
        *,
        info: DatasetInfo | None = None,
        use_cache: bool = True,
        max_age: float | None = None,
        progress: Progress | None = None,
    ) -> pd.DataFrame:
        """Rows as a typed DataFrame, from the cache when one is there."""
        key = key_for(self.url, dataset_id, query.as_key())
        if use_cache:
            entry = self.cache.get(key, max_age=max_age)
            if entry is not None:
                return entry.frame

        described = info or self.describe(dataset_id)
        frame = pd.DataFrame(self.rows(dataset_id, query, progress=progress))
        if not frame.empty:
            frame = frames.coerce(frame, described.fields)
        if use_cache:
            self.cache.put(key, frame, {"portal": self.url, "dataset": dataset_id})
        return frame


class Dataset:
    """One dataset on one portal."""

    def __init__(self, portal: Portal, dataset_id: str) -> None:
        self.portal = portal
        self.id = dataset_id
        self._info: DatasetInfo | None = None

    def __repr__(self) -> str:
        return f"<Dataset {self.id} on {self.portal.url}>"

    @property
    def info(self) -> DatasetInfo:
        if self._info is None:
            self._info = self.portal.describe(self.id)
        return self._info

    @property
    def fields(self) -> tuple[Any, ...]:
        return self.info.fields

    def to_pandas(
        self,
        *,
        where: str | None = None,
        select: str | None = None,
        order: str | None = None,
        limit: int | None = None,
        cache: bool = True,
        max_age: float | None = None,
        progress: Progress | None = None,
        **params: Any,
    ) -> pd.DataFrame:
        """Fetch the dataset as a DataFrame.

        ``where``, ``select`` and ``order`` are passed to the portal in its own
        query language, which is SoQL on Socrata, SQL-ish on ArcGIS, and ODSQL
        on OpenDataSoft. Filtering server-side is almost always the difference
        between a two second call and a five minute one.
        """
        query = Query(
            where=where,
            select=select,
            order=order,
            limit=limit,
            params=params or None,
        )
        return self.portal.frame(
            self.id,
            query,
            info=self._info,
            use_cache=cache,
            max_age=max_age,
            progress=progress,
        )

    def to_geopandas(
        self,
        *,
        geometry: str | None = None,
        crs: str | int | None = 4326,
        **kwargs: Any,
    ) -> Any:
        """Fetch the dataset as a GeoDataFrame.

        The geometry column is found from the portal's schema unless you name
        one. Caching is skipped, because a column of geometry objects does not
        survive a Parquet round trip.
        """
        kwargs.setdefault("cache", False)
        frame = self.to_pandas(**kwargs)
        column = geometry or _pick_geometry(self.info, frame)
        if column is None:
            raise ValueError(
                f"{self.id} has no column the portal describes as geometry. "
                "Pass geometry='column_name' if you know which one it is."
            )
        return frames.to_geoframe(frame, geometry=column, crs=crs)


def _pick_geometry(info: DatasetInfo, frame: pd.DataFrame) -> str | None:
    """Choose the geometry column, preferring shapes over the point that summarises them.

    OpenDataSoft datasets usually carry both: ``geo_shape`` with the real
    polygon or line, and ``geo_point_2d`` with its centroid. Defaulting to the
    centroid would quietly throw away the geometry someone asked for.
    """
    candidates = [c for c in frames.geometry_columns(info.fields) if c in frame.columns]
    shapes = [c for c in candidates if frames.dtype_of(info.fields, c) not in POINT_TYPES]
    for column in (*shapes, *candidates):
        return column
    for fallback in ("geometry", "the_geom", "geom", "shape", "geo_shape"):
        if fallback in frame.columns:
            return fallback
    return None
