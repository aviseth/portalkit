"""The parts of the flow that are shared by every backend."""

import pandas as pd
import pytest

from conftest import rows
from portalkit.backends.socrata import SocrataPortal
from portalkit.cache import Cache

VIEW = {
    "name": "Things",
    "columns": [
        {"fieldName": "id", "dataTypeName": "text"},
        {"fieldName": "value", "dataTypeName": "number"},
        {"fieldName": "where", "dataTypeName": "point"},
    ],
}


def build(portal, tmp_path, enabled=True):
    return SocrataPortal(
        "https://data.test", client=portal.client(), cache=Cache(tmp_path, enabled=enabled)
    )


_UNSET = object()


def wire(portal, data=_UNSET):
    payload = rows(3) if data is _UNSET else data
    portal.route("/views/abcd-1234.json", VIEW)
    portal.route(
        "/resource/abcd-1234.json",
        lambda r: [{"n": "3"}] if r.url.params.get("$select") == "count(*) as n" else payload,
    )


def test_a_second_call_is_served_from_the_cache(portal, tmp_path):
    wire(portal)
    dataset = build(portal, tmp_path).dataset("abcd-1234")
    first = dataset.to_pandas()
    calls = len(portal.requests)
    second = dataset.to_pandas()
    assert len(portal.requests) == calls
    pd.testing.assert_frame_equal(first, second)


def test_a_different_query_is_a_different_cache_entry(portal, tmp_path):
    wire(portal)
    dataset = build(portal, tmp_path).dataset("abcd-1234")
    dataset.to_pandas()
    calls = len(portal.requests)
    dataset.to_pandas(where="value > 1")
    assert len(portal.requests) > calls


def test_caching_can_be_turned_off(portal, tmp_path):
    wire(portal)
    dataset = build(portal, tmp_path, enabled=False).dataset("abcd-1234")
    dataset.to_pandas()
    calls = len(portal.requests)
    dataset.to_pandas()
    assert len(portal.requests) > calls


def test_progress_is_reported_per_page(portal, tmp_path):
    wire(portal)
    seen: list[int] = []
    build(portal, tmp_path, enabled=False).dataset("abcd-1234").to_pandas(progress=seen.append)
    assert seen == [3]


def test_an_empty_result_is_an_empty_frame_not_an_error(portal, tmp_path):
    wire(portal, data=[])
    frame = build(portal, tmp_path).dataset("abcd-1234").to_pandas()
    assert frame.empty


def test_to_geopandas_finds_the_geometry_column_from_the_schema(portal, tmp_path):
    data = [{"id": "1", "value": "2", "where": {"type": "Point", "coordinates": [0, 1]}}]
    wire(portal, data=data)
    gdf = build(portal, tmp_path).dataset("abcd-1234").to_geopandas()
    assert gdf.geometry.name == "where"
    assert gdf.geometry.iloc[0].geom_type == "Point"
    assert gdf.crs.to_epsg() == 4326


def test_to_geopandas_says_so_when_there_is_no_geometry(portal, tmp_path):
    portal.route(
        "/views/abcd-1234.json",
        {"name": "Flat", "columns": [{"fieldName": "id", "dataTypeName": "text"}]},
    )
    portal.route(
        "/resource/abcd-1234.json",
        lambda r: [{"n": "1"}] if r.url.params.get("$select") else [{"id": "1"}],
    )
    with pytest.raises(ValueError, match="no column the portal describes as geometry"):
        build(portal, tmp_path).dataset("abcd-1234").to_geopandas()


def test_info_is_fetched_once(portal, tmp_path):
    wire(portal)
    dataset = build(portal, tmp_path).dataset("abcd-1234")
    first = dataset.info
    calls = len(portal.requests)
    assert dataset.info is first
    assert len(portal.requests) == calls


def test_repr_is_useful(portal, tmp_path):
    dataset = build(portal, tmp_path).dataset("abcd-1234")
    assert "abcd-1234" in repr(dataset)
    assert "data.test" in repr(dataset.portal)


def test_a_real_shape_beats_the_point_that_summarises_it(portal, tmp_path):
    """OpenDataSoft ships both; defaulting to the centroid would lose the geometry."""
    portal.route(
        "/views/abcd-1234.json",
        {
            "name": "Cycleways",
            "columns": [
                {"fieldName": "geo_point_2d", "dataTypeName": "geo_point_2d"},
                {"fieldName": "geo_shape", "dataTypeName": "geo_shape"},
            ],
        },
    )
    row = {
        "geo_point_2d": {"lon": 0.5, "lat": 0.5},
        "geo_shape": {
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": [[0, 0], [1, 1]]},
            "properties": {},
        },
    }
    portal.route(
        "/resource/abcd-1234.json",
        lambda r: [{"n": "1"}] if r.url.params.get("$select") else [row],
    )
    gdf = build(portal, tmp_path).dataset("abcd-1234").to_geopandas()
    assert gdf.geometry.name == "geo_shape"
    assert gdf.geometry.iloc[0].geom_type == "LineString"


def test_a_zero_limit_costs_the_portal_nothing(portal, tmp_path):
    wire(portal)
    dataset = build(portal, tmp_path, enabled=False).dataset("abcd-1234")
    assert dataset.info.fields
    calls = len(portal.requests)
    assert dataset.to_pandas(limit=0).empty
    assert len(portal.requests) == calls


def test_a_negative_limit_is_rejected(portal, tmp_path):
    wire(portal)
    with pytest.raises(ValueError, match="cannot be negative"):
        build(portal, tmp_path, enabled=False).dataset("abcd-1234").to_pandas(limit=-1)
