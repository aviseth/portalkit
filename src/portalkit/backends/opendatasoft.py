"""OpenDataSoft, which is behind a lot of European city and transport portals.

The records API caps ``offset`` at 10000. Walk past it and the server returns an
error rather than more rows, which is a surprising way to lose the tail of a
dataset. Anything that could go past the cap is fetched from the export endpoint
instead, which has no such limit.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from portalkit.backends.base import Portal, Query
from portalkit.errors import DatasetNotFound, PortalHTTPError
from portalkit.http import Client
from portalkit.models import DatasetInfo, Field

API = "/api/explore/v2.1"
#: The records API refuses offsets past this. Beyond it, export.
OFFSET_CAP = 10_000
#: Rows per records request, which the API caps at 100.
PAGE_SIZE = 100


class OpenDataSoftPortal(Portal):
    name = "opendatasoft"

    @classmethod
    def detect(cls, url: str, client: Client) -> bool:
        try:
            payload = client.json(f"{url.rstrip('/')}{API}/catalog/datasets", params={"limit": 1})
        except PortalHTTPError:
            return False
        return isinstance(payload, dict) and "results" in payload

    def search(self, query: str = "", *, limit: int = 20) -> list[DatasetInfo]:
        params: dict[str, Any] = {"limit": min(limit, 100)}
        if query:
            params["where"] = f'search(*, "{query}")'
        payload = self.client.json(f"{self.url}{API}/catalog/datasets", params=params)
        return [self._from_catalog(item) for item in payload.get("results", [])]

    def describe(self, dataset_id: str) -> DatasetInfo:
        try:
            payload = self.client.json(f"{self.url}{API}/catalog/datasets/{dataset_id}")
        except PortalHTTPError as error:
            if error.status in (400, 404):
                raise DatasetNotFound(f"{dataset_id} is not on {self.url}") from error
            raise
        return self._from_catalog(payload)

    def pages(self, dataset_id: str, query: Query) -> Iterator[list[dict[str, Any]]]:
        wanted = query.limit
        if wanted is None or wanted > OFFSET_CAP:
            yield from self._export(dataset_id, query)
            return

        offset = 0
        while offset < wanted:
            page_size = min(PAGE_SIZE, wanted - offset)
            params: dict[str, Any] = {"limit": page_size, "offset": offset}
            if query.where:
                params["where"] = query.where
            if query.select:
                params["select"] = query.select
            if query.order:
                params["order_by"] = query.order
            params.update(query.params or {})

            payload = self.client.json(
                f"{self.url}{API}/catalog/datasets/{dataset_id}/records", params=params
            )
            results = payload.get("results", [])
            if not results:
                return
            yield results
            if len(results) < page_size:
                return
            offset += page_size

    def _export(self, dataset_id: str, query: Query) -> Iterator[list[dict[str, Any]]]:
        """Everything, in one request, from the endpoint with no offset ceiling."""
        params: dict[str, Any] = {}
        if query.limit is not None:
            # The export endpoint defaults to everything. Without this a request
            # for 20000 rows of a ten million row dataset downloads all of it and
            # then throws almost all of it away.
            params["limit"] = query.limit
        if query.where:
            params["where"] = query.where
        if query.select:
            params["select"] = query.select
        if query.order:
            params["order_by"] = query.order
        params.update(query.params or {})
        payload = self.client.json(
            f"{self.url}{API}/catalog/datasets/{dataset_id}/exports/json", params=params
        )
        rows = payload if isinstance(payload, list) else payload.get("results", [])
        if rows:
            yield rows

    def _from_catalog(self, item: dict[str, Any]) -> DatasetInfo:
        identifier = item.get("dataset_id", "")
        meta = (item.get("metas") or {}).get("default", {})
        return DatasetInfo(
            id=identifier,
            name=meta.get("title") or identifier,
            description=meta.get("description", "") or "",
            portal=self.url,
            kind=self.name,
            rows=meta.get("records_count"),
            updated=meta.get("modified"),
            fields=tuple(
                Field(
                    name=field["name"],
                    dtype=field.get("type", "text"),
                    label=field.get("label"),
                    description=field.get("description") or None,
                )
                for field in item.get("fields", [])
                if field.get("name")
            ),
            url=f"{self.url}/explore/dataset/{identifier}/",
        )
