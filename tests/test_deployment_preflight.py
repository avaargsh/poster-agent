"""GPU allocation preflight without a Docker daemon."""

import pytest

from scripts.deployment_preflight import PreflightError, resolve_allocations


def service(device):
    return {
        "deploy": {
            "resources": {
                "reservations": {
                    "devices": [
                        {"driver": "nvidia", "device_ids": [device], "capabilities": ["gpu"]}
                    ]
                }
            }
        }
    }


def test_gpu_index_and_uuid_resolve_to_same_device():
    with pytest.raises(PreflightError, match="GPU collision"):
        resolve_allocations(
            {"image-generation": service("0"), "image-edit": service("GPU-abc")},
            {"0": "GPU-abc", "GPU-abc": "GPU-abc"},
        )


def test_missing_gpu_fails_closed():
    with pytest.raises(PreflightError, match="unavailable"):
        resolve_allocations({"vision": service("2")}, {"0": "GPU-abc"})


def test_distinct_gpu_assignments():
    assert resolve_allocations(
        {"image-generation": service("0"), "vision": service("1")},
        {"0": "GPU-abc", "1": "GPU-def"},
    ) == {"image-generation": "GPU-abc", "vision": "GPU-def"}
