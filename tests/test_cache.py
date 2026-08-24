import pandas as pd

from portalkit.cache import Cache, default_dir, key_for


def test_key_depends_on_everything_that_changes_the_answer():
    base = key_for("https://a.test", "abcd", {"where": "x > 1"})
    assert base == key_for("https://a.test/", "abcd", {"where": "x > 1"})
    assert base != key_for("https://a.test", "abcd", {"where": "x > 2"})
    assert base != key_for("https://a.test", "efgh", {"where": "x > 1"})
    assert base != key_for("https://b.test", "abcd", {"where": "x > 1"})


def test_round_trip(tmp_path):
    cache = Cache(tmp_path)
    frame = pd.DataFrame({"a": [1, 2], "b": ["x", "y"]})
    cache.put("k", frame, {"portal": "https://a.test"})
    entry = cache.get("k")
    assert entry is not None
    pd.testing.assert_frame_equal(entry.frame, frame)
    assert entry.meta["portal"] == "https://a.test"
    assert entry.meta["rows"] == 2


def test_miss_returns_none(tmp_path):
    assert Cache(tmp_path).get("nothing") is None


def test_disabled_cache_never_stores(tmp_path):
    cache = Cache(tmp_path, enabled=False)
    cache.put("k", pd.DataFrame({"a": [1]}))
    assert cache.get("k") is None
    assert not (tmp_path / "k.parquet").exists()


def test_max_age_expires_an_entry(tmp_path):
    cache = Cache(tmp_path)
    cache.put("k", pd.DataFrame({"a": [1]}))
    assert cache.get("k", max_age=3600) is not None
    assert cache.get("k", max_age=-1) is None


def test_corrupt_entry_is_a_miss_not_a_crash(tmp_path):
    cache = Cache(tmp_path)
    cache.put("k", pd.DataFrame({"a": [1]}))
    (tmp_path / "k.parquet").write_bytes(b"not parquet")
    assert cache.get("k") is None


def test_clear(tmp_path):
    cache = Cache(tmp_path)
    cache.put("a", pd.DataFrame({"x": [1]}))
    cache.put("b", pd.DataFrame({"x": [1]}))
    assert cache.clear() == 2
    assert cache.get("a") is None


def test_default_dir_follows_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("PORTALKIT_CACHE", str(tmp_path / "here"))
    assert default_dir() == tmp_path / "here"
    monkeypatch.delenv("PORTALKIT_CACHE")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    assert default_dir() == tmp_path / "portalkit"


def test_a_frame_parquet_cannot_express_is_skipped_rather_than_raised(tmp_path):
    # An empty struct column is exactly what an OpenDataSoft record with an
    # empty "properties" object produces, and Arrow refuses to write it.
    cache = Cache(tmp_path)
    frame = pd.DataFrame({"properties": [{}, {}]})
    cache.put("k", frame)
    assert cache.get("k") is None
    assert not list(tmp_path.glob("*.tmp"))
