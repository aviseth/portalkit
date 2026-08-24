"""CKAN, which runs most national portals and a lot of European city ones.

CKAN is a catalogue first and a database second. A dataset ("package") is a bag
of resources, and only the resources that have been pushed into the DataStore
can be queried at all; the rest are just files sitting on disk. So ``describe``
resolves a package to a queryable resource, and says so plainly when there is
not one.

Addressing: pass a package name or id and the first DataStore-backed resource is
used, or pass ``package:resource-id`` to pick one yourself.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from portalkit.backends.base import PAGE_SIZE, Portal, Query
from portalkit.errors import DatasetNotFound, PortalHTTPError, PortalkitError
from portalkit.http import Client
from portalkit.models import DatasetInfo, Field

#: The DataStore's own row id. Sorting by it keeps offset paging stable.
ROW_ID = "_id"


class CKANPortal(Portal):
    name = "ckan"

    @classmethod
    def detect(cls, url: str, client: Client) -> bool:
        try:
            payload = client.json(f"{url.rstrip('/')}/api/3/action/site_read")
        except PortalHTTPError:
            return False
        return isinstance(payload, dict) and payload.get("success") is True

    def search(self, query: str = "", *, limit: int = 20) -> list[DatasetInfo]:
        payload = self._action("package_search", {"q": query or "*:*", "rows": limit})
        return [self._from_package(package) for package in payload.get("results", [])]

    def describe(self, dataset_id: str) -> DatasetInfo:
        package_id, resource_id = _split(dataset_id)
        try:
            package = self._action("package_show", {"id": package_id})
        except PortalHTTPError as error:
            raise DatasetNotFound(f"{package_id} is not on {self.url}") from error

        resource = self._resolve_resource(package, resource_id)
        fields = tuple(
            Field(
                name=item["id"],
                dtype=item.get("type", "text"),
                label=item.get("info", {}).get("label"),
            )
            for item in self._datastore_fields(resource["id"])
            if item.get("id")
        )
        return DatasetInfo(
            id=f"{package_id}:{resource['id']}",
            name=package.get("title") or package.get("name", package_id),
            description=package.get("notes", "") or "",
            portal=self.url,
            kind=self.name,
            rows=self._count(resource["id"]),
            updated=package.get("metadata_modified"),
            fields=fields,
            url=f"{self.url}/dataset/{package.get('name', package_id)}",
            extra={"resource_id": resource["id"], "resource_name": resource.get("name")},
        )

    def pages(self, dataset_id: str, query: Query) -> Iterator[list[dict[str, Any]]]:
        _, resource_id = _split(dataset_id)
        if resource_id is None:
            resource_id = str(self.describe(dataset_id).extra["resource_id"])

        page_size = min(PAGE_SIZE, query.limit) if query.limit else PAGE_SIZE
        offset = 0
        while True:
            params: dict[str, Any] = {
                "resource_id": resource_id,
                "limit": page_size,
                "offset": offset,
                "sort": query.order or ROW_ID,
            }
            if query.select:
                params["fields"] = query.select
            if query.where:
                # The DataStore API has no WHERE. Its SQL endpoint does, and it
                # is the only way to express anything beyond equality filters.
                yield from self._sql_pages(resource_id, query, page_size)
                return
            params.update(query.params or {})

            payload = self._action("datastore_search", params)
            records = _clean(payload.get("records", []))
            if not records:
                return
            yield records
            if len(records) < page_size:
                return
            offset += page_size

    def _sql_pages(
        self, resource_id: str, query: Query, page_size: int
    ) -> Iterator[list[dict[str, Any]]]:
        columns = query.select or "*"
        order = query.order or ROW_ID
        offset = 0
        while True:
            sql = (
                f'SELECT {columns} FROM "{resource_id}" WHERE {query.where} '
                f"ORDER BY {_order_clause(order)} LIMIT {page_size} OFFSET {offset}"
            )
            payload = self._action("datastore_search_sql", {"sql": sql})
            records = _clean(payload.get("records", []))
            if not records:
                return
            yield records
            if len(records) < page_size:
                return
            offset += page_size

    def _resolve_resource(self, package: dict[str, Any], resource_id: str | None) -> dict[str, Any]:
        resources: list[dict[str, Any]] = package.get("resources", [])
        if resource_id:
            for resource in resources:
                if resource.get("id") == resource_id:
                    return resource
            raise DatasetNotFound(f"{package.get('name')} has no resource {resource_id}")
        for resource in resources:
            if resource.get("datastore_active"):
                return resource
        raise PortalkitError(
            f"{package.get('name')} has no resource loaded into the CKAN DataStore, so there is "
            "nothing to query. Its files are listed at "
            f"{self.url}/dataset/{package.get('name')} and can be downloaded directly."
        )

    def _datastore_fields(self, resource_id: str) -> list[dict[str, Any]]:
        try:
            payload = self._action("datastore_search", {"resource_id": resource_id, "limit": 0})
        except PortalHTTPError:
            return []
        # ``_id`` is kept: it is the DataStore's row identifier, it comes back in
        # the records, and typing it is better than leaving one untyped column.
        fields: list[dict[str, Any]] = payload.get("fields", [])
        return fields

    def _count(self, resource_id: str) -> int | None:
        try:
            payload = self._action("datastore_search", {"resource_id": resource_id, "limit": 0})
        except PortalHTTPError:
            return None
        total = payload.get("total")
        return int(total) if isinstance(total, int) else None

    def _from_package(self, package: dict[str, Any]) -> DatasetInfo:
        queryable = next(
            (r for r in package.get("resources", []) if r.get("datastore_active")), None
        )
        identifier = package.get("name") or package.get("id", "")
        return DatasetInfo(
            id=f"{identifier}:{queryable['id']}" if queryable else identifier,
            name=package.get("title") or identifier,
            description=package.get("notes", "") or "",
            portal=self.url,
            kind=self.name,
            updated=package.get("metadata_modified"),
            url=f"{self.url}/dataset/{identifier}",
            extra={"queryable": queryable is not None},
        )

    def _action(self, action: str, params: dict[str, Any]) -> dict[str, Any]:
        headers = {"Authorization": self.token} if self.token else {}
        payload = self.client.json(
            f"{self.url}/api/3/action/{action}", params=params, headers=headers
        )
        if not isinstance(payload, dict) or not payload.get("success", False):
            raise PortalHTTPError(f"{action} failed on {self.url}: {payload}")
        result = payload.get("result", {})
        return result if isinstance(result, dict) else {"records": result}


def _order_clause(order: str) -> str:
    """Quote the column but not the direction, so `created_at DESC` stays valid SQL."""
    parts = order.strip().rsplit(" ", 1)
    if len(parts) == 2 and parts[1].upper() in {"ASC", "DESC"}:
        return f'"{parts[0].strip()}" {parts[1].upper()}'
    return f'"{order.strip()}"'


def _clean(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop the DataStore's internal columns, which are noise in a DataFrame."""
    return [{k: v for k, v in record.items() if k not in {"_full_text"}} for record in records]


def _split(dataset_id: str) -> tuple[str, str | None]:
    package, separator, resource = dataset_id.partition(":")
    return package, resource if separator else None
