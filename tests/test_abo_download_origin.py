"""ABO import must reject unsupported request origins before network access."""

import urllib.request

import pytest

from scripts import import_abo_sample as importer


@pytest.mark.parametrize(
    "url",
    [
        "http://example.invalid/image.jpg",
        "https://example.invalid/image.jpg",
        "file:///not-a-catalog-image",
    ],
)
def test_importer_rejects_non_catalog_origin_before_network(monkeypatch, url):
    def unexpected_network(*args, **kwargs):
        pytest.fail("unsupported origin reached network setup")

    monkeypatch.setattr(urllib.request, "urlopen", unexpected_network)
    monkeypatch.setattr(urllib.request, "build_opener", unexpected_network)
    with pytest.raises(ValueError):
        importer._open(url)
