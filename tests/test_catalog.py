import pytest

from portalkit import catalog
from portalkit.catalog import UnknownReference


@pytest.fixture(autouse=True)
def _fresh():
    catalog.refresh()
    yield
    catalog.refresh()


def test_the_shipped_catalog_is_not_empty():
    assert len(catalog.entries()) >= 10


def test_every_entry_has_what_it_needs():
    for entry in catalog.entries().values():
        assert entry.portal.startswith("https://")
        assert entry.dataset
        assert entry.title
        assert "/" in entry.ref


def test_resolve():
    entry = catalog.resolve("nyc/311")
    assert entry.portal == "https://data.cityofnewyork.us"
    assert entry.kind == "socrata"


def test_resolve_is_case_insensitive():
    assert catalog.resolve("NYC/311").ref == "nyc/311"


def test_a_typo_gets_a_suggestion():
    with pytest.raises(UnknownReference, match="Did you mean"):
        catalog.resolve("nyc/331")


def test_a_known_city_with_an_unknown_dataset_lists_what_it_has():
    with pytest.raises(UnknownReference, match="For chicago there is"):
        catalog.resolve("chicago/parking-meters-and-such")


def test_an_unknown_everything_points_at_the_catalog_command():
    with pytest.raises(UnknownReference, match="portalkit catalog"):
        catalog.resolve("atlantis/canals")


def test_a_local_catalog_file_is_merged_in(tmp_path, monkeypatch):
    extra = tmp_path / "mine.toml"
    extra.write_text(
        '[dataset."home/bins"]\nportal = "https://data.test"\ndataset = "abcd-1234"\n'
        'title = "Bin collections"\n'
    )
    monkeypatch.setenv("PORTALKIT_CATALOG", str(extra))
    catalog.refresh()
    assert catalog.resolve("home/bins").dataset == "abcd-1234"
    assert "nyc/311" in catalog.entries()


def test_an_explicit_kind_overrides_the_catalog_entry(monkeypatch):
    """pk.load(ref, kind=...) used to raise TypeError on the duplicate keyword."""
    import portalkit as pk

    seen = {}

    def fake_open(url, **kwargs):
        seen.update(url=url, **kwargs)
        raise RuntimeError("stop here")

    monkeypatch.setattr(pk, "open", fake_open)
    with pytest.raises(RuntimeError):
        pk.dataset("nyc/311", kind="ckan")
    assert seen["kind"] == "ckan"


def test_the_catalog_kind_is_used_by_default(monkeypatch):
    import portalkit as pk

    seen = {}

    def fake_open(url, **kwargs):
        seen.update(url=url, **kwargs)
        raise RuntimeError("stop here")

    monkeypatch.setattr(pk, "open", fake_open)
    with pytest.raises(RuntimeError):
        pk.dataset("nyc/311")
    assert seen["kind"] == "socrata"
