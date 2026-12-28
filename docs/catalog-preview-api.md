# Local template preview API

The Canvas template picker uses these read-only endpoints for the default SVG
preview. They do not persist a DesignDocument. The explicitly saved V3 brand
candidate uses a separate local flow described in [Brand Kit](design-brand-kit-v1.md).
Both are subject to the app's local-only network policy.

1. `GET /api/design-templates` returns the six server-defined templates. Each
   entry includes `template_id`, `version`, `digest`, `width`, `height`, and
   the server-owned `slots` (ID, role, kind, required flag, and rectangle).
   The catalog has `preview_only: true`; this metadata is not a submitted
   layout or permission to persist a document.
2. `POST /api/design-templates/{template_id}/preview.svg` with
   `Content-Type: application/json`. Pass the exact `version` and `digest`,
   `title`, `price` as a CNY decimal string (such as `"199.90"`), optional
   `cta`, and `product_base64` as standard Base64 (without a data URI prefix).
   The compressed PNG/JPEG/WebP upload limit is 8 MiB. Uploaded geometry,
   saved asset references, and freeform SVG are not accepted. Requests
   must be UTF-8 JSON; duplicate keys, unknown fields and non-JSON constants
   are rejected rather than silently choosing the last value.
3. Success returns `image/svg+xml` with `X-Preview-Svg-Sha256` and
   `X-Template-Sha256`, `X-Template-Preview-Only: true`,
   `X-Design-Release-Ready: false`, sandbox policy, and no cache. For preview UI use an
   image backed by the response Blob; don't inject the response into inline
   HTML. Revoke the object URL when replaced. If a pin is stale (409), reload
   the catalog and let the user choose again; do not silently substitute.

The endpoint does not create an asset, saved document, approval, or export.
A transient preview does not grant any release authority. The preview's
current font-size heuristic is not a verified font coverage or fit claim.

An HTTP smoke client:

```python
import base64, json
from pathlib import Path
from urllib.request import Request, urlopen

root = "http://127.0.0.1:8000/api/design-templates"
with urlopen(root) as response:
    template = json.load(response)["templates"][0]
payload = {
    "version": template["version"],
    "digest": template["digest"],
    "title": "智能声波电动牙刷",
    "price": "199.90",
    "cta": "立即预订",
    "product_base64": base64.b64encode(Path("product.png").read_bytes()).decode("ascii"),
}
request = Request(
    f"{root}/{template['template_id']}/preview.svg",
    data=json.dumps(payload).encode(),
    headers={"Content-Type": "application/json"},
)
with urlopen(request) as response:
    Path("preview.svg").write_bytes(response.read())
```
