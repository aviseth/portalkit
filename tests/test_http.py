import httpx
import pytest

from portalkit.errors import PortalHTTPError
from portalkit.http import Client


def test_returns_json():
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"ok": True}))
    with Client(transport=transport) as client:
        assert client.json("https://example.test/x") == {"ok": True}


def test_retries_a_server_error_then_succeeds():
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) < 3:
            return httpx.Response(503)
        return httpx.Response(200, json={"ok": True})

    client = Client(transport=httpx.MockTransport(handler), sleep=lambda _s: None)
    assert client.json("https://example.test/x") == {"ok": True}
    assert len(calls) == 3


def test_gives_up_after_the_attempt_limit():
    client = Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(503)),
        sleep=lambda _s: None,
        max_attempts=2,
    )
    with pytest.raises(PortalHTTPError):
        client.get("https://example.test/x")


def test_does_not_retry_a_client_error():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(404, text="gone")

    client = Client(transport=httpx.MockTransport(handler), sleep=lambda _s: None)
    with pytest.raises(PortalHTTPError) as error:
        client.get("https://example.test/x")
    assert error.value.status == 404
    assert len(calls) == 1


def test_honours_retry_after():
    slept = []
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "7"})
        return httpx.Response(200, json={})

    client = Client(transport=httpx.MockTransport(handler), sleep=slept.append)
    client.get("https://example.test/x")
    assert slept == [7.0]


def test_retries_a_transport_error():
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            raise httpx.ConnectError("boom", request=request)
        return httpx.Response(200, json={})

    client = Client(transport=httpx.MockTransport(handler), sleep=lambda _s: None)
    client.get("https://example.test/x")
    assert len(calls) == 2


def test_non_json_response_says_so():
    transport = httpx.MockTransport(lambda r: httpx.Response(200, text="<html>nope</html>"))
    with pytest.raises(PortalHTTPError, match="did not return JSON"):
        Client(transport=transport).json("https://example.test/x")


def test_sends_a_user_agent():
    seen = {}

    def handler(request):
        seen.update(request.headers)
        return httpx.Response(200, json={})

    Client(transport=httpx.MockTransport(handler)).get("https://example.test/x")
    assert "portalkit" in seen["user-agent"]


def test_retry_after_accepts_an_http_date():
    from portalkit.http import _retry_after_seconds

    assert _retry_after_seconds("Wed, 21 Oct 2026 07:28:00 GMT") is not None
    assert _retry_after_seconds("12") == 12.0
    assert _retry_after_seconds("not a date") is None
    assert _retry_after_seconds(None) is None
