import json

import pandas as pd
import pytest

from portalkit.cli import main


def test_version(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])
    assert exit_info.value.code == 0
    assert "portalkit" in capsys.readouterr().out


def test_catalog_lists_references(capsys):
    assert main(["catalog"]) == 0
    out = capsys.readouterr().out
    assert "nyc/311" in out
    assert "reference" in out


def test_catalog_filters(capsys):
    assert main(["catalog", "chicago"]) == 0
    out = capsys.readouterr().out
    assert "chicago/311" in out
    assert "nyc/311" not in out


def test_catalog_with_no_matches(capsys):
    assert main(["catalog", "atlantis"]) == 1
    assert "nothing in the catalog" in capsys.readouterr().out


def test_clear_cache(capsys, monkeypatch, tmp_path):
    monkeypatch.setenv("PORTALKIT_CACHE", str(tmp_path))
    assert main(["clear-cache"]) == 0
    assert "removed" in capsys.readouterr().out


def test_an_unknown_reference_is_reported_not_raised(capsys):
    assert main(["info", "atlantis/canals"]) == 1
    assert "no catalog entry" in capsys.readouterr().err


def test_a_portal_url_without_a_dataset_explains_what_to_do(capsys):
    assert main(["get", "https://data.test"]) == 1
    assert "is a portal URL, not a dataset" in capsys.readouterr().err


def test_write_dispatches_on_the_suffix(tmp_path):
    from portalkit.cli import _write

    frame = pd.DataFrame({"a": [1, 2]})
    for name in ("out.parquet", "out.csv", "out.json"):
        path = tmp_path / name
        _write(frame, path)
        assert path.is_file()


def test_write_rejects_an_unknown_suffix(tmp_path):
    from portalkit.cli import _write

    with pytest.raises(ValueError, match="do not know how to write"):
        _write(pd.DataFrame({"a": [1]}), tmp_path / "out.xyz")


def test_json_output_shape():
    from portalkit.cli import _as_dict
    from portalkit.models import DatasetInfo, Field

    payload = _as_dict(
        DatasetInfo(id="a", name="A", fields=(Field("x", "text", label="X"),), rows=3)
    )
    assert json.loads(json.dumps(payload))["fields"] == [
        {"name": "x", "type": "text", "label": "X"}
    ]
