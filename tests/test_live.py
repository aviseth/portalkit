"""Tests that talk to real portals.

Deselected by default (``addopts = -m 'not live'``) because they are slow, they
depend on somebody else's uptime, and a dataset id retiring is not a reason for
somebody's pull request to go red. A nightly job runs them, and when one fails
it usually means a catalog entry needs updating rather than that the code broke.

    pytest -m live
"""

from __future__ import annotations

import pytest

import portalkit as pk
from portalkit import catalog

pytestmark = pytest.mark.live


@pytest.mark.parametrize("ref", sorted(catalog.entries()))
def test_every_catalog_entry_still_resolves(ref: str) -> None:
    info = pk.dataset(ref).info
    assert info.fields, f"{ref} came back with no columns"
    assert info.rows is None or info.rows > 0


def test_socrata_types_and_geometry() -> None:
    gdf = pk.dataset("nyc/collisions").to_geopandas(limit=100, where="latitude IS NOT NULL")
    assert len(gdf) == 100
    assert gdf.crs.to_epsg() == 4326
    assert set(gdf.geometry.geom_type) == {"Point"}


def test_socrata_aggregates_do_not_trip_over_the_default_sort() -> None:
    portal = pk.open("https://data.cityofchicago.org", kind="socrata")
    frame = portal.dataset("v6vf-nfxy").to_pandas(select="count(sr_number) as n", cache=False)
    assert int(frame.iloc[0, 0]) > 1_000_000


def test_arcgis_returns_every_row_the_layer_advertises() -> None:
    """The bug this library exists for: a truncated download that says nothing."""
    layer = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/State_County/MapServer"
    dataset = pk.open(layer, kind="arcgis").dataset("0")
    gdf = dataset.to_geopandas()
    assert len(gdf) == dataset.info.rows
    assert len(gdf) > 50, "a naive read would stop at the server's default page"
    assert gdf.geometry.notna().all()


def test_ckan_resolves_a_package_to_a_queryable_resource() -> None:
    portal = pk.open("https://data.boston.gov", kind="ckan")
    dataset = portal.dataset("311-service-requests")
    assert dataset.info.fields
    assert len(dataset.to_pandas(limit=5)) == 5


def test_opendatasoft_geometry_is_the_shape_not_the_centroid() -> None:
    portal = pk.open("https://data.rennesmetropole.fr", kind="opendatasoft")
    gdf = portal.dataset("amenagement_cyclable").to_geopandas(limit=50)
    assert gdf.geometry.name == "geo_shape"
    assert set(gdf.geometry.geom_type) <= {"LineString", "MultiLineString"}
