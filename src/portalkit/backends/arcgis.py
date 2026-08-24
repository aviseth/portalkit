"""ArcGIS FeatureServer and MapServer, which is where most municipal GIS actually lives.

This backend exists because of one specific, quiet failure. Point
``geopandas.read_file()`` at a FeatureServer layer and you get 1000 rows back
with no warning, because that is the server's ``maxRecordCount`` and nothing
tells you the answer was cut short. People publish analyses based on that.

Getting all the rows means paging, and paging has two traps of its own:

* ``resultOffset`` without an ``orderByFields`` is not stable, for the same
  reason it is not stable on Socrata. Sorting by the object id field fixes it.
* Not every layer supports paging at all. Older servers advertise
  ``supportsPagination: false``, and the only reliable route there is to ask for
  the object ids first and then fetch them in batches by id.

Both paths are implemented. Dates come back as epoch milliseconds and are
converted here, where the field types are already in hand.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from portalkit.backends.base import Portal, Query
from portalkit.errors import DatasetNotFound, PortalHTTPError
from portalkit.http import Client
from portalkit.models import DatasetInfo, Field

#: Object ids per request when paging by id. Keeps the URL inside what servers accept.
ID_BATCH = 500
#: Rows per request. Layers advertise maxRecordCount values as high as 100000,
#: which is not a serious offer once polygons are involved: the response takes
#: minutes to build and times out. These caps are what actually comes back.
MAX_ROWS_PER_REQUEST = 5000
MAX_ROWS_WITH_GEOMETRY = 500
#: Never shrink below this. A layer whose polygons are so large that one row at
#: a time fails is broken, and should say so rather than loop.
MIN_ROWS_PER_REQUEST = 1
#: Decimal places of coordinates to ask for. Six is about 10 cm at the equator,
#: which is finer than any municipal dataset is actually surveyed to, and it
#: roughly halves the size of a polygon response.
GEOMETRY_PRECISION = 6
GEOMETRY_COLUMN = "geometry"


class ArcGISPortal(Portal):
    name = "arcgis"

    @classmethod
    def detect(cls, url: str, client: Client) -> bool:
        try:
            payload = client.json(url.rstrip("/"), params={"f": "json"})
        except PortalHTTPError:
            return False
        if not isinstance(payload, dict):
            return False
        return "currentVersion" in payload and (
            "layers" in payload or "fields" in payload or "services" in payload
        )

    def search(self, query: str = "", *, limit: int = 20) -> list[DatasetInfo]:
        """List the layers of this service, filtered by name."""
        payload = self.client.json(self.url, params={"f": "json"})
        layers = [*payload.get("layers", []), *payload.get("tables", [])]
        if not layers and "fields" in payload:
            # The URL is a single layer, not a service.
            layers = [{"id": _layer_index(self.url), "name": payload.get("name", self.url)}]
        needle = query.lower()
        matches = [
            layer for layer in layers if not needle or needle in str(layer.get("name", "")).lower()
        ]
        return [
            DatasetInfo(
                id=str(layer.get("id")),
                name=str(layer.get("name", "")),
                description=str(layer.get("description", "") or ""),
                portal=self.url,
                kind=self.name,
                url=self._layer_url(str(layer.get("id"))),
            )
            for layer in matches[:limit]
        ]

    def describe(self, dataset_id: str) -> DatasetInfo:
        layer = self._layer_url(dataset_id)
        try:
            payload = self.client.json(layer, params={"f": "json"})
        except PortalHTTPError as error:
            if error.status == 404:
                raise DatasetNotFound(f"no layer {dataset_id} at {self.url}") from error
            raise
        if "error" in payload:
            raise DatasetNotFound(f"no layer {dataset_id} at {self.url}: {payload['error']}")

        fields = tuple(
            Field(
                name=item["name"],
                dtype=item.get("type", "esriFieldTypeString"),
                label=item.get("alias"),
            )
            for item in payload.get("fields", [])
            if item.get("name")
        )
        if payload.get("geometryType"):
            fields = (*fields, Field(name=GEOMETRY_COLUMN, dtype="esriFieldTypeGeometry"))

        return DatasetInfo(
            id=dataset_id,
            name=payload.get("name", dataset_id),
            description=payload.get("description", "") or "",
            portal=self.url,
            kind=self.name,
            rows=self._count(layer),
            fields=fields,
            url=layer,
            extra={
                "geometry_type": payload.get("geometryType"),
                "object_id_field": _object_id_field(payload),
                "max_record_count": payload.get("maxRecordCount"),
                "supports_pagination": _supports_pagination(payload),
                "wkid": _wkid(payload),
            },
        )

    def pages(self, dataset_id: str, query: Query) -> Iterator[list[dict[str, Any]]]:
        info = self.describe(dataset_id)
        layer = self._layer_url(dataset_id)
        oid = str(info.extra.get("object_id_field") or "OBJECTID")
        wants_geometry = bool(info.extra.get("geometry_type"))
        ceiling = MAX_ROWS_WITH_GEOMETRY if wants_geometry else MAX_ROWS_PER_REQUEST
        page_size = min(
            int(info.extra.get("max_record_count") or 1000),
            ceiling,
            query.limit or ceiling,
        )
        date_fields = {f.name for f in info.fields if f.dtype == "esriFieldTypeDate"}

        if info.extra.get("supports_pagination"):
            source = self._pages_by_offset(layer, query, oid, page_size, wants_geometry)
        else:
            source = self._pages_by_id(layer, query, oid, page_size, wants_geometry)

        for features in source:
            yield [_flatten(feature, date_fields, wants_geometry) for feature in features]

    def _pages_by_offset(
        self,
        layer: str,
        query: Query,
        oid: str,
        page_size: int,
        wants_geometry: bool,
    ) -> Iterator[list[dict[str, Any]]]:
        offset = 0
        size = page_size
        while True:
            params = self._query_params(query, oid, wants_geometry)
            params["resultOffset"] = offset
            payload, size = self._fetch(layer, params, size)
            features = payload.get("features", [])
            more = bool(payload.get("exceededTransferLimit"))
            if not features:
                # A flagged empty page means the server has more but could not
                # build this one. Step past it rather than asking again forever.
                if more:
                    offset += size
                    continue
                return
            yield features
            # Advance by what came back, not by what was asked for: the page size
            # shrinks when a server cannot build a response that large.
            offset += len(features)
            # A short page is only the end of the data when the server has not
            # told us otherwise. Trusting the length alone truncates downloads,
            # which is the exact bug this backend exists to avoid.
            if not more and len(features) < size:
                return

    def _pages_by_id(
        self,
        layer: str,
        query: Query,
        oid: str,
        page_size: int,
        wants_geometry: bool,
    ) -> Iterator[list[dict[str, Any]]]:
        """The fallback for servers that cannot page: fetch ids, then fetch by id."""
        ids_payload = _checked(
            self.client.json(
                f"{layer}/query",
                params={
                    "f": "json",
                    "where": query.where or "1=1",
                    "returnIdsOnly": "true",
                    **(query.params or {}),
                },
            ),
            layer,
        )
        object_ids = ids_payload.get("objectIds") or []
        batch = min(page_size, ID_BATCH)
        start = 0
        while start < len(object_ids):
            chunk = object_ids[start : start + batch]
            params = self._query_params(query, oid, wants_geometry)
            params["where"] = f"{oid} IN ({','.join(str(i) for i in chunk)})"
            try:
                payload = _checked(self.client.json(f"{layer}/query", params=params), layer)
            except PortalHTTPError:
                if batch <= MIN_ROWS_PER_REQUEST:
                    raise
                batch = max(MIN_ROWS_PER_REQUEST, batch // 2)
                continue
            features = payload.get("features", [])
            if features:
                yield features
            start += len(chunk)

    def _fetch(self, layer: str, params: dict[str, Any], size: int) -> tuple[dict[str, Any], int]:
        """Request one page, backing off the page size until the server can manage it.

        A layer's advertised ``maxRecordCount`` describes what it will return for
        cheap rows. Ask for the same number of full-resolution polygons and the
        server returns a 500 wrapped in a 200 rather than a smaller page. There is
        no way to know the real ceiling except to find it, so: halve and retry, and
        keep the smaller size for the rest of the walk.
        """
        while True:
            params["resultRecordCount"] = size
            try:
                return _checked(self.client.json(f"{layer}/query", params=params), layer), size
            except PortalHTTPError:
                if size <= MIN_ROWS_PER_REQUEST:
                    raise
                size = max(MIN_ROWS_PER_REQUEST, size // 2)

    def _query_params(self, query: Query, oid: str, wants_geometry: bool) -> dict[str, Any]:
        params: dict[str, Any] = {
            "f": "json",
            "where": query.where or "1=1",
            "outFields": query.select or "*",
            # Without a sort, offset paging can repeat and skip rows.
            "orderByFields": query.order or f"{oid} ASC",
            "returnGeometry": "true" if wants_geometry else "false",
            "outSR": 4326,
        }
        if wants_geometry:
            params["geometryPrecision"] = GEOMETRY_PRECISION
        params.update(query.params or {})
        return params

    def _count(self, layer: str) -> int | None:
        try:
            payload = self.client.json(
                f"{layer}/query",
                params={"f": "json", "where": "1=1", "returnCountOnly": "true"},
            )
        except PortalHTTPError:
            return None
        count = payload.get("count")
        return int(count) if isinstance(count, int) else None

    def _layer_url(self, dataset_id: str) -> str:
        if dataset_id.startswith("http"):
            return dataset_id.rstrip("/")
        if _layer_index(self.url) is not None:
            return self.url
        return f"{self.url}/{dataset_id}"


def _checked(payload: dict[str, Any], layer: str) -> dict[str, Any]:
    """ArcGIS reports failures inside a 200 response. Do not mistake one for no rows."""
    error = payload.get("error")
    if error:
        message = error.get("message") if isinstance(error, dict) else error
        details = " ".join(error.get("details", [])) if isinstance(error, dict) else ""
        raise PortalHTTPError(f"{layer}/query failed: {message} {details}".strip())
    return payload


def _flatten(
    feature: dict[str, Any], date_fields: set[str], wants_geometry: bool
) -> dict[str, Any]:
    row = dict(feature.get("attributes", {}))
    for name in date_fields:
        row[name] = _from_epoch_ms(row.get(name))
    if wants_geometry:
        row[GEOMETRY_COLUMN] = feature.get("geometry")
    return row


def _from_epoch_ms(value: Any) -> Any:
    """ArcGIS date fields are epoch milliseconds. Hand back something pandas can parse."""
    if value is None or isinstance(value, str):
        return value
    try:
        import datetime as dt

        return dt.datetime.fromtimestamp(value / 1000, tz=dt.timezone.utc).replace(tzinfo=None)
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def _layer_index(url: str) -> str | None:
    tail = url.rstrip("/").rsplit("/", 1)[-1]
    return tail if tail.isdigit() else None


def _object_id_field(payload: dict[str, Any]) -> str:
    if payload.get("objectIdField"):
        return str(payload["objectIdField"])
    for item in payload.get("fields", []):
        if item.get("type") == "esriFieldTypeOID":
            return str(item["name"])
    return "OBJECTID"


def _supports_pagination(payload: dict[str, Any]) -> bool:
    advanced = payload.get("advancedQueryCapabilities") or {}
    if "supportsPagination" in advanced:
        return bool(advanced["supportsPagination"])
    # Paging arrived in 10.3. Anything older has to go through object ids.
    try:
        return float(payload.get("currentVersion", 0)) >= 10.3
    except (TypeError, ValueError):
        return False


def _wkid(payload: dict[str, Any]) -> int | None:
    reference = (payload.get("extent") or {}).get("spatialReference") or {}
    wkid = reference.get("latestWkid") or reference.get("wkid")
    return int(wkid) if isinstance(wkid, int) else None
