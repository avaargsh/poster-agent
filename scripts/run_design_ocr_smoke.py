"""Explicit, single-operation smoke against an operator-isolated local backend.

This client never provisions models or starts the server. Results are local
observations, not independent runtime attestation or quality acceptance.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import warnings
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import httpx
from PIL import Image, UnidentifiedImageError

from app.designs.errors import DesignError
from app.designs.models import MAX_ASSET_PIXELS, PAGE_MAX_SIZE
from app.designs.ocr_runs import _decode_observations, _decode_runtime, _validate_runtime_timing
from scripts.design_demo import _programmatic_product_png
from scripts.verify_ocr_evidence_bundle import _canonical, _nonfinite, _unique, verify_bundle

_FLAGS = dict.fromkeys(("runtime_attested", "quality_verified", "release_ready"), False)
_MAX_RESPONSE = 36 * 1024 * 1024
_MAX_APPROVED_PNG_BYTES = 24 * 1024 * 1024
_MAX_PNG_CHUNKS = 4096
_SHA = re.compile(r"[0-9a-f]{64}")


class SmokeError(ValueError):
    """The operator must inspect retained evidence before another operation."""


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise SmokeError(message)


def _sha(value: object) -> bool:
    return isinstance(value, str) and _SHA.fullmatch(value) is not None


def _terminal_png_iend(raw: bytes) -> bool:
    """The first IEND must end the file; do not accept appended PNG payloads."""
    offset = 8
    for _ in range(_MAX_PNG_CHUNKS):
        if len(raw) - offset < 12:
            return False
        length = int.from_bytes(raw[offset : offset + 4], "big")
        kind = raw[offset + 4 : offset + 8]
        end = offset + 12 + length
        if end > len(raw) or kind in (b"acTL", b"fcTL", b"fdAT"):
            return False
        if kind == b"IEND":
            return length == 0 and end == len(raw)
        offset = end
    return False


def _valid_approved_png(raw: bytes) -> bool:
    """Decode and bound the server-supplied raster before an OCR side effect."""
    if not 8 <= len(raw) <= _MAX_APPROVED_PNG_BYTES or not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return False
    if not _terminal_png_iend(raw):
        return False
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(raw)) as image:
                width, height = image.size
                if (
                    image.format != "PNG"
                    or getattr(image, "is_animated", False)
                    or getattr(image, "n_frames", 1) != 1
                    or not 64 <= width <= PAGE_MAX_SIZE
                    or not 64 <= height <= PAGE_MAX_SIZE
                    or width * height > MAX_ASSET_PIXELS
                ):
                    return False
                image.verify()
            # verify() checks container structure; load() also decodes pixels.
            with Image.open(BytesIO(raw)) as image:
                image.load()
    except (
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        UnidentifiedImageError,
        OSError,
        SyntaxError,
        ValueError,
    ):
        return False
    return True


def _json_file(path: Path, data: dict) -> None:
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )


def _request(client, method: str, path: str, expected: int, **kwargs):
    with client.stream(method, path, **kwargs) as response:
        _check(response.status_code == expected, f"unexpected HTTP {response.status_code}")
        data = bytearray()
        for chunk in response.iter_bytes():
            _check(len(data) + len(chunk) <= _MAX_RESPONSE, "response exceeds limit")
            data.extend(chunk)
        return bytes(data), response.headers


def _object(raw: bytes) -> dict:
    result = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_nonfinite)
    _check(isinstance(result, dict), "expected JSON object")
    # Also reject overflowed exponent values and other non-canonical JSON values.
    _canonical(result)
    return result


def _no_authority(data: dict) -> bool:
    return all(data.get(key) is False for key in _FLAGS)


def run_smoke(
    client, output: Path, anchor: Path, approver: str, exporter: str, *, keep_approved: bool = False
) -> dict:
    """Perform one explicit operation, preserving UNKNOWN on ambiguous submission."""
    # Preserve the caller-visible final path until we have rejected symlinks.
    # resolve() alone would turn a dangling symlink into a new writable target.
    _check(not output.is_symlink(), "output directory must not be a symlink")
    _check(not anchor.is_symlink(), "digest path must not be a symlink")
    output, anchor = output.resolve(), anchor.resolve()
    _check(not anchor.is_relative_to(output), "digest path must be outside evidence directory")
    _check(not anchor.exists(), "digest path already exists")
    _check(anchor.parent.is_dir(), "digest parent must be an existing directory")
    _check(
        approver != exporter and all(32 <= len(value) <= 512 for value in (approver, exporter)),
        "separate named reviewer tokens required",
    )
    output.mkdir(mode=0o700, parents=False, exist_ok=False)
    approve = {"Authorization": "Bearer " + approver}
    export = {"Authorization": "Bearer " + exporter}
    stage = "create"
    execution = "NOT_SUBMITTED"
    operation_id = "ocr_" + uuid4().hex
    try:
        raw, _ = _request(
            client,
            "POST",
            "/api/designs",
            201,
            data={"title": "双十一牙刷", "price": "199.90", "cta": "立即抢购"},
            files={"product": ("synthetic.png", _programmatic_product_png(), "image/png")},
        )
        document = _object(raw)["document"]
        doc, revision = document["document_id"], document["revision"]
        _check(
            isinstance(doc, str)
            and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", doc) is not None
            and type(revision) is int
            and revision == 1,
            "unexpected created design identity",
        )
        root = f"/api/designs/{doc}"
        stage = "approve"
        raw, _ = _request(client, "GET", root + "/approval-target", 200)
        target = _object(raw)
        _check(
            type(target.get("revision")) is int
            and target["revision"] == revision
            and _sha(target.get("spec_digest"))
            and _sha(target.get("asset_manifest_digest"))
            and isinstance(target.get("renderer_version"), str)
            and bool(target["renderer_version"].strip()),
            "invalid or changed approval target",
        )
        approval_id = "approval-" + uuid4().hex
        approval = {
            "approval_id": approval_id,
            "expected_revision": revision,
            "spec_digest": target["spec_digest"],
            "asset_manifest_digest": target["asset_manifest_digest"],
        }
        raw, _ = _request(client, "POST", root + "/approvals", 201, json=approval, headers=approve)
        approval_response = _object(raw)
        approval_keys = {
            "document_id",
            "revision",
            "approval_id",
            "spec_digest",
            "asset_manifest_digest",
            "renderer_version",
            "principal_id",
            "policy_digest",
            "replayed",
        }
        _check(
            set(approval_response) == approval_keys,
            "approval response shape mismatch",
        )
        approval_evidence = {
            key: approval_response[key]
            for key in (
                "document_id",
                "revision",
                "approval_id",
                "spec_digest",
                "asset_manifest_digest",
                "renderer_version",
                "principal_id",
                "policy_digest",
                "replayed",
            )
        }
        _check(
            approval_evidence["document_id"] == doc
            and type(approval_evidence["revision"]) is int
            and approval_evidence["revision"] == revision
            and approval_evidence["approval_id"] == approval_id
            and approval_evidence["spec_digest"] == approval["spec_digest"]
            and approval_evidence["asset_manifest_digest"] == approval["asset_manifest_digest"]
            and isinstance(target.get("renderer_version"), str)
            and approval_evidence["renderer_version"] == target["renderer_version"]
            and isinstance(approval_evidence["principal_id"], str)
            and re.fullmatch(r"[a-z][a-z0-9_-]{2,63}", approval_evidence["principal_id"])
            is not None
            and _sha(approval_evidence["policy_digest"])
            and approval_evidence["replayed"] is False,
            "approval identity or policy mismatch",
        )
        _json_file(output / "approval.json", approval_evidence)
        stage = "raster"
        revision_root = f"{root}/revisions/{revision}"
        png, headers = _request(client, "GET", revision_root + "/approved.png", 200, headers=export)
        svg_hash = headers.get("x-approved-svg-sha256")
        png_hash = headers.get("x-raster-png-sha256")
        rasterizer = headers.get("x-design-rasterizer")
        media_type = headers.get("content-type", "").split(";", 1)[0].strip().lower()
        _check(
            media_type == "image/png"
            and _valid_approved_png(png)
            and _sha(svg_hash)
            and _sha(png_hash)
            and hashlib.sha256(png).hexdigest() == png_hash,
            "approved raster content or hash mismatch",
        )
        _check(
            isinstance(rasterizer, str) and 0 < len(rasterizer) <= 256,
            "missing or invalid rasterizer provenance",
        )
        (output / "approved.png").write_bytes(png)
        request = {
            "operation_id": operation_id,
            "svg_sha256": svg_hash,
            "png_sha256": png_hash,
        }
        _json_file(output / "operation-request.json", request)
        _json_file(
            output / "source.json",
            {
                "document_id": doc,
                "revision": revision,
                **approval,
                "rasterizer": rasterizer,
            },
        )
        stage = "submit"
        execution = "UNKNOWN"
        endpoint = revision_root + "/ocr-runs"
        raw, _ = _request(client, "POST", endpoint, 201, json=request, headers=export)
        journal = _object(raw)
        _json_file(output / "journal.json", journal)
        _check(
            journal.get("operation_id") == operation_id
            and journal.get("document_id") == doc
            and type(journal.get("revision")) is int
            and journal.get("revision") == revision
            and journal.get("approval_id") == approval_id
            and journal.get("spec_digest") == approval["spec_digest"]
            and journal.get("asset_manifest_digest") == approval["asset_manifest_digest"]
            and journal.get("renderer_version") == approval_evidence["renderer_version"]
            and journal.get("rasterizer") == rasterizer
            and journal.get("png_sha256") == png_hash
            and journal.get("svg_sha256") == svg_hash
            and journal.get("replayed") is False
            and isinstance(journal.get("principal_id"), str)
            and re.fullmatch(r"[a-z][a-z0-9_-]{2,63}", journal["principal_id"]) is not None
            and journal["principal_id"] != approval_evidence["principal_id"]
            and _no_authority(journal),
            "operation identity, reviewer separation or authority mismatch",
        )
        status = journal.get("status")
        _check(status in ("EXECUTED", "UNKNOWN", "UNAVAILABLE", "FAILED"), "invalid terminal state")
        if status != "EXECUTED":
            execution = status
            raise SmokeError("OCR did not complete")
        _check(
            _sha(journal.get("model_profile_sha256")) and journal.get("reason") is None,
            "invalid executed journal identity",
        )
        observations = _decode_observations(_canonical(journal["observations"]))
        runtime = _decode_runtime(
            _canonical(journal["runtime"]),
            model_profile_sha256=journal["model_profile_sha256"],
            observation_count=len(observations),
        )
        _check(
            _canonical(observations) == _canonical(journal["observations"])
            and _canonical(runtime) == _canonical(journal["runtime"])
            and bool(observations)
            and any(line["bbox"] is not None for line in observations)
            and isinstance(runtime, dict),
            "invalid smoke observations or runtime",
        )
        _validate_runtime_timing(runtime, required=True)
        execution = "EXECUTED"

        # A successful run may be replayed once with the exact same key.
        # No replay is attempted after a lost or non-successful response.
        stage = "replay"
        raw, _ = _request(client, "POST", endpoint, 200, json=request, headers=export)
        replay = _object(raw)
        _check(
            _canonical(replay) == _canonical({**journal, "replayed": True}),
            "idempotent replay mismatch",
        )
        stage = "export"
        raw, _ = _request(
            client, "GET", f"{endpoint}/{operation_id}/evidence-bundle", 200, headers=export
        )
        evidence = _object(raw)
        digest = evidence["bundle_sha256"]
        _check(_sha(digest), "invalid bundle digest")
        _check(
            _canonical(evidence["journal"]) == _canonical(journal),
            "exported journal differs from executed operation",
        )
        bundle_approval = evidence.get("approval")
        _check(
            isinstance(bundle_approval, dict)
            and all(
                bundle_approval.get(key) == approval_evidence[key]
                for key in (
                    "document_id",
                    "revision",
                    "approval_id",
                    "spec_digest",
                    "asset_manifest_digest",
                    "renderer_version",
                    "principal_id",
                    "policy_digest",
                )
            )
            and bundle_approval.get("principal_id") != journal["principal_id"],
            "exported approval attribution differs from approved reviewer",
        )
        evidence_path = output / "evidence.json"
        evidence_path.write_bytes(raw)
        stage = "verify"
        # This is a separately retained *local* digest, not an independent signer.
        verified = verify_bundle(evidence_path, digest)
        _check(
            verified["approval_attribution_consistent"] is True,
            "verified bundle has no approval attribution",
        )
        _check(verified["png_sha256"] == png_hash, "verified raster differs from submitted input")
        if not keep_approved:
            # Invalidate only the synthetic design created by this smoke. An old
            # evidence bundle remains offline-verifiable but must not be exportable
            # again as current. This negative probe never invokes the OCR POST.
            stage = "stale_revision_probe"
            _request(
                client,
                "POST",
                root + "/commands",
                200,
                json={
                    "command_id": "smoke-stale-" + uuid4().hex,
                    "expected_revision": revision,
                    "actor": "user",
                    "operations": [
                        {"op": "set_text", "node_id": "title", "text": "已变更的合成标题"}
                    ],
                },
            )
            raw, _ = _request(
                client, "GET", f"{endpoint}/{operation_id}/evidence-bundle", 409, headers=export
            )
            _check(
                _object(raw)["error"]["code"] == "REVISION_CONFLICT",
                "stale revision was not explicitly rejected",
            )
            _json_file(
                output / "stale-rejection.json", {"http_status": 409, "code": "REVISION_CONFLICT"}
            )
        stage = "retain_digest"
        with os.fdopen(os.open(anchor, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
            stream.write(digest + "\n")
        report = {
            **verified,
            "status": (
                "LOCAL_BASELINE_CONSISTENT_UNATTESTED"
                if keep_approved
                else "LOCAL_SMOKE_CONSISTENT_UNATTESTED"
            ),
            "execution_state": execution,
            "synthetic_asset": True,
            "stale_revision_rejected": not keep_approved,
            "independent_anchor_verified": False,
        }
        _json_file(output / "outcome.json", report)
        return report
    except (ValueError, OSError, KeyError, TypeError, RecursionError, DesignError, httpx.HTTPError):
        _json_file(
            output / "outcome.json",
            {
                "status": "INCOMPLETE",
                "stage": stage,
                "operation_id": operation_id,
                "execution_state": execution,
                **_FLAGS,
            },
        )
        # Never echo server response bodies, HTTP headers or reviewer tokens.
        raise SmokeError(f"smoke incomplete at {stage}; inspect local evidence") from None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-model", action="store_true")
    parser.add_argument("--confirm-isolated-server", action="store_true")
    parser.add_argument(
        "--keep-approved",
        action="store_true",
        help="Retain approved revision for source drift probes; defer stale revision test.",
    )
    parser.add_argument("--origin", default="http://127.0.0.1:8000")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--digest-file", type=Path, required=True)
    parser.add_argument("--timeout", type=int, default=180)
    args = parser.parse_args(argv)
    if not args.run_model or not args.confirm_isolated_server:
        parser.error("explicit model execution and isolated server confirmation required")
    match = re.fullmatch(r"http://127\.0\.0\.1:([0-9]{1,5})", args.origin)
    if match is None or not 1 <= int(match[1]) <= 65535 or not 10 <= args.timeout <= 600:
        parser.error("numeric loopback origin and timeout of 10–600 seconds required")
    try:
        with httpx.Client(
            base_url=args.origin,
            timeout=args.timeout,
            trust_env=False,
            follow_redirects=False,
            transport=httpx.HTTPTransport(retries=0),
        ) as client:
            result = run_smoke(
                client,
                args.output_dir,
                args.digest_file,
                os.environ.get("POSTER_SMOKE_APPROVER_TOKEN", ""),
                os.environ.get("POSTER_SMOKE_EXPORTER_TOKEN", ""),
                keep_approved=args.keep_approved,
            )
    except (SmokeError, OSError):
        parser.exit(
            2, "Smoke incomplete; inspect private evidence; never retry an ambiguous run.\n"
        )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
