"""Socrata, which is what most large US city portals run.

Two things about Socrata drive the code here.

Offset paging without an explicit sort is not stable. The server is free to
return rows in a different order between requests, so a plain
``$limit``/``$offset`` walk can hand you the same row twice and never show you
another one. Socrata's own guidance is to sort by ``:id``, the internal row
identifier, and that is what happens below unless the caller asked for a
different order.

Every value arrives as a string, including numbers and dates. The dataset's
column metadata says what each one actually is, so it is fetched once and used.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

from portalkit.backends.base import PAGE_SIZE, Portal, Query
from portalkit.errors import DatasetNotFound, PortalHTTPError
from portalkit.http import Client
from portalkit.models import DatasetInfo, Field

#: Socrata's internal row id. Sorting by it makes offset paging stable.
ROW_ID = ":id"

#: A SELECT containing one of these is an aggregate, and SoQL will reject an
#: ORDER BY on a column that is not in the GROUP BY. Aggregates return few
#: enough rows that stable paging is not the concern it is for a raw table.
_AGGREGATE = re.compile(r"\b(count|sum|avg|min|max|median|stddev\w*)\s*\(", re.IGNORECASE)


class SocrataPortal(Portal):
    name = "socrata"

    @classmethod
    def detect(cls, url: str, client: Client) -> bool:
        try:
            payload = client.json(f"{url.rstrip('/')}/api/catalog/v1", params={"limit": 1})
        except PortalHTTPError:
            return False
        return isinstance(payload, dict) and "results" in payload

    def search(self, query: str = "", *, limit: int = 20) -> list[DatasetInfo]:
        params: dict[str, Any] = {"limit": limit, "only": "dataset"}
        if query:
            params["q"] = query
        payload = self.client.json(
            f"{self.url}/api/catalog/v1", params=params, headers=self._auth()
        )
        return [self._from_catalog(item) for item in payload.get("results", [])]

    def describe(self, dataset_id: str) -> DatasetInfo:
        try:
            view = self.client.json(f"{self.url}/views/{dataset_id}.json", headers=self._auth())
        except PortalHTTPError as error:
            if error.status == 404:
                raise DatasetNotFound(f"{dataset_id} is not on {self.url}") from error
            raise

        fields = tuple(
            Field(
                name=column["fieldName"],
                dtype=column.get("dataTypeName", "text"),
                label=column.get("name"),
                description=column.get("description") or None,
            )
            for column in view.get("columns", [])
            if column.get("fieldName") and not column["fieldName"].startswith(":@")
        )
        return DatasetInfo(
            id=dataset_id,
            name=view.get("name", dataset_id),
            description=view.get("description", "") or "",
            portal=self.url,
            kind=self.name,
            rows=self._count(dataset_id),
            updated=_timestamp(view.get("rowsUpdatedAt")),
            fields=fields,
            url=f"{self.url}/d/{dataset_id}",
        )

    def pages(self, dataset_id: str, query: Query) -> Iterator[list[dict[str, Any]]]:
        endpoint = f"{self.url}/resource/{dataset_id}.json"
        page_size = min(PAGE_SIZE, query.limit) if query.limit else PAGE_SIZE
        offset = 0
        while True:
            params: dict[str, Any] = {"$limit": page_size, "$offset": offset}
            order = query.order or _default_order(query.select)
            if order:
                params["$order"] = order
            if query.where:
                params["$where"] = query.where
            if query.select:
                params["$select"] = query.select
            params.update(query.params or {})

            rows = self.client.json(endpoint, params=params, headers=self._auth())
            if not isinstance(rows, list) or not rows:
                return
            yield rows
            if len(rows) < page_size:
                return
            offset += page_size

    def _count(self, dataset_id: str) -> int | None:
        try:
            payload = self.client.json(
                f"{self.url}/resource/{dataset_id}.json",
                params={"$select": "count(*) as n"},
                headers=self._auth(),
            )
        except PortalHTTPError:
            return None
        if isinstance(payload, list) and payload:
            try:
                return int(payload[0].get("n", 0))
            except (TypeError, ValueError):
                return None
        return None

    def _from_catalog(self, item: dict[str, Any]) -> DatasetInfo:
        resource = item.get("resource", {})
        names = resource.get("columns_field_name") or resource.get("columns_name") or []
        types = resource.get("columns_datatype") or []
        return DatasetInfo(
            id=resource.get("id", ""),
            name=resource.get("name", ""),
            description=resource.get("description", "") or "",
            portal=self.url,
            kind=self.name,
            updated=_timestamp(resource.get("updatedAt")),
            fields=tuple(
                Field(name=name, dtype=dtype)
                for name, dtype in zip(names, types + [""] * len(names), strict=False)
            ),
            url=item.get("link"),
        )

    def _auth(self) -> dict[str, str]:
        """An app token lifts the anonymous rate limit. Everything works without one."""
        return {"X-App-Token": self.token} if self.token else {}


def _default_order(select: str | None) -> str | None:
    """Sort by row id, unless the query is an aggregate that cannot be sorted by it."""
    if select and _AGGREGATE.search(select):
        return None
    return ROW_ID


def _timestamp(value: Any) -> str | None:
    """Socrata reports update times as unix epochs in some places and ISO in others."""
    if value in (None, ""):
        return None
    if isinstance(value, int | float):
        import datetime as dt

        try:
            return (
                dt.datetime.fromtimestamp(float(value), tz=dt.timezone.utc)
                .replace(tzinfo=None)
                .isoformat(sep=" ", timespec="seconds")
            )
        except (OverflowError, OSError, ValueError):
            return str(value)
    return str(value)
