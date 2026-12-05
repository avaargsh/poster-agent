"""Locks the documented CPU Compose quick start without Docker or network access."""

from __future__ import annotations

import ast
import re
import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
LOOPBACK = "127.0.0.1"
PORT = "8000"
HEALTH_URL = f"http://{LOOPBACK}:{PORT}/health"
LAUNCHER = 'CMD ["python", "-m", "app.run_local", "--port", "8000"]'
CPU_COMMANDS = (
    "docker compose config --quiet",
    "docker compose up -d --build poster",
    "docker compose ps",
    "docker compose down",
)


def markdown_section(text: str, heading: str) -> str:
    marker = f"## {heading}\n"
    start = text.index(marker)
    rest = text[start + len(marker) :]
    next_heading = re.search(r"^## ", rest, re.M)
    return rest[: next_heading.start()] if next_heading else rest


def documented_health_body(version: str) -> str:
    return '{"ok":true,"version":"' + version + '"}'


def test_poster_service_listens_on_loopback_without_published_ports():
    compose = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
    services = compose["services"]
    poster = services["poster"]

    assert [name for name, service in services.items() if "profiles" not in service] == ["poster"]
    assert "profiles" not in poster
    assert poster["network_mode"] == "host"
    assert "ports" not in poster
    assert poster.get("privileged") in (None, False)
    assert poster["build"]["context"] == "."
    assert poster["build"]["target"] == "${POSTER_BUILD_TARGET:-default}"
    assert [item.split(":", 1)[0] for item in poster["volumes"]] == ["poster-data", "ocr-cache"]

    healthcheck = " ".join(poster["healthcheck"]["test"])
    assert HEALTH_URL in healthcheck
    assert "0.0.0.0" not in healthcheck

    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert [line for line in dockerfile.splitlines() if line.startswith("CMD ")] == [LAUNCHER]
    assert dockerfile.rstrip().endswith("FROM base AS default")
    assert host_argument_default(ROOT / "app" / "run_local.py") == LOOPBACK


def test_readme_and_compose_manual_share_the_cpu_quick_start():
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "version"
    ]
    health_body = documented_health_body(version)
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    manual = (ROOT / "docs" / "compose-deployment.md").read_text(encoding="utf-8")
    blurb = readme[readme.index("**Linux Docker Compose") : readme.index("**目录技术评测")]
    cpu = markdown_section(manual, "CPU 快速启动")

    for snippet in (
        *CPU_COMMANDS,
        f"curl -fsS {HEALTH_URL}",
        health_body,
        "python -m app.run_local --port 8000",
        "/docs",
        "/canvas",
    ):
        assert snippet in blurb
        assert snippet in cpu
    assert blurb.index("docker compose config --quiet") < blurb.index(
        "docker compose up -d --build poster"
    )
    assert blurb.index("curl -fsS") < blurb.index("docker compose down")
    assert re.findall(r"^docker compose(?: .*)?$", cpu, re.M) == list(CPU_COMMANDS)
    for text in (blurb, cpu):
        assert "docker compose down -v" not in text
        assert "docker compose down --volumes" not in text
        assert "-v" in text and "--volumes" in text
    assert "poster-data" in cpu and "ocr-cache" in cpu
    assert "network_mode: host" in cpu
    assert "`ports`" in cpu


def host_argument_default(path: Path) -> str:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr != "add_argument":
            continue
        if not node.args or not isinstance(node.args[0], ast.Constant):
            continue
        if node.args[0].value != "--host":
            continue
        for keyword in node.keywords:
            if keyword.arg == "default" and isinstance(keyword.value, ast.Constant):
                return keyword.value.value
    raise AssertionError(f"{path} does not define a --host default")
