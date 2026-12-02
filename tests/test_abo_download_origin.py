"""ABO import must reject unsupported request origins before network access."""

import io
import urllib.error
import urllib.request
import urllib.response
from email.message import Message

import pytest

from scripts import import_abo_sample as importer


@pytest.mark.parametrize(
    "url",
    [
        "http://example.invalid/image.jpg",
        "https://example.invalid/image.jpg",
        "file:///not-a-catalog-image",
        importer.BASE.rstrip("/") + ":8443/image.jpg",
        importer.BASE.rstrip("/") + "@example.invalid/image.jpg",
    ],
)
def test_importer_rejects_non_catalog_origin_before_network(monkeypatch, url):
    def unexpected_network(*args, **kwargs):
        pytest.fail("unsupported origin reached network setup")

    monkeypatch.setattr(urllib.request, "urlopen", unexpected_network)
    monkeypatch.setattr(urllib.request, "build_opener", unexpected_network)
    with pytest.raises(ValueError):
        importer._open(url)


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_catalog_redirect_is_not_followed(monkeypatch, status):
    attempts = []

    class FakeHTTPSHandler(urllib.request.HTTPSHandler):
        def https_open(self, request):
            attempts.append(request.full_url)
            assert len(attempts) == 1
            headers = Message()
            headers["Location"] = "https://example.invalid/image.jpg"
            response = urllib.response.addinfourl(
                io.BytesIO(b""), headers, request.full_url, status
            )
            response.msg = "Redirect"
            return response

    monkeypatch.setattr(urllib.request, "HTTPSHandler", FakeHTTPSHandler)
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {})
    with pytest.raises(urllib.error.HTTPError) as exc:
        importer._open(importer.BASE + "images/original/example.jpg")
    assert exc.value.code == status
    exc.value.close()
    assert attempts == [importer.BASE + "images/original/example.jpg"]


def test_catalog_success_preserves_response_and_timeout(monkeypatch):
    class FakeHTTPSHandler(urllib.request.HTTPSHandler):
        def https_open(self, request):
            assert request.timeout == 45
            assert request.get_header("User-agent") == "poster-agent-abo-smoke-test/1.0"
            response = urllib.response.addinfourl(
                io.BytesIO(b"catalog bytes"), Message(), request.full_url, 200
            )
            response.msg = "OK"
            return response

    monkeypatch.setattr(urllib.request, "HTTPSHandler", FakeHTTPSHandler)
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {})
    with importer._open(importer.BASE + "images/original/example.jpg") as response:
        assert response.read() == b"catalog bytes"
