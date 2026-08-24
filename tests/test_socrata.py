import httpx
import pytest

from conftest import rows
from portalkit.backends.base import Query
from portalkit.backends.socrata import SocrataPortal
from portalkit.cache import Cache
from portalkit.errors import DatasetNotFound

VIEW = {
    "name": "311 Service Requests",
    "description": "Every request.",
    "rowsUpdatedAt": 1700000000,
    "columns": [
        {"fieldName": "sr_number", "dataTypeName": "text", "name": "SR Number"},
        {"fieldName": "created_date", "dataTypeName": "calendar_date", "name": "Created"},
        {"fieldName": "latitude", "dataTypeName": "number", "name": "Latitude"},
        {"fieldName": "location", "dataTypeName": "point", "name": "Location"},
        {"fieldName": ":@computed_region_x", "dataTypeName": "number", "name": "internal"},
    ],
}


def build(portal, tmp_path, **kwargs):
    return SocrataPortal(
        "https://data.test", client=portal.client(), cache=Cache(tmp_path, enabled=False), **kwargs
    )


def test_detect_wants_a_catalog(portal):
    portal.route("/api/catalog/v1", {"results": []})
    assert SocrataPortal.detect("https://data.test", portal.client())


def test_detect_is_false_for_something_else(portal):
    portal.route("/api/catalog/v1", httpx.Response(404))
    assert not SocrataPortal.detect("https://data.test", portal.client())


def test_describe_reads_the_columns(portal, tmp_path):
    portal.route("/views/abcd-1234.json", VIEW)
    portal.route("/resource/abcd-1234.json", [{"n": "42"}])
    info = build(portal, tmp_path).describe("abcd-1234")

    assert info.name == "311 Service Requests"
    assert info.rows == 42
    assert [f.name for f in info.fields] == ["sr_number", "created_date", "latitude", "location"]
    assert info.updated == "2023-11-14 22:13:20"


def test_describe_skips_socratas_internal_columns(portal, tmp_path):
    portal.route("/views/abcd-1234.json", VIEW)
    portal.route("/resource/abcd-1234.json", [{"n": "1"}])
    names = [f.name for f in build(portal, tmp_path).describe("abcd-1234").fields]
    assert not any(name.startswith(":@") for name in names)


def test_missing_dataset(portal, tmp_path):
    portal.route("/views/nope-nope.json", httpx.Response(404, text="not found"))
    with pytest.raises(DatasetNotFound):
        build(portal, tmp_path).describe("nope-nope")


def test_paging_sorts_by_row_id_so_offsets_are_stable(portal, tmp_path):
    portal.route("/resource/abcd-1234.json", rows(1))
    list(build(portal, tmp_path).pages("abcd-1234", Query()))
    assert portal.params_for("/resource/abcd-1234.json")[0]["$order"] == ":id"


def test_an_explicit_order_is_respected(portal, tmp_path):
    portal.route("/resource/abcd-1234.json", rows(1))
    list(build(portal, tmp_path).pages("abcd-1234", Query(order="created_date DESC")))
    assert portal.params_for("/resource/abcd-1234.json")[0]["$order"] == "created_date DESC"


def test_paging_walks_until_a_short_page(portal, tmp_path):
    pages = {0: rows(5000), 5000: rows(5000, 5000), 10000: rows(17, 10000)}

    def handler(request):
        return pages[int(request.url.params["$offset"])]

    portal.route("/resource/abcd-1234.json", handler)
    collected = build(portal, tmp_path).rows("abcd-1234", Query())
    assert len(collected) == 10017
    assert collected[0]["id"] == "0"
    assert collected[-1]["id"] == "10016"


def test_limit_truncates_and_shrinks_the_page(portal, tmp_path):
    portal.route("/resource/abcd-1234.json", rows(10))
    collected = build(portal, tmp_path).rows("abcd-1234", Query(limit=10))
    assert len(collected) == 10
    assert portal.params_for("/resource/abcd-1234.json")[0]["$limit"] == "10"


def test_where_and_select_are_passed_through(portal, tmp_path):
    portal.route("/resource/abcd-1234.json", rows(1))
    list(
        build(portal, tmp_path).pages(
            "abcd-1234", Query(where="latitude > 41", select="sr_number,latitude")
        )
    )
    sent = portal.params_for("/resource/abcd-1234.json")[0]
    assert sent["$where"] == "latitude > 41"
    assert sent["$select"] == "sr_number,latitude"


def test_an_app_token_is_sent_when_given(portal, tmp_path):
    portal.route("/resource/abcd-1234.json", rows(1))
    list(build(portal, tmp_path, token="secret").pages("abcd-1234", Query()))
    assert portal.requests[0].headers["X-App-Token"] == "secret"


def test_frames_get_the_portals_declared_types(portal, tmp_path):
    portal.route("/views/abcd-1234.json", VIEW)
    portal.route(
        "/resource/abcd-1234.json",
        lambda r: (
            [{"n": "2"}]
            if r.url.params.get("$select")
            else [
                {"sr_number": "SR01", "created_date": "2026-01-02T03:04:05", "latitude": "41.8"},
                {"sr_number": "SR02", "created_date": "2026-01-03T03:04:05", "latitude": "41.9"},
            ]
        ),
    )
    frame = build(portal, tmp_path).frame("abcd-1234", Query())
    assert str(frame["created_date"].dtype).startswith("datetime64")
    assert str(frame["latitude"].dtype) == "Float64"
    # Identifiers stay strings, which is the whole point of using the schema.
    assert frame["sr_number"].tolist() == ["SR01", "SR02"]


def test_search_reads_the_catalog(portal, tmp_path):
    portal.route(
        "/api/catalog/v1",
        {
            "results": [
                {
                    "resource": {
                        "id": "abcd-1234",
                        "name": "311",
                        "description": "d",
                        "columns_field_name": ["a", "b"],
                        "columns_datatype": ["text", "number"],
                    },
                    "link": "https://data.test/d/abcd-1234",
                }
            ]
        },
    )
    found = build(portal, tmp_path).search("311")
    assert found[0].id == "abcd-1234"
    assert [(f.name, f.dtype) for f in found[0].fields] == [("a", "text"), ("b", "number")]


def test_an_aggregate_select_drops_the_default_row_id_sort(portal, tmp_path):
    """SoQL rejects ORDER BY :id when :id is not in the GROUP BY."""
    portal.route("/resource/abcd-1234.json", [{"n": "7"}])
    list(build(portal, tmp_path).pages("abcd-1234", Query(select="count(sr_number) as n")))
    assert "$order" not in portal.params_for("/resource/abcd-1234.json")[0]


def test_an_explicit_order_survives_an_aggregate(portal, tmp_path):
    portal.route("/resource/abcd-1234.json", [{"n": "7"}])
    list(
        build(portal, tmp_path).pages(
            "abcd-1234", Query(select="sr_type, count(*) as n", order="n DESC")
        )
    )
    assert portal.params_for("/resource/abcd-1234.json")[0]["$order"] == "n DESC"


def test_a_plain_select_keeps_the_row_id_sort(portal, tmp_path):
    portal.route("/resource/abcd-1234.json", rows(1))
    list(build(portal, tmp_path).pages("abcd-1234", Query(select="sr_number,latitude")))
    assert portal.params_for("/resource/abcd-1234.json")[0]["$order"] == ":id"
