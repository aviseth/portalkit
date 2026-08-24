import httpx
import pytest

from portalkit.backends.base import Query
from portalkit.backends.opendatasoft import API, OFFSET_CAP, OpenDataSoftPortal
from portalkit.cache import Cache
from portalkit.errors import DatasetNotFound

CATALOG = f"{API}/catalog/datasets"
DATASET = f"{CATALOG}/velib"
RECORDS = f"{DATASET}/records"
EXPORT = f"{DATASET}/exports/json"

DEFINITION = {
    "dataset_id": "velib",
    "metas": {
        "default": {
            "title": "Velib availability",
            "description": "Live docks.",
            "records_count": 1470,
            "modified": "2026-08-01",
        }
    },
    "fields": [
        {"name": "station", "type": "text", "label": "Station"},
        {"name": "bikes", "type": "int", "label": "Bikes"},
        {"name": "coordonnees", "type": "geo_point_2d"},
    ],
}


def build(portal, tmp_path):
    return OpenDataSoftPortal(
        "https://ods.test", client=portal.client(), cache=Cache(tmp_path, enabled=False)
    )


def records(count, start=0):
    return {"results": [{"station": f"S{i}", "bikes": i} for i in range(start, start + count)]}


def test_detect(portal):
    portal.route(CATALOG, {"results": [], "total_count": 0})
    assert OpenDataSoftPortal.detect("https://ods.test", portal.client())


def test_detect_is_false_otherwise(portal):
    portal.route(CATALOG, httpx.Response(404))
    assert not OpenDataSoftPortal.detect("https://ods.test", portal.client())


def test_describe(portal, tmp_path):
    portal.route(DATASET, DEFINITION)
    info = build(portal, tmp_path).describe("velib")
    assert info.name == "Velib availability"
    assert info.rows == 1470
    assert [f.name for f in info.fields] == ["station", "bikes", "coordonnees"]


def test_a_missing_dataset(portal, tmp_path):
    portal.route(DATASET, httpx.Response(400, json={"message": "unknown"}))
    with pytest.raises(DatasetNotFound):
        build(portal, tmp_path).describe("velib")


def test_a_small_request_uses_the_records_api(portal, tmp_path):
    portal.route(RECORDS, records(50))
    collected = build(portal, tmp_path).rows("velib", Query(limit=50))
    assert len(collected) == 50
    assert portal.params_for(RECORDS)
    assert not portal.params_for(EXPORT)


def test_the_records_api_is_paged_at_its_own_maximum(portal, tmp_path):
    def handler(request):
        offset = int(request.url.params["offset"])
        limit = int(request.url.params["limit"])
        return records(min(limit, max(0, 250 - offset)), offset)

    portal.route(RECORDS, handler)
    collected = build(portal, tmp_path).rows("velib", Query(limit=250))
    assert len(collected) == 250
    assert [int(p["limit"]) for p in portal.params_for(RECORDS)] == [100, 100, 50]


def test_anything_past_the_offset_ceiling_uses_the_export_endpoint(portal, tmp_path):
    portal.route(EXPORT, [{"station": f"S{i}"} for i in range(OFFSET_CAP + 500)])
    collected = build(portal, tmp_path).rows("velib", Query())
    assert len(collected) == OFFSET_CAP + 500
    assert not portal.params_for(RECORDS)


def test_an_explicit_limit_above_the_ceiling_also_exports(portal, tmp_path):
    portal.route(EXPORT, [{"station": "S1"}])
    build(portal, tmp_path).rows("velib", Query(limit=OFFSET_CAP + 1))
    assert portal.params_for(EXPORT)


def test_filters_are_passed_to_both_paths(portal, tmp_path):
    portal.route(RECORDS, records(1))
    portal.route(EXPORT, [{"station": "S1"}])
    query = Query(where="bikes > 3", select="station", order="bikes DESC", limit=10)
    build(portal, tmp_path).rows("velib", query)
    sent = portal.params_for(RECORDS)[0]
    assert sent["where"] == "bikes > 3"
    assert sent["select"] == "station"
    assert sent["order_by"] == "bikes DESC"

    build(portal, tmp_path).rows("velib", Query(where="bikes > 3"))
    assert portal.params_for(EXPORT)[0]["where"] == "bikes > 3"


def test_search_uses_the_odsql_search_function(portal, tmp_path):
    portal.route(CATALOG, {"results": [DEFINITION]})
    found = build(portal, tmp_path).search("velib")
    assert found[0].id == "velib"
    assert portal.params_for(CATALOG)[0]["where"] == 'search(*, "velib")'


def test_the_export_endpoint_is_told_the_limit(portal, tmp_path):
    """Otherwise a request for 20000 rows downloads the whole dataset first."""
    portal.route(EXPORT, [{"station": f"S{i}"} for i in range(50)])
    build(portal, tmp_path).rows("velib", Query(limit=OFFSET_CAP + 1000))
    assert int(portal.params_for(EXPORT)[0]["limit"]) == OFFSET_CAP + 1000


def test_an_unbounded_export_sends_no_limit(portal, tmp_path):
    portal.route(EXPORT, [{"station": "S1"}])
    build(portal, tmp_path).rows("velib", Query())
    assert "limit" not in portal.params_for(EXPORT)[0]
