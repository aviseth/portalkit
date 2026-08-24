"""An on-disk cache, because the same notebook gets re-run twenty times.

Keyed by everything that could change the answer: the portal, the dataset, and
the exact query. Stored as Parquet, which round-trips dtypes properly, next to a
small JSON sidecar holding the portal's ETag so a revalidation is cheap.

Nothing here expires on its own. Pass ``max_age`` if you want it to, or
``portalkit.cache.clear()`` when you want a clean slate.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

ENV_VAR = "PORTALKIT_CACHE"


def default_dir() -> Path:
    """Where cached frames live: ``$PORTALKIT_CACHE``, else the usual cache directory."""
    override = os.environ.get(ENV_VAR)
    if override:
        return Path(override)
    base = os.environ.get("XDG_CACHE_HOME")
    root = Path(base) if base else Path.home() / ".cache"
    return root / "portalkit"


def key_for(portal: str, dataset: str, query: dict[str, Any] | None = None) -> str:
    """A stable identifier for one exact request."""
    payload = json.dumps(
        {"portal": portal.rstrip("/"), "dataset": dataset, "query": query or {}},
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


@dataclass
class Entry:
    frame: pd.DataFrame
    meta: dict[str, Any]

    @property
    def age_seconds(self) -> float:
        return max(0.0, time.time() - float(self.meta.get("stored_at", 0)))


class Cache:
    """Parquet frames on disk, addressed by request."""

    def __init__(self, directory: Path | str | None = None, *, enabled: bool = True) -> None:
        self.directory = Path(directory) if directory else default_dir()
        self.enabled = enabled

    def get(self, key: str, *, max_age: float | None = None) -> Entry | None:
        if not self.enabled:
            return None
        frame_path, meta_path = self._paths(key)
        if not frame_path.is_file() or not meta_path.is_file():
            return None
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            entry = Entry(frame=pd.read_parquet(frame_path), meta=meta)
        except (OSError, ValueError):
            # A half-written cache entry is not worth an exception; treat it as
            # a miss and let it be overwritten.
            return None
        if max_age is not None and entry.age_seconds > max_age:
            return None
        return entry

    def put(self, key: str, frame: pd.DataFrame, meta: dict[str, Any] | None = None) -> None:
        if not self.enabled:
            return
        frame_path, meta_path = self._paths(key)
        frame_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {**(meta or {}), "stored_at": time.time(), "rows": len(frame)}
        # Write beside the target and rename, so an interrupted run cannot leave
        # a truncated Parquet file behind. The name carries the process id: two
        # notebooks fetching the same dataset at once must not share a scratch
        # file and delete each other's.
        tmp_frame = frame_path.with_suffix(f".parquet.{os.getpid()}.tmp")
        try:
            frame.to_parquet(tmp_frame, index=False)
        except Exception:
            # Deliberately broad. Portals return columns Parquet cannot express:
            # empty structs, mixed-type objects, raw geometry dicts. Arrow raises
            # its own exception hierarchy for each. Failing to cache is a
            # non-event; failing the caller's download because of it is not.
            tmp_frame.unlink(missing_ok=True)
            return
        tmp_frame.replace(frame_path)
        meta_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    def clear(self) -> int:
        """Delete everything cached. Returns the number of entries removed."""
        if not self.directory.is_dir():
            return 0
        removed = 0
        for path in self.directory.glob("*.parquet*"):
            if path.suffix == ".tmp":
                path.unlink(missing_ok=True)
                continue
            path.unlink(missing_ok=True)
            path.with_suffix(".json").unlink(missing_ok=True)
            removed += 1
        return removed

    def _paths(self, key: str) -> tuple[Path, Path]:
        return self.directory / f"{key}.parquet", self.directory / f"{key}.json"


def clear() -> int:
    """Empty the default cache directory."""
    return Cache().clear()
