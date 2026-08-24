# Changelog

## 0.1.1

- Restructured the README: badges, installation, reference tables for configuration and
  commands, and a factual comparison against the neighbouring tools. No code changes.

## 0.1.0

First release.

- One API across Socrata, CKAN, ArcGIS FeatureServer/MapServer and OpenDataSoft, with the
  portal's software detected from its URL.
- Pagination that returns the whole dataset: stable sort orders so offsets do not repeat rows,
  object-id batching for ArcGIS layers that cannot page, the export endpoint for OpenDataSoft
  requests past its offset ceiling, and adaptive page sizes when a server cannot build the
  response it advertised.
- Column types taken from the portal's own schema rather than inferred, so identifiers stay
  identifiers.
- Geometry from all four portals converted to shapely, with `geopandas` behind a `[geo]` extra.
- On-disk Parquet caching keyed by portal, dataset and query.
- A `portalkit` command for searching, inspecting and downloading.
- A starter catalog of eleven city datasets, extensible by pull request or by
  `PORTALKIT_CATALOG`.
