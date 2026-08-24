"""Exceptions, kept few and specific enough to catch."""

from __future__ import annotations


class PortalkitError(Exception):
    """Base class for everything raised here."""


class PortalDetectionError(PortalkitError):
    """The URL does not look like any portal software we can talk to."""


class DatasetNotFound(PortalkitError):
    """The portal has no dataset with that identifier."""


class PortalHTTPError(PortalkitError):
    """The portal answered, but not with anything usable."""

    def __init__(self, message: str, *, status: int | None = None, url: str | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.url = url


class MissingDependency(PortalkitError):
    """An optional dependency is needed for what was asked for."""
