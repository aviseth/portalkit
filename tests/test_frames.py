import pandas as pd
import pytest

from portalkit import frames
from portalkit.models import Field


def test_numbers_and_dates_follow_the_declared_types():
    frame = pd.DataFrame({"n": ["1", "2"], "d": ["2026-01-01T00:00:00", "2026-01-02T00:00:00"]})
    result = frames.coerce(frame, (Field("n", "number"), Field("d", "calendar_date")))
    assert str(result["n"].dtype) == "Float64"
    assert str(result["d"].dtype).startswith("datetime64")


def test_text_columns_are_left_alone_even_when_they_look_numeric():
    frame = pd.DataFrame({"zip": ["02134", "07030"]})
    result = frames.coerce(frame, (Field("zip", "text"),))
    assert result["zip"].tolist() == ["02134", "07030"]


def test_a_column_that_contradicts_the_schema_is_kept_as_it_arrived():
    frame = pd.DataFrame({"n": ["1", "N/A"]})
    result = frames.coerce(frame, (Field("n", "number"),))
    assert result["n"].tolist() == ["1", "N/A"]


def test_a_column_the_portal_describes_but_did_not_send_is_ignored():
    frame = pd.DataFrame({"a": [1]})
    frames.coerce(frame, (Field("missing", "number"),))


def test_geometry_columns_come_from_the_schema():
    fields = (Field("name", "text"), Field("where", "point"), Field("shape", "multipolygon"))
    assert frames.geometry_columns(fields) == ["where", "shape"]


def test_geojson_becomes_shapely():
    point = frames.to_shapely({"type": "Point", "coordinates": [-87.6, 41.8]})
    assert point.geom_type == "Point"
    assert point.x == pytest.approx(-87.6)


def test_socratas_older_location_type_becomes_a_point():
    point = frames.to_shapely({"latitude": "41.8", "longitude": "-87.6"})
    assert point.geom_type == "Point"
    assert point.y == pytest.approx(41.8)


def test_esri_rings_become_a_polygon():
    polygon = frames.to_shapely({"rings": [[[0, 0], [0, 1], [1, 1], [0, 0]]]})
    assert polygon.geom_type == "Polygon"
    assert polygon.area == pytest.approx(0.5)


def test_esri_rings_with_a_hole():
    outer = [[0, 0], [0, 10], [10, 10], [10, 0], [0, 0]]
    hole = [[2, 2], [4, 2], [4, 4], [2, 4], [2, 2]]
    polygon = frames.to_shapely({"rings": [outer, hole]})
    assert polygon.area == pytest.approx(96)


def test_esri_paths_become_a_line():
    line = frames.to_shapely({"paths": [[[0, 0], [1, 1]]]})
    assert line.geom_type == "LineString"


def test_esri_multiple_paths_become_a_multilinestring():
    line = frames.to_shapely({"paths": [[[0, 0], [1, 1]], [[2, 2], [3, 3]]]})
    assert line.geom_type == "MultiLineString"


def test_esri_point():
    point = frames.to_shapely({"x": 1.0, "y": 2.0})
    assert (point.x, point.y) == (1.0, 2.0)


def test_wkt_strings_are_accepted():
    assert frames.to_shapely("POINT (1 2)").geom_type == "Point"


@pytest.mark.parametrize(
    "value",
    [None, float("nan"), {}, {"x": None, "y": None}, {"rings": []}, {"paths": []}, "not wkt", 3],
)
def test_things_that_are_not_geometry_come_back_as_none(value):
    assert frames.to_shapely(value) is None


def test_to_geoframe_sets_the_crs():
    frame = pd.DataFrame({"g": [{"type": "Point", "coordinates": [0, 0]}], "n": [1]})
    gdf = frames.to_geoframe(frame, geometry="g", crs=4326)
    assert gdf.crs.to_epsg() == 4326
    assert gdf.geometry.iloc[0].geom_type == "Point"


def test_a_geojson_feature_is_unwrapped():
    feature = {
        "type": "Feature",
        "geometry": {"type": "LineString", "coordinates": [[0, 0], [1, 1]]},
        "properties": {},
    }
    assert frames.to_shapely(feature).geom_type == "LineString"


def test_opendatasofts_lon_lat_point():
    point = frames.to_shapely({"lon": -1.677, "lat": 47.993})
    assert point.geom_type == "Point"
    assert point.x == pytest.approx(-1.677)


def test_dtype_of():
    fields = (Field("a", "point"), Field("b", "geo_shape"))
    assert frames.dtype_of(fields, "b") == "geo_shape"
    assert frames.dtype_of(fields, "missing") == ""


def test_esri_multipart_rings_keep_every_part():
    """A county split by water has two exteriors, not one exterior and a hole."""
    # Both wound clockwise, which is how Esri marks an exterior.
    left = [[0, 0], [0, 2], [2, 2], [2, 0], [0, 0]]
    right = [[5, 0], [5, 2], [7, 2], [7, 0], [5, 0]]
    shape = frames.to_shapely({"rings": [left, right]})
    assert shape.geom_type == "MultiPolygon"
    assert shape.area == pytest.approx(8)


def test_esri_holes_are_assigned_to_the_shell_that_contains_them():
    outer = [[0, 0], [0, 10], [10, 10], [10, 0], [0, 0]]  # clockwise: an exterior
    hole = [[2, 2], [4, 2], [4, 4], [2, 4], [2, 2]]  # counter-clockwise: a hole
    far = [[20, 0], [20, 4], [24, 4], [24, 0], [20, 0]]  # a second exterior
    shape = frames.to_shapely({"rings": [outer, hole, far]})
    assert shape.geom_type == "MultiPolygon"
    assert shape.area == pytest.approx(100 - 4 + 16)


def test_rings_all_wound_the_same_way_are_all_kept():
    a = [[0, 0], [0, 1], [1, 1], [0, 0]]
    b = [[5, 5], [5, 6], [6, 6], [5, 5]]
    shape = frames.to_shapely({"rings": [a, b]})
    assert shape.area == pytest.approx(1.0)
