"""A small registry of well-known datasets, so the first line you write works.

Finding the four-character identifier for a city's 311 dataset is a five minute
detour every single time. ``pk.load("nyc/311")`` is not a substitute for the
full API, it is a way to get someone to a DataFrame before they lose interest.

The shipped list lives in ``catalog.toml`` and is meant to grow by pull request.
Point ``PORTALKIT_CATALOG`` at your own TOML file to add private entries; they
are merged over the built-in ones.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover - exercised only on 3.10
    import tomli as tomllib  # type: ignore[import-not-found]

from portalkit.errors import PortalkitError

ENV_VAR = "PORTALKIT_CATALOG"
BUILTIN = Path(__file__).with_name("catalog.toml")


@dataclass(frozen=True)
class Entry:
    ref: str
    portal: str
    dataset: str
    title: str = ""
    kind: str | None = None
    geometry: str | None = None


class UnknownReference(PortalkitError):
    """No catalog entry with that name."""


@lru_cache(maxsize=1)
def entries() -> dict[str, Entry]:
    """Every known reference, built-in plus whatever ``PORTALKIT_CATALOG`` adds."""
    merged: dict[str, Entry] = {}
    for path in _sources():
        merged.update(_read(path))
    return merged


def resolve(ref: str) -> Entry:
    """Look up ``city/dataset``, with a readable error when it is a near miss."""
    known = entries()
    entry = known.get(ref.strip().lower())
    if entry is not None:
        return entry
    raise UnknownReference(_not_found_message(ref, known))


def refresh() -> None:
    """Forget the cached catalog. Only useful after changing PORTALKIT_CATALOG."""
    entries.cache_clear()


def _sources() -> list[Path]:
    sources = [BUILTIN]
    extra = os.environ.get(ENV_VAR)
    if extra:
        sources.extend(Path(part) for part in extra.split(os.pathsep) if part)
    return [path for path in sources if path.is_file()]


def _read(path: Path) -> dict[str, Entry]:
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    found = {}
    for ref, body in data.get("dataset", {}).items():
        found[ref.lower()] = Entry(
            ref=ref.lower(),
            portal=body["portal"],
            dataset=body["dataset"],
            title=body.get("title", ""),
            kind=body.get("kind"),
            geometry=body.get("geometry"),
        )
    return found


def _not_found_message(ref: str, known: dict[str, Entry]) -> str:
    import difflib

    close = difflib.get_close_matches(ref.lower(), known, n=3)
    if close:
        return f"no catalog entry {ref!r}. Did you mean {', '.join(close)}?"
    place = ref.split("/", 1)[0].lower()
    same_place = sorted(name for name in known if name.startswith(f"{place}/"))
    if same_place:
        return f"no catalog entry {ref!r}. For {place} there is {', '.join(same_place)}."
    return (
        f"no catalog entry {ref!r}. Run 'portalkit catalog' to see the {len(known)} that exist, "
        "or open the portal directly with portalkit.open(url)."
    )
