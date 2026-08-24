"""Portal backends. One module per piece of portal software."""

from __future__ import annotations

from portalkit.backends.arcgis import ArcGISPortal
from portalkit.backends.base import Dataset, Portal, Query
from portalkit.backends.ckan import CKANPortal
from portalkit.backends.opendatasoft import OpenDataSoftPortal
from portalkit.backends.socrata import SocrataPortal

#: Detection order. Socrata and CKAN answer on distinctive paths and are cheap
#: to rule out; ArcGIS is last because its probe is the most generic.
BACKENDS: tuple[type[Portal], ...] = (
    SocrataPortal,
    CKANPortal,
    OpenDataSoftPortal,
    ArcGISPortal,
)

BY_NAME: dict[str, type[Portal]] = {backend.name: backend for backend in BACKENDS}

__all__ = [
    "BACKENDS",
    "BY_NAME",
    "ArcGISPortal",
    "CKANPortal",
    "Dataset",
    "OpenDataSoftPortal",
    "Portal",
    "Query",
    "SocrataPortal",
]
