import pytest

from portalkit.backends.arcgis import MIN_ROWS_PER_REQUEST, ArcGISPortal
from portalkit.backends.base import Query
from portalkit.cache import Cache
from portalkit.errors import PortalHTTPError

LAYER = "/rest/services/Thing/FeatureServer/0"
BASE = "https://gis.test" + LAYER

DEFINITION = {
    "currentVersion": 10.91,
    "name": "Parcels",
    "geometryType": "esriGeometryPolygon",
    "objectIdField": "OBJECTID",
    "maxRecordCount": 2000,
    "advancedQueryCapabilities": {"supportsPagination": True},
    "extent": {"spatialReference": {"latestWkid": 4326}},
    "fields": [
        {"name": "OBJECTID", "type": "esriFieldTypeOID"},
        {"name": "PIN", "type": "esriFieldTypeString"},
        {"name": "SOLD", "type": "esriFieldTypeDate"},
        {"name": "VALUE", "type": "esriFieldTypeDouble"},
    ],
}


def features(count, start=0, geometry=True):
    out = []
    for i in range(start, start + count):
        item = {"attributes": {"OBJECTID": i, "PIN": f"P{i}", "SOLD": 1700000000000, "VALUE": i}}
        if geometry:
            item["geometry"] = {"rings": [[[0, 0], [0, 1], [1, 1], [0, 0]]]}
        out.append(item)
    return {"features": out}


def build(portal, tmp_path, url=BASE):
    return ArcGISPortal(url, client=portal.client(), cache=Cache(tmp_path, enabled=False))


def test_detect(portal):
    portal.route(LAYER, DEFINITION)
    assert ArcGISPortal.detect(BASE, portal.client())


def test_detect_rejects_a_non_arcgis_url(portal):
    portal.route(LAYER, {"results": []})
    assert not ArcGISPortal.detect(BASE, portal.client())


def test_describe_adds_a_geometry_column(portal, tmp_path):
    portal.route(LAYER, DEFINITION)
    portal.route(f"{LAYER}/query", {"count": 12})
    info = build(portal, tmp_path).describe("0")
    assert info.rows == 12
    assert ("geometry", "esriFieldTypeGeometry") in [(f.name, f.dtype) for f in info.fields]
    assert info.extra["supports_pagination"] is True
    assert info.extra["wkid"] == 4326


def test_paging_always_sorts_by_the_object_id(portal, tmp_path):
    portal.route(LAYER, DEFINITION)
    portal.route(
        f"{LAYER}/query",
        lambda r: {"count": 1} if "returnCountOnly" in r.url.params else features(1),
    )
    list(build(portal, tmp_path).pages("0", Query()))
    query_params = [p for p in portal.params_for(f"{LAYER}/query") if "orderByFields" in p]
    assert query_params[0]["orderByFields"] == "OBJECTID ASC"


def test_paging_collects_every_page(portal, tmp_path):
    portal.route(LAYER, DEFINITION)

    def handler(request):
        if "returnCountOnly" in request.url.params:
            return {"count": 2500}
        offset = int(request.url.params["resultOffset"])
        size = int(request.url.params["resultRecordCount"])
        remaining = max(0, 2500 - offset)
        return features(min(size, remaining), offset)

    portal.route(f"{LAYER}/query", handler)
    collected = build(portal, tmp_path).rows("0", Query())
    assert len(collected) == 2500
    assert collected[0]["PIN"] == "P0"
    assert collected[-1]["PIN"] == "P2499"


def test_page_size_backs_off_when_the_server_cannot_manage_it(portal, tmp_path):
    portal.route(LAYER, DEFINITION)
    asked = []

    def handler(request):
        if "returnCountOnly" in request.url.params:
            return {"count": 300}
        size = int(request.url.params["resultRecordCount"])
        asked.append(size)
        if size > 250:
            return {"error": {"code": 500, "message": "Error performing query operation"}}
        offset = int(request.url.params["resultOffset"])
        return features(min(size, max(0, 300 - offset)), offset)

    portal.route(f"{LAYER}/query", handler)
    collected = build(portal, tmp_path).rows("0", Query())

    assert len(collected) == 300
    assert asked[0] > 250, "should start optimistic"
    assert min(asked) <= 250, "should shrink until the server copes"
    assert asked[-1] == min(asked), "and should stay shrunk"


def test_a_server_error_that_never_clears_is_raised(portal, tmp_path):
    portal.route(LAYER, DEFINITION)

    def handler(request):
        if "returnCountOnly" in request.url.params:
            return {"count": 1}
        return {"error": {"code": 500, "message": "broken", "details": ["always"]}}

    portal.route(f"{LAYER}/query", handler)
    with pytest.raises(PortalHTTPError, match="broken"):
        build(portal, tmp_path).rows("0", Query())


def test_layers_without_paging_are_fetched_by_object_id(portal, tmp_path):
    definition = {**DEFINITION, "advancedQueryCapabilities": {"supportsPagination": False}}
    portal.route(LAYER, definition)
    seen_where = []

    def handler(request):
        params = request.url.params
        if "returnCountOnly" in params:
            return {"count": 3}
        if params.get("returnIdsOnly") == "true":
            return {"objectIds": [10, 11, 12]}
        seen_where.append(params["where"])
        ids = [int(i) for i in params["where"].split("(")[1].rstrip(")").split(",")]
        return {"features": features(len(ids), ids[0])["features"]}

    portal.route(f"{LAYER}/query", handler)
    collected = build(portal, tmp_path).rows("0", Query())
    assert len(collected) == 3
    assert seen_where == ["OBJECTID IN (10,11,12)"]


def test_dates_come_back_as_timestamps_not_epoch_milliseconds(portal, tmp_path):
    portal.route(LAYER, DEFINITION)
    portal.route(
        f"{LAYER}/query",
        lambda r: {"count": 1} if "returnCountOnly" in r.url.params else features(1),
    )
    frame = build(portal, tmp_path).frame("0", Query())
    assert str(frame["SOLD"].dtype).startswith("datetime64")
    assert frame["SOLD"].iloc[0].year == 2023


def test_geometry_is_requested_only_for_spatial_layers(portal, tmp_path):
    definition = {k: v for k, v in DEFINITION.items() if k != "geometryType"}
    portal.route(LAYER, definition)
    portal.route(
        f"{LAYER}/query",
        lambda r: (
            {"count": 1} if "returnCountOnly" in r.url.params else features(1, geometry=False)
        ),
    )
    list(build(portal, tmp_path).pages("0", Query()))
    sent = [p for p in portal.params_for(f"{LAYER}/query") if "returnGeometry" in p]
    assert sent[0]["returnGeometry"] == "false"


def test_a_service_url_gets_the_layer_appended(portal, tmp_path):
    service = "/rest/services/Thing/FeatureServer"
    portal.route(f"{service}/2", DEFINITION)
    portal.route(f"{service}/2/query", {"count": 0})
    info = build(portal, tmp_path, url="https://gis.test" + service).describe("2")
    assert info.url.endswith("/FeatureServer/2")


def test_minimum_page_size_is_respected():
    assert MIN_ROWS_PER_REQUEST >= 1


def test_a_short_page_is_not_the_end_when_the_server_says_otherwise(portal, tmp_path):
    """The truncation bug in miniature: fewer rows than asked for, but more to come."""
    portal.route(LAYER, DEFINITION)
    pages = [
        {**features(3), "exceededTransferLimit": True},
        {**features(3, 3), "exceededTransferLimit": True},
        {**features(2, 6), "exceededTransferLimit": False},
    ]
    calls = []

    def handler(request):
        if "returnCountOnly" in request.url.params:
            return {"count": 8}
        calls.append(request)
        return pages[min(len(calls) - 1, len(pages) - 1)]

    portal.route(f"{LAYER}/query", handler)
    collected = build(portal, tmp_path).rows("0", Query())
    assert len(collected) == 8


def test_a_flagged_empty_page_advances_instead_of_looping(portal, tmp_path):
    portal.route(LAYER, DEFINITION)
    seen = []

    def handler(request):
        if "returnCountOnly" in request.url.params:
            return {"count": 1}
        offset = int(request.url.params["resultOffset"])
        seen.append(offset)
        if len(seen) == 1:
            return {"features": [], "exceededTransferLimit": True}
        return {**features(1), "exceededTransferLimit": False}

    portal.route(f"{LAYER}/query", handler)
    collected = build(portal, tmp_path).rows("0", Query())
    assert len(collected) == 1
    assert seen[0] != seen[1], "an empty flagged page must not be requested twice"
