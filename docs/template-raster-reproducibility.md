# Reproducing the fixed SVG historical raster locally

This diagnostic concerns the legacy CairoSVG benchmark lane, not the native
template compositor, production output, latency or release readiness.

## Verified inputs

- Historical source: `d1893d94cb8cabe69a95ebe6f4410f52345f17fa`,
  using the pinned Python environment and synthetic datasets.
- Hosted six-layout probe: [run 47785747433, artifact 16044982344](https://github.com/avaargsh/poster-agent/actions/runs/47785747433/artifacts/16044982344).
  The probe PNG hashes were cross-checked against the hosted benchmark's
  historical-reference CSV. The SVG input and dimensions matched locally;
  all six decoded RGBA digests differed before the experiment.
- Ubuntu archive build of FreeType `2.14.2+dfsg-1ubuntu0.2` (amd64v3):
  `libfreetype.so.6.20.5`, SHA-256
  `1e3b06a2f9a1288f4f30af4d014a1164b6747168a2d81c99ecebd978a4a33a16`.
- Fontconfig RGB rule: Ubuntu `fontconfig-config` `2.17.1-3ubuntu1`,
  `10-sub-pixel-rgb.conf`, SHA-256
  `e4cfc04f5fc5093d2ba20c40f8709c9dfc099997313d0f96bc8256597a15d057`.
  Enable that rule in a private copy of the Fontconfig configuration instead
  of the local `10-sub-pixel-none.conf`. Compare actual face hashes and
  indexes; matching filenames alone is not sufficient.

## Isolation and result

The verified Ubuntu binaries were extracted to scratch, never installed
system-wide. On the same local machine and clean checkout, replacing Cairo,
FreeType, Fontconfig, Pixman or libpng one at a time did not change the six
outputs with subpixel rendering disabled. Swapping all five did not change
them either. Changing only the subpixel rule changed all six outputs but
matched none of the hosted digests. With RGB enabled, only the FreeType swap
among the five individual swaps matched all six hosted RGBA and PNG digests.
Other mapped libraries were held constant within each experiment; these
results identify a sufficient pair for the tested workload, not a claim
about every font, platform or operating-system setting.

## Apply the override only to the legacy renderer

Import Pillow's `_imagingft` first so its bundled FreeType stays bound
(`features.version("freetype2")` remained `2.14.3` locally). Then load
the verified FreeType shared library into that benchmark subprocess, before
CairoSVG is imported, and point `FONTCONFIG_FILE` at the private RGB
configuration. A global preload before Pillow imports also changes the
native compositor's reported font fingerprint even when the PNGs match.
Do not replace the reference hashes or weaken the verifier to hide that
environment difference.

Using the isolated load order, a fresh run matched the unchanged historical
manifest for all 120 synthetic cases (60 regression, 60 challenge) and all
240 recorded PNG hash fields. The original strict verifier passed, including
the challenge repeat. Loading the same library before Pillow did not pass:
it changed the native font-profile fingerprint despite matching case hashes.

This is a synthetic reproducibility diagnostic only. It does not modify the
stored reference, certify production, or justify a latency claim.

## Offline reproduction command

With the repository's locked Python environment already synchronized
(`--extra raster`), run this from the branch containing the diagnostic.
Use a separate clean worktree at the historical commit, the extracted
verified files above, and a new output directory outside both worktrees.

```sh
uv run --offline --no-sync python -m scripts.reproduce_legacy_raster \
  --reference-worktree /path/to/historical-worktree \
  --freetype /path/to/libfreetype.so.6.20.5 \
  --rgb-rule /path/to/10-sub-pixel-rgb.conf \
  --output-dir /path/to/new-output
```

The Linux command does not download or install anything. It checks input
digests, copies Fontconfig settings to the output, runs both synthetic
cohorts in fresh processes, and writes `verified_summary.json` only after
the unchanged historical verifier passes. The timing measurements are not
an independent performance result.
