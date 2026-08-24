import httpx
import pytest

from portalkit.backends.base import Query
from portalkit.backends.ckan import CKANPortal
from portalkit.cache import Cache
from portalkit.errors import DatasetNotFound, PortalkitError

ACTION = "/api/3/action"

PACKAGE = {
    "success": True,
    "result": {
        "name": "311-service-requests",
        "title": "311 Service Requests",
        "notes": "Requests to 311.",
        "metadata_modified": "2026-01-01T00:00:00",
        "resources": [
            {"id": "pdf-1", "name": "Documentation", "datastore_active": False},
            {"id": "res-1", "name": "2026 data", "datastore_active": True},
        ],
    },
}


def build(portal, tmp_path):
    return CKANPortal(
        "https://ckan.test", client=portal.client(), cache=Cache(tmp_path, enabled=False)
    )


def datastore(records, fields=None, total=None):
    return {
        "success": True,
        "result": {
            "records": records,
            "fields": fields or [{"id": "_id", "type": "int"}, {"id": "value", "type": "numeric"}],
            "total": total if total is not None else len(records),
        },
    }


def test_detect(portal):
    portal.route(f"{ACTION}/site_read", {"success": True})
    assert CKANPortal.detect("https://ckan.test", portal.client())


def test_detect_is_false_when_the_action_api_is_absent(portal):
    portal.route(f"{ACTION}/site_read", httpx.Response(404))
    assert not CKANPortal.detect("https://ckan.test", portal.client())


def test_describe_picks_the_queryable_resource(portal, tmp_path):
    portal.route(f"{ACTION}/package_show", PACKAGE)
    portal.route(f"{ACTION}/datastore_search", datastore([], total=99))
    info = build(portal, tmp_path).describe("311-service-requests")
    assert info.id == "311-service-requests:res-1"
    assert info.rows == 99
    assert [f.name for f in info.fields] == ["_id", "value"]


def test_an_explicit_resource_wins(portal, tmp_path):
    package = {**PACKAGE, "result": {**PACKAGE["result"]}}
    portal.route(f"{ACTION}/package_show", package)
    portal.route(f"{ACTION}/datastore_search", datastore([]))
    info = build(portal, tmp_path).describe("311-service-requests:pdf-1")
    assert info.extra["resource_id"] == "pdf-1"


def test_a_package_with_nothing_in_the_datastore_says_so(portal, tmp_path):
    package = {
        "success": True,
        "result": {"name": "files-only", "resources": [{"id": "a", "datastore_active": False}]},
    }
    portal.route(f"{ACTION}/package_show", package)
    with pytest.raises(PortalkitError, match="no resource loaded into the CKAN DataStore"):
        build(portal, tmp_path).describe("files-only")


def test_a_missing_package(portal, tmp_path):
    portal.route(f"{ACTION}/package_show", httpx.Response(404, json={"success": False}))
    with pytest.raises(DatasetNotFound):
        build(portal, tmp_path).describe("nope")


def test_paging_sorts_by_the_row_id(portal, tmp_path):
    portal.route(f"{ACTION}/datastore_search", datastore([{"_id": 1, "value": "2"}]))
    list(build(portal, tmp_path).pages("pkg:res-1", Query()))
    assert portal.params_for(f"{ACTION}/datastore_search")[0]["sort"] == "_id"


def test_paging_walks_every_page(portal, tmp_path):
    def handler(request):
        offset = int(request.url.params["offset"])
        limit = int(request.url.params["limit"])
        remaining = max(0, 12000 - offset)
        return datastore(
            [{"_id": i, "value": str(i)} for i in range(offset, offset + min(limit, remaining))]
        )

    portal.route(f"{ACTION}/datastore_search", handler)
    collected = build(portal, tmp_path).rows("pkg:res-1", Query())
    assert len(collected) == 12000


def test_the_internal_full_text_column_is_dropped(portal, tmp_path):
    portal.route(
        f"{ACTION}/datastore_search",
        datastore([{"_id": 1, "value": "2", "_full_text": "'2'"}]),
    )
    collected = build(portal, tmp_path).rows("pkg:res-1", Query())
    assert "_full_text" not in collected[0]


def test_a_where_clause_goes_through_the_sql_endpoint(portal, tmp_path):
    portal.route(f"{ACTION}/datastore_search_sql", datastore([{"_id": 1, "value": "2"}]))
    collected = build(portal, tmp_path).rows("pkg:res-1", Query(where="value > 1"))
    assert len(collected) == 1
    sql = portal.params_for(f"{ACTION}/datastore_search_sql")[0]["sql"]
    assert 'FROM "res-1"' in sql
    assert "WHERE value > 1" in sql
    assert "ORDER BY" in sql


def test_a_failed_action_is_an_error(portal, tmp_path):
    portal.route(f"{ACTION}/datastore_search", {"success": False, "error": "nope"})
    with pytest.raises(PortalkitError):
        build(portal, tmp_path).rows("pkg:res-1", Query())


def test_search_marks_which_packages_are_queryable(portal, tmp_path):
    portal.route(
        f"{ACTION}/package_search",
        {
            "success": True,
            "result": {
                "results": [
                    PACKAGE["result"],
                    {"name": "files-only", "title": "Files", "resources": []},
                ]
            },
        },
    )
    found = build(portal, tmp_path).search("311")
    assert found[0].id == "311-service-requests:res-1"
    assert found[0].extra["queryable"] is True
    assert found[1].extra["queryable"] is False


def test_a_sort_direction_is_not_swallowed_by_the_quoting(portal, tmp_path):
    portal.route(f"{ACTION}/datastore_search_sql", datastore([{"_id": 1}]))
    build(portal, tmp_path).rows("pkg:res-1", Query(where="value > 1", order="created_at DESC"))
    sql = portal.params_for(f"{ACTION}/datastore_search_sql")[0]["sql"]
    assert 'ORDER BY "created_at" DESC' in sql
