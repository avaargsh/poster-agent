"""Two real HTTP clients must not silently overwrite one another's V3 edits."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import httpx
from test_design_brand_preview_api import _request
from test_design_brand_preview_api import configured as configured
from test_design_branded_composite import brand_face as brand_face
from test_design_branded_composite import kit as kit
from test_design_branded_composite import profile as profile

from tests.server_support import local_backend


def _race_title_edits(origin, base, title_node_id):
    # Both clients must have read revision 1 before either starts a write.
    ready = Barrier(2, timeout=15)

    def submit(number, text):
        command = {
            "command_id": f"concurrent_title_{number}",
            "expected_revision": 1,
            "actor": "user",
            "operations": [{"op": "set_text", "node_id": title_node_id, "text": text}],
        }
        with httpx.Client(base_url=origin, timeout=20, trust_env=False) as client:
            assert client.get(base).raise_for_status().json()["document"]["revision"] == 1
            ready.wait()
            return command, client.post(base + "/commands", json=command)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(submit, 1, "新品")
        second = pool.submit(submit, 2, "新品 ABC XYZ")
        return [first.result(timeout=40), second.result(timeout=40)]


def test_concurrent_candidate_edits_keep_one_revision_and_restore_exact_png(
    configured, tmp_path, product_bytes
):
    policy, _ = configured
    with local_backend(tmp_path / "service") as client:
        catalog = client.get("/api/design-templates").raise_for_status().json()["templates"]
        brands = client.get("/api/design-templates/brand-preview").raise_for_status().json()
        _, request = _request(client, product_bytes, policy, brands)

        for pin in catalog:
            template_id = pin["template_id"]
            template = f"/api/design-templates/{template_id}"
            body = request | {"version": pin["version"], "digest": pin["digest"]}
            preview = client.post(template + "/brand-preview.png", json=body).raise_for_status()
            saved = client.post(
                template + "/confirm",
                json=body
                | {"expected_preview_sha256": preview.headers["x-preview-candidate-sha256"]},
            ).raise_for_status()
            original = saved.json()["document"]
            title = next(node for node in original["nodes"] if node["role"] == "title")
            base = f"/api/design-candidates/{original['document_id']}"

            outcomes = _race_title_edits(str(client.base_url), base, title["node_id"])
            assert sorted(res.status_code for _, res in outcomes) == [200, 409], (
                template_id,
                [(res.status_code, res.text[:250]) for _, res in outcomes],
            )
            (winner, accepted), (_, rejected) = sorted(
                outcomes, key=lambda result: result[1].status_code
            )
            assert rejected.json()["error"]["code"] == "REVISION_CONFLICT"
            persisted = client.get(base).raise_for_status().json()
            edited = persisted["document"]
            assert edited == accepted.json()["document"]
            assert edited["revision"] == 2 and persisted["release_ready"] is False
            assert edited["facts"] == original["facts"]
            assert edited["brand_policy"] == original["brand_policy"]
            edited_title = next(node for node in edited["nodes"] if node["role"] == "title")
            assert (
                " ".join(line["text"] for line in edited_title["lines"])
                == (winner["operations"][0]["text"])
            )
            assert [node for node in edited["nodes"] if node["role"] != "title"] == [
                node for node in original["nodes"] if node["role"] != "title"
            ]

            replayed = client.post(base + "/commands", json=winner).raise_for_status().json()
            assert replayed == accepted.json() | {"replayed": True}
            history = client.get(base + "/revisions").raise_for_status().json()
            assert [rev["revision"] for rev in history["revisions"]] == [2, 1]
            assert client.get(base + "/revisions/2/preview.png").raise_for_status().content != (
                preview.content
            )
            restored = (
                client.post(
                    base + "/commands",
                    json={
                        "command_id": "restore_after_race",
                        "expected_revision": 2,
                        "actor": "user",
                        "operations": [{"op": "restore_revision", "revision": 1}],
                    },
                )
                .raise_for_status()
                .json()
            )
            assert restored["document"] == original | {"revision": 3}
            assert restored["release_ready"] is False
            png = client.get(base + "/revisions/3/preview.png").raise_for_status()
            assert png.content == preview.content
