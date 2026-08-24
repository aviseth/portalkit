"""Command line interface."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from portalkit import __version__

EPILOG = """\
examples:
  portalkit catalog
  portalkit search https://data.cityofchicago.org 311
  portalkit info nyc/311
  portalkit get chicago/311 --limit 5000 -o requests.parquet
  portalkit get https://data.sfgov.org/resource/vw6y-z8j6 --where "status = 'Open'"
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="portalkit",
        description="Pull open data out of Socrata, CKAN, ArcGIS and OpenDataSoft portals.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"portalkit {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    catalog = sub.add_parser("catalog", help="list the built-in dataset references")
    catalog.add_argument("filter", nargs="?", default="", help="only show references matching this")

    search = sub.add_parser("search", help="search a portal")
    search.add_argument("portal")
    search.add_argument("query", nargs="*", default=[])
    search.add_argument("--limit", type=int, default=20)
    search.add_argument("--kind", choices=["socrata", "ckan", "arcgis", "opendatasoft"])
    search.add_argument("--json", action="store_true")

    info = sub.add_parser("info", help="show a dataset's columns and row count")
    info.add_argument("ref", help="a catalog reference, or a portal URL plus --dataset")
    info.add_argument("--dataset")
    info.add_argument("--kind", choices=["socrata", "ckan", "arcgis", "opendatasoft"])
    info.add_argument("--json", action="store_true")

    get = sub.add_parser("get", help="download a dataset")
    get.add_argument("ref")
    get.add_argument("--dataset")
    get.add_argument("--kind", choices=["socrata", "ckan", "arcgis", "opendatasoft"])
    get.add_argument("--where")
    get.add_argument("--select")
    get.add_argument("--order")
    get.add_argument("--limit", type=int)
    get.add_argument("-o", "--output", type=Path, help="write to .parquet, .csv, .json or .geojson")
    get.add_argument("--no-cache", action="store_true")

    sub.add_parser("clear-cache", help="delete everything portalkit has cached")
    return parser


def main(argv: list[str] | None = None) -> int:
    from portalkit.errors import PortalkitError

    args = build_parser().parse_args(argv)
    try:
        if args.command == "catalog":
            return _catalog(args)
        if args.command == "search":
            return _search(args)
        if args.command == "info":
            return _info(args)
        if args.command == "get":
            return _get(args)
        if args.command == "clear-cache":
            from portalkit.cache import clear

            print(f"removed {clear()} cached dataset(s)")
            return 0
    except KeyboardInterrupt:  # pragma: no cover
        return 130
    except (PortalkitError, ValueError) as error:
        # ValueError covers the argument mistakes this tool can make: a portal
        # URL where a dataset was wanted, an output suffix nobody can write.
        # A traceback would not tell the user anything they need.
        print(f"portalkit: {error}", file=sys.stderr)
        return 1
    return 2


def _catalog(args: argparse.Namespace) -> int:
    from portalkit.catalog import entries

    rows = [
        (entry.ref, entry.title or "", entry.portal)
        for entry in sorted(entries().values(), key=lambda e: e.ref)
        if args.filter.lower() in entry.ref
    ]
    if not rows:
        print(f"nothing in the catalog matches {args.filter!r}")
        return 1
    print(_table(["reference", "dataset", "portal"], rows))
    return 0


def _search(args: argparse.Namespace) -> int:
    import portalkit as pk

    portal = pk.open(args.portal, kind=args.kind)
    results = portal.search(" ".join(args.query), limit=args.limit)
    if args.json:
        print(json.dumps([_as_dict(r) for r in results], indent=2, default=str))
        return 0
    if not results:
        print("no datasets matched")
        return 1
    print(
        _table(
            ["id", "rows", "name"],
            [(r.id, f"{r.rows:,}" if r.rows else "", r.name) for r in results],
            aligns="lrl",
        )
    )
    return 0


def _info(args: argparse.Namespace) -> int:
    dataset = _dataset(args)
    info = dataset.info
    if args.json:
        print(json.dumps(_as_dict(info), indent=2, default=str))
        return 0

    print(info.name)
    if info.description:
        print(f"\n{info.description.strip()[:600]}\n")
    print(f"id       {info.id}")
    print(f"portal   {info.portal} ({info.kind})")
    if info.rows is not None:
        print(f"rows     {info.rows:,}")
    if info.updated:
        print(f"updated  {info.updated}")
    if info.url:
        print(f"page     {info.url}")
    if info.fields:
        print()
        print(
            _table(["column", "type", "label"], [(f.name, f.dtype, f.title) for f in info.fields])
        )
    return 0


def _progress() -> Any:
    """A one-line counter on stderr, so a long download does not look like a hang."""
    if not sys.stderr.isatty():
        return None

    def report(count: int) -> None:
        print(f"\r{count:,} rows...", end="", file=sys.stderr, flush=True)

    return report


def _get(args: argparse.Namespace) -> int:
    dataset = _dataset(args)
    geo = args.output is not None and args.output.suffix.lower() in {".geojson", ".gpkg"}
    kwargs: dict[str, Any] = {
        "where": args.where,
        "select": args.select,
        "order": args.order,
        "limit": args.limit,
        "cache": not args.no_cache,
        "progress": _progress(),
    }
    frame = dataset.to_geopandas(**kwargs) if geo else dataset.to_pandas(**kwargs)
    if sys.stderr.isatty():
        print("\r" + " " * 30 + "\r", end="", file=sys.stderr)

    if args.output is None:
        print(frame.head(20).to_string())
        print(f"\n{len(frame):,} rows x {len(frame.columns)} columns (showing the first 20)")
        return 0

    _write(frame, args.output)
    print(f"wrote {len(frame):,} rows to {args.output}")
    return 0


def _write(frame: Any, path: Path) -> None:
    suffix = path.suffix.lower()
    if suffix == ".parquet":
        frame.to_parquet(path, index=False)
    elif suffix == ".csv":
        frame.to_csv(path, index=False)
    elif suffix == ".json":
        frame.to_json(path, orient="records", indent=2)
    elif suffix in {".geojson", ".gpkg"}:
        frame.to_file(path, driver="GeoJSON" if suffix == ".geojson" else "GPKG")
    else:
        raise ValueError(f"do not know how to write {suffix or path.name}")


def _dataset(args: argparse.Namespace) -> Any:
    import portalkit as pk

    if args.dataset:
        return pk.open(args.ref, kind=args.kind).dataset(args.dataset)
    if "://" in args.ref:
        portal, _, identifier = args.ref.rstrip("/").rpartition("/resource/")
        if portal:
            return pk.open(portal, kind=args.kind).dataset(identifier.removesuffix(".json"))
        raise ValueError(
            f"{args.ref} is a portal URL, not a dataset. Add --dataset, "
            "or use a catalog reference like nyc/311."
        )
    return pk.dataset(args.ref)


def _as_dict(info: Any) -> dict[str, Any]:
    return {
        "id": info.id,
        "name": info.name,
        "description": info.description,
        "portal": info.portal,
        "kind": info.kind,
        "rows": info.rows,
        "updated": info.updated,
        "url": info.url,
        "fields": [{"name": f.name, "type": f.dtype, "label": f.title} for f in info.fields],
    }


def _table(headers: list[str], rows: list[Any], aligns: str = "") -> str:
    body = [[str(cell) for cell in row] for row in rows]
    widths = [len(h) for h in headers]
    for row in body:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(cell))
    aligns = (aligns + "l" * len(headers))[: len(headers)]

    def line(cells: list[str]) -> str:
        parts = [
            cell.rjust(width) if align == "r" else cell.ljust(width)
            for cell, width, align in zip(cells, widths, aligns, strict=False)
        ]
        return "  ".join(parts).rstrip()

    return "\n".join([line(headers), "  ".join("-" * w for w in widths), *(line(r) for r in body)])


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
