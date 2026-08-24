"""Turn portal rows into a DataFrame that has the right dtypes and real geometry.

Two problems this exists to solve.

The first is that Socrata hands back every value as a string, including numbers
and dates. Letting pandas guess afterwards gets you a column of floats where a
leading-zero ZIP code used to be. The portal already published its own schema,
so use that instead of guessing.

The second is geometry. Socrata gives GeoJSON, ArcGIS gives its own JSON with
``rings`` and ``paths``, OpenDataSoft gives GeoJSON under a different key. All
three end up as shapely objects here, and geopandas stays an optional install
for people who only want the tabular data.
"""

from __future__ import annotations

from typing import Any, cast

import pandas as pd

from portalkit.errors import MissingDependency
from portalkit.models import Field

#: Portal type name -> pandas dtype. Anything unlisted stays as a string, which
#: is the safe answer for identifiers that only look numeric.
DTYPES: dict[str, str] = {
    # Socrata
    "number": "Float64",
    "double": "Float64",
    "money": "Float64",
    "percent": "Float64",
    "checkbox": "boolean",
    "calendar_date": "datetime64[ns]",
    "date": "datetime64[ns]",
    "floating_timestamp": "datetime64[ns]",
    # CKAN datastore
    "numeric": "Float64",
    "int": "Int64",
    "int4": "Int64",
    "int8": "Int64",
    "float8": "Float64",
    "bool": "boolean",
    "timestamp": "datetime64[ns]",
    "timestamptz": "datetime64[ns]",
    # ArcGIS
    "esriFieldTypeInteger": "Int64",
    "esriFieldTypeSmallInteger": "Int64",
    "esriFieldTypeOID": "Int64",
    "esriFieldTypeDouble": "Float64",
    "esriFieldTypeSingle": "Float64",
    "esriFieldTypeDate": "datetime64[ns]",
    # OpenDataSoft (its "int" is the same spelling CKAN uses, above)
    "decimal": "Float64",
    "boolean": "boolean",
    "datetime": "datetime64[ns]",
}

GEOMETRY_TYPES = frozenset(
    {
        "point",
        "multipoint",
        "line",
        "multiline",
        "linestring",
        "multilinestring",
        "polygon",
        "multipolygon",
        "geo_point_2d",
        "geo_shape",
        # Socrata's legacy compound type: a dict of latitude and longitude.
        "location",
        "esriFieldTypeGeometry",
    }
)


def coerce(frame: pd.DataFrame, fields: tuple[Field, ...]) -> pd.DataFrame:
    """Apply the portal's own declared types to the columns it sent."""
    for column in fields:
        if column.name not in frame.columns:
            continue
        target = DTYPES.get(column.dtype)
        if target is None:
            continue
        frame[column.name] = _convert(frame[column.name], target)
    return frame


def _convert(series: pd.Series, target: str) -> pd.Series:
    """Convert one column, leaving it alone if the portal's schema was wrong.

    Portals do publish schemas that do not match their data. A column declared
    numeric that contains "N/A" should come back as it was rather than as a
    column of nulls, so the caller can see the mess and decide.
    """
    try:
        if target.startswith("datetime"):
            converted = pd.to_datetime(series, errors="raise", format="ISO8601", utc=False)
        elif target in {"Int64", "Float64"}:
            converted = pd.to_numeric(series, errors="raise").astype(target)  # type: ignore[call-overload]
        else:
            converted = series.astype(target)  # type: ignore[call-overload]
    except (ValueError, TypeError, OverflowError):
        return series
    return cast("pd.Series[Any]", converted)


def to_shapely(value: Any) -> Any:
    """Best effort conversion of one portal geometry value into a shapely object."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    shapely = _shapely()

    if isinstance(value, str):
        try:
            return shapely.wkt.loads(value)
        except Exception:
            return None
    if not isinstance(value, dict):
        return None

    # A GeoJSON Feature, which is how OpenDataSoft wraps its geo_shape column.
    if value.get("type") == "Feature":
        return to_shapely(value.get("geometry"))
    # Plain GeoJSON, which is what Socrata returns.
    if "type" in value and ("coordinates" in value or "geometries" in value):
        try:
            return shapely.geometry.shape(value)
        except Exception:
            return None
    # Socrata's older "location" type, and OpenDataSoft's geo_point_2d.
    for lon_key, lat_key in (("longitude", "latitude"), ("lon", "lat")):
        if lon_key in value and lat_key in value:
            try:
                return shapely.geometry.Point(float(value[lon_key]), float(value[lat_key]))
            except (TypeError, ValueError):
                return None
    return esri_to_shapely(value)


def esri_to_shapely(value: dict[str, Any]) -> Any:
    """Convert Esri geometry JSON. Rings, paths, and points, which is all a query returns."""
    shapely = _shapely()
    geometry = shapely.geometry
    try:
        if "x" in value and "y" in value:
            if value["x"] is None or value["y"] is None:
                return None
            return geometry.Point(value["x"], value["y"])
        if "rings" in value:
            return _rings_to_polygon(value["rings"], geometry)
        if "paths" in value:
            paths = value["paths"]
            if not paths:
                return None
            if len(paths) == 1:
                return geometry.LineString(paths[0])
            return geometry.MultiLineString(paths)
        if "points" in value:
            points = value["points"]
            return geometry.MultiPoint(points) if points else None
    except (TypeError, ValueError, IndexError):
        return None
    return None


def _rings_to_polygon(rings: list[Any], geometry: Any) -> Any:
    """Turn Esri rings into a Polygon or MultiPolygon.

    Esri packs every ring of a feature into one flat list and distinguishes them
    by winding: exteriors run clockwise, holes counter-clockwise. A single
    feature can have several exteriors (an island chain, a county split by
    water), so treating everything after the first ring as a hole in the first
    polygon quietly deletes the other parts.
    """
    usable = [ring for ring in rings if ring and len(ring) >= 4]
    if not usable:
        return None

    shells: list[Any] = []
    holes: list[Any] = []
    for ring in usable:
        (holes if geometry.LinearRing(ring).is_ccw else shells).append(ring)
    if not shells:
        # Every ring wound the same way, so there is nothing to interpret as a
        # hole. Take them all as exteriors rather than dropping them.
        shells, holes = usable, []

    parts = []
    for shell in shells:
        polygon = geometry.Polygon(shell)
        inner = [h for h in holes if polygon.contains(geometry.Polygon(h))]
        part = geometry.Polygon(shell, inner)
        parts.append(part if part.is_valid else part.buffer(0))

    if len(parts) == 1:
        return parts[0]
    return geometry.MultiPolygon([p for p in parts if not p.is_empty])


def to_geoframe(
    frame: pd.DataFrame,
    *,
    geometry: str,
    crs: str | int | None = 4326,
) -> Any:
    """Build a GeoDataFrame from a frame whose ``geometry`` column holds portal geometry."""
    geopandas = _geopandas()
    converted = frame.copy()
    converted[geometry] = converted[geometry].map(to_shapely)
    return geopandas.GeoDataFrame(converted, geometry=geometry, crs=crs)


def geometry_columns(fields: tuple[Field, ...]) -> list[str]:
    """Columns the portal says hold geometry."""
    return [f.name for f in fields if f.dtype in GEOMETRY_TYPES]


def dtype_of(fields: tuple[Field, ...], name: str) -> str:
    """The portal's declared type for one column, or an empty string."""
    return next((f.dtype for f in fields if f.name == name), "")


def _shapely() -> Any:
    try:
        import shapely
        import shapely.geometry
        import shapely.wkt
    except ImportError as error:  # pragma: no cover - depends on the install
        raise MissingDependency(
            "geometry needs shapely. Install the extra: pip install 'portalkit[geo]'"
        ) from error
    return shapely


def _geopandas() -> Any:
    try:
        import geopandas
    except ImportError as error:  # pragma: no cover - depends on the install
        raise MissingDependency(
            "to_geopandas() needs geopandas. Install the extra: pip install 'portalkit[geo]'"
        ) from error
    return geopandas
