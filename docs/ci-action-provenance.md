# CI Action reference provenance

Inventory date: 2026-12-07. Frozen integration reference: 04fbb0e0ac42a0b7554a540da1417e7accbf8459.
The four major tags below were resolved using each official upstream Git tag API, then the exact commit API. Each tag pointed directly to a commit and GitHub reported commit verification true. The existing setup-uv pin is retained without claiming a new verification of it.

| Upstream tag | Exact commit |
| --- | --- |
| actions/checkout@v4 | [11d5960a326750d5838078e36cf38b85af677262](https://github.com/actions/checkout/commit/11d5960a326750d5838078e36cf38b85af677262) |
| actions/upload-artifact@v4 | [ea165f8d65b6e75b540449e92b4886f43607fa02](https://github.com/actions/upload-artifact/commit/ea165f8d65b6e75b540449e92b4886f43607fa02) |
| actions/setup-node@v4 | [49933ea5288caeca8642d1e84afbd3f7d6820020](https://github.com/actions/setup-node/commit/49933ea5288caeca8642d1e84afbd3f7d6820020) |
| actions/setup-python@v5 | [a26af69be951a213d495a4c3e4e4022e16d87065](https://github.com/actions/setup-python/commit/a26af69be951a213d495a4c3e4e4022e16d87065) |

27 references are changed; all 33 explicit external step references across 10 workflows now use full commit SHAs. This is a reference integrity measure, not a vulnerability scan, transitive action audit, immutable runner or image guarantee. No major-version upgrade. Review upstream changes and compatibility before refreshing any pin; rerun affected exact-head lanes. GPU/model workflows remain opt-in and must not be executed merely to validate a pin. Base images, OS packages, SBOM and scanner coverage are separate work under #289.

The repository-wide checkout contract also checks both YAML extensions and requires
`persist-credentials: false` at every `actions/checkout` step, including the
manually dispatched real OCR workflow. Checkout uses its token transiently to
fetch the repository; later steps must not inherit checkout's stored credentials.
This policy check does not start any inference workflow.
