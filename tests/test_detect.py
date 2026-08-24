import httpx
import pytest

from portalkit import detect
from portalkit.backends.arcgis import ArcGISPortal
from portalkit.backends.ckan import CKANPortal
from portalkit.backends.opendatasoft import OpenDataSoftPortal
from portalkit.backends.socrata import SocrataPortal
from portalkit.errors import PortalDetectionError


@pytest.fixture(autouse=True)
def _forget():
    detect.forget()
    yield
    detect.forget()


def test_socrata(portal):
    portal.route("/api/catalog/v1", {"results": []})
    assert detect.identify("https://data.test", client=portal.client()) == "socrata"


def test_ckan(portal):
    portal.route("/api/catalog/v1", httpx.Response(404))
    portal.route("/api/3/action/site_read", {"success": True})
    assert detect.identify("https://data.test", client=portal.client()) == "ckan"


def test_opendatasoft(portal):
    portal.route("/api/catalog/v1", httpx.Response(404))
    portal.route("/api/3/action/site_read", httpx.Response(404))
    portal.route("/api/explore/v2.1/catalog/datasets", {"results": []})
    assert detect.identify("https://data.test", client=portal.client()) == "opendatasoft"


def test_arcgis(portal):
    portal.route("/api/catalog/v1", httpx.Response(404))
    portal.route("/api/3/action/site_read", httpx.Response(404))
    portal.route("/api/explore/v2.1/catalog/datasets", httpx.Response(404))
    portal.route("/rest/services/X/FeatureServer/0", {"currentVersion": 10.9, "fields": []})
    url = "https://gis.test/rest/services/X/FeatureServer/0"
    assert detect.identify(url, client=portal.client()) == "arcgis"


def test_nothing_recognisable(portal):
    with pytest.raises(PortalDetectionError, match="does not answer like"):
        detect.identify("https://data.test", client=portal.client())


def test_detection_is_remembered(portal):
    portal.route("/api/catalog/v1", {"results": []})
    client = portal.client()
    detect.identify("https://data.test", client=client)
    before = len(portal.requests)
    detect.identify("https://data.test/", client=client)
    assert len(portal.requests) == before


def test_connect_builds_the_right_backend(portal):
    portal.route("/api/catalog/v1", {"results": []})
    built = detect.connect("https://data.test", client=portal.client())
    assert isinstance(built, SocrataPortal)


def test_an_explicit_kind_skips_the_probe(portal):
    for kind, expected in [
        ("socrata", SocrataPortal),
        ("ckan", CKANPortal),
        ("arcgis", ArcGISPortal),
        ("opendatasoft", OpenDataSoftPortal),
    ]:
        built = detect.connect("https://data.test", kind=kind, client=portal.client())
        assert isinstance(built, expected)
    assert portal.requests == []


def test_an_unknown_kind_is_rejected(portal):
    with pytest.raises(PortalDetectionError, match="unknown portal kind"):
        detect.connect("https://data.test", kind="ckn", client=portal.client())


def test_a_trailing_slash_does_not_change_the_portal_url(portal):
    portal.route("/api/catalog/v1", {"results": []})
    built = detect.connect("https://data.test/", client=portal.client())
    assert built.url == "https://data.test"


def test_a_client_connect_opened_itself_is_closed_when_detection_fails(monkeypatch, portal):
    created = []

    class Recording(detect.Client):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, transport=portal.transport(), **kwargs)
            created.append(self)
            self.closed = False

        def close(self):
            self.closed = True
            super().close()

    monkeypatch.setattr(detect, "Client", Recording)
    with pytest.raises(PortalDetectionError):
        detect.connect("https://data.test")
    assert created and created[0].closed


def test_a_caller_provided_client_is_left_open(portal):
    client = portal.client()
    with pytest.raises(PortalDetectionError):
        detect.connect("https://data.test", client=client)
    assert not client._client.is_closed
