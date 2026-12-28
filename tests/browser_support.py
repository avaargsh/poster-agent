"""Local browser executables and disposable runtime paths for opt-in smoke tests."""

from __future__ import annotations

import base64
import os
import shutil
from pathlib import Path

MAC_CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")


def chromium_launch_options() -> dict[str, str]:
    executable = shutil.which("google-chrome") or shutil.which("google-chrome-stable")
    path = Path(executable) if executable else MAC_CHROME
    # Chrome loads frameworks relative to its executable inside the app bundle.
    # Launching a PATH symlink without resolving it breaks that lookup on macOS.
    return {"executable_path": str(path.resolve())} if path.is_file() else {}


def browser_test_environment(directory: str | Path) -> dict[str, str]:
    root = Path(directory).resolve()
    return {
        **os.environ,
        "POSTER_DATA_DIR": str(root / "posters"),
        "POSTER_EXECUTION_DB": str(root / "executions.sqlite3"),
        "POSTER_CHECKPOINT_DB": str(root / "checkpoints.sqlite3"),
    }


def capture_template_preview_bodies(page):
    """Capture the bytes real page fetches use, even if DevTools drops binary bodies."""
    page.add_init_script(
        """(() => {
            const nativeFetch = window.fetch.bind(window);
            window.posterPreviewBodies = new Map();
            window.fetch = async (...args) => {
                const response = await nativeFetch(...args);
                const url = new URL(response.url, location.href);
                const preview = url.pathname.startsWith('/api/design-templates/') ||
                    url.pathname.startsWith('/api/design-candidates/');
                if (response.ok && url.origin === location.origin && preview &&
                    (/\\/(?:brand-)?preview\\.(?:svg|png)$/.test(url.pathname))) {
                    const queue = window.posterPreviewBodies.get(url.href) || [];
                    queue.push(response.clone().blob().catch(() => null));
                    window.posterPreviewBodies.set(url.href, queue);
                }
                return response;
            };
        })();"""
    )


def template_preview_body(page, response):
    """Read the matching real fetch without issuing an extra HTTP request."""
    page.wait_for_function(
        "url => window.posterPreviewBodies.get(url)?.length > 0",
        arg=response.url,
    )
    encoded = page.evaluate(
        """async url => {
            const blob = await window.posterPreviewBodies.get(url).shift();
            if (blob === null) throw new Error('Preview fetch was aborted: ' + url);
            return await new Promise((resolve, reject) => {
                const reader = new FileReader();
                reader.onload = () => resolve(reader.result.split(',', 2)[1]);
                reader.onerror = reject;
                reader.readAsDataURL(blob);
            });
        }""",
        response.url,
    )
    return base64.b64decode(encoded, validate=True)
