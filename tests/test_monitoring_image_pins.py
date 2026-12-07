"""Static monitoring image pins; does not start Compose."""

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("file", "service", "repository"),
    [
        ("compose.monitoring.yaml", "prometheus", "prom/prometheus"),
        ("compose.grafana.yaml", "grafana", "grafana/grafana"),
    ],
)
def test_cpu_monitoring_image_default_is_digest_pinned(file, service, repository):
    compose = yaml.safe_load((ROOT / file).read_text())
    image = compose["services"][service]["image"]
    assert re.fullmatch(re.escape(repository) + r":[^@\s]+@sha256:[0-9a-f]{64}", image), (
        file,
        service,
    )
