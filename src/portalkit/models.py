"""The shapes every backend produces, so calling code never has to branch on portal type."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Field:
    """One column, as the portal describes it.

    ``dtype`` is the portal's own type name, not a pandas one. Socrata calls a
    number ``number``, CKAN calls it ``numeric``, ArcGIS calls it
    ``esriFieldTypeDouble``; the translation happens in
    :mod:`portalkit.frames` so the mapping stays in one place.
    """

    name: str
    dtype: str
    label: str | None = None
    description: str | None = None

    @property
    def title(self) -> str:
        return self.label or self.name


@dataclass(frozen=True)
class DatasetInfo:
    """What a portal will tell you about a dataset without downloading it."""

    id: str
    name: str
    description: str = ""
    portal: str = ""
    kind: str = ""
    rows: int | None = None
    updated: str | None = None
    fields: tuple[Field, ...] = ()
    url: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        rows = f", {self.rows:,} rows" if self.rows is not None else ""
        return f"{self.name} ({self.id}{rows})"
