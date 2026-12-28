"""Offline citation check for docs/troubleshooting.md.

Parses the guide and checks file paths, environment variable names, and
Compose / CLI targets against the repository tree. No network, Docker, or GPU.
"""

from __future__ import annotations

import functools
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC_PATH = ROOT / "docs" / "troubleshooting.md"
ENV_EXAMPLE = ROOT / ".env.example"
COMPOSE_FILE = ROOT / "compose.yaml"
PACKAGE_JSON = ROOT / "frontend" / "package.json"

ENV_VAR = re.compile(r"^[A-Z][A-Z0-9]+(?:_[A-Z0-9]+)+$")
BACKTICK = re.compile(r"`([^`\n]+)`")
PY_MODULE = re.compile(r"\bpython3?\s+-m\s+([a-z_][a-z0-9_]*(?:\.[a-z_][a-z0-9_]*)+)")
NPM_RUN = re.compile(r"\bnpm\s+run\s+([A-Za-z0-9:_-]+)")
UV_SUB = re.compile(r"\buv\s+([a-z][a-z0-9-]*)\b")
PROFILE = re.compile(r"--profile\s+([A-Za-z0-9_-]+)")
DOTENV_KEY = re.compile(r"^(?:#\s*)?([A-Z][A-Z0-9_]*)=")
COMPOSE_SUBCOMMANDS = {
    "build",
    "config",
    "down",
    "exec",
    "logs",
    "ps",
    "pull",
    "start",
    "stop",
    "up",
}
SKIP_DIRS = {
    ".git",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    ".venv-ocr",
    "__pycache__",
    "node_modules",
}
TEXT_SUFFIXES = {
    ".example",
    ".gitignore",
    ".json",
    ".md",
    ".py",
    ".toml",
    ".txt",
    ".version",
    ".yaml",
    ".yml",
}
TEXT_NAMES = {".env.example", ".gitignore", ".python-version", "Dockerfile"}
COMMAND_PREFIXES = ("curl ", "docker compose ", "npm ", "python ", "python3 ", "test ", "uv ")

REQUIRED_PATHS = {
    ".env.example",
    ".python-version",
    "app/run_local.py",
    "app/storage.py",
    "app/worker_lock.py",
    "compose.yaml",
    "data/examples",
    "Dockerfile",
    "docs/api-quickstart.md",
    "docs/compose-deployment.md",
    "docs/local-only-deployment.md",
    "docs/uv-workflow.md",
    "frontend/package.json",
    "pyproject.toml",
    "scripts/generate_demo.py",
    "uv.lock",
}
REQUIRED_MODULES = {
    "app.run_local",
    "scripts.deployment_preflight",
    "scripts.generate_demo",
    "scripts.ocr_probe",
    "scripts.posterctl",
}
M6_ENV = {
    "POSTER_M6_OCR_DET_MODEL_DIR",
    "POSTER_M6_OCR_DEVICE",
    "POSTER_M6_OCR_REC_MODEL_DIR",
}


def guide() -> str:
    return DOC_PATH.read_text(encoding="utf-8")


def backticks(text: str) -> list[str]:
    return [match.group(1).strip() for match in BACKTICK.finditer(text)]


def is_command(token: str) -> bool:
    return token.startswith(COMMAND_PREFIXES)


def is_path(token: str) -> bool:
    if not token or token.startswith(("http://", "https://")):
        return False
    if any(char.isspace() for char in token) or "=" in token or ":" in token:
        return False
    if ".." in Path(token).parts:
        return False
    if "/" in token:
        return True
    candidate = ROOT / token
    return candidate.exists() and candidate.parent == ROOT


def dotenv_keys() -> set[str]:
    keys: set[str] = set()
    for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        match = DOTENV_KEY.match(line.strip())
        if match:
            keys.add(match.group(1))
    return keys


def compose_services() -> set[str]:
    names: set[str] = set()
    in_services = False
    for line in COMPOSE_FILE.read_text(encoding="utf-8").splitlines():
        if line.startswith("services:"):
            in_services = True
            continue
        if not in_services:
            continue
        if line and not line.startswith(" "):
            break
        match = re.match(r"^  ([a-z0-9-]+):\s*$", line)
        if match:
            names.add(match.group(1))
    return names


def compose_profiles() -> set[str]:
    text = COMPOSE_FILE.read_text(encoding="utf-8")
    return set(re.findall(r'profiles:\s*\["([a-z0-9-]+)"\]', text))


def cited_compose_services(text: str) -> set[str]:
    found: set[str] = set()
    for match in re.finditer(r"\bdocker compose\b([^\n]*)", text):
        tail = match.group(1).split("`", 1)[0]
        tokens = tail.split()
        if not tokens or tokens[0] not in COMPOSE_SUBCOMMANDS:
            continue
        index = 1
        while index < len(tokens):
            token = tokens[index]
            if token in {"--file", "--profile", "-f"}:
                index += 2
                continue
            if token.startswith("-"):
                index += 1
                continue
            found.add(token)
            index += 1
    return found


def module_path(module: str) -> Path:
    parts = module.split(".")
    file_path = ROOT.joinpath(*parts).with_suffix(".py")
    package = ROOT.joinpath(*parts, "__init__.py")
    if file_path.is_file():
        return file_path
    if package.is_file():
        return package
    raise AssertionError(module)


@functools.lru_cache(maxsize=1)
def corpus() -> str:
    chunks: list[str] = []
    skipped = {DOC_PATH.resolve(), Path(__file__).resolve()}
    for path in ROOT.rglob("*"):
        if not path.is_file() or any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.resolve() in skipped:
            continue
        if path.suffix.lower() not in TEXT_SUFFIXES and path.name not in TEXT_NAMES:
            continue
        try:
            chunks.append(path.read_text(encoding="utf-8"))
        except UnicodeDecodeError:
            continue
    return "\n".join(chunks)


def test_troubleshooting_citations_exist_offline():
    text = guide()
    quoted = backticks(text)
    outside = corpus()
    assert "不证明 GPU 可用" in text
    assert "不访问网络" in text
    assert "不启动 Docker" in text
    assert "不探测 GPU" in text

    cited_paths = {token for token in quoted if is_path(token)}
    missing_paths = sorted(REQUIRED_PATHS - cited_paths)
    assert not missing_paths, missing_paths
    for token in sorted(cited_paths):
        path = ROOT / token
        assert path.exists(), token
        assert path.resolve().is_relative_to(ROOT.resolve()), token
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "data/posters/" in gitignore
    assert "data/posters/" in text
    assert "data/posters/" not in cited_paths

    cited_env = {token for token in quoted if ENV_VAR.fullmatch(token)}
    example_keys = dotenv_keys()
    missing_example = sorted(example_keys - cited_env)
    assert not missing_example, missing_example
    assert M6_ENV <= cited_env
    assert M6_ENV.isdisjoint(example_keys)
    for name in sorted(cited_env):
        assert name in outside, name

    modules = set(PY_MODULE.findall(text))
    assert REQUIRED_MODULES <= modules
    for module in sorted(modules):
        assert module_path(module).is_file(), module

    package = json.loads(PACKAGE_JSON.read_text(encoding="utf-8"))
    scripts = package["scripts"]
    npm_scripts = set(NPM_RUN.findall(text))
    assert {"build", "dev", "test:canvas"} <= npm_scripts
    assert npm_scripts <= set(scripts)
    assert "npm ci" in text
    assert "npm ci" in outside

    uv_commands = set(UV_SUB.findall(text))
    assert {"lock", "pip", "python", "run", "sync"} <= uv_commands
    for subcommand in sorted(uv_commands):
        assert f"uv {subcommand}" in outside, subcommand

    services = compose_services()
    profiles = compose_profiles()
    assert services <= set(quoted)
    cited_services = cited_compose_services(text)
    assert "poster" in cited_services
    assert cited_services <= services
    cited_profiles = set(PROFILE.findall(text))
    assert cited_profiles == profiles == {"edit", "generate", "vision"}

    for token in quoted:
        if ENV_VAR.fullmatch(token) or is_path(token) or is_command(token):
            continue
        assert token in outside, token


def test_docs_index_links_troubleshooting_once():
    hits: list[str] = []
    for path in ROOT.rglob("*.md"):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        text = path.read_text(encoding="utf-8")
        if "](troubleshooting.md)" in text or "](docs/troubleshooting.md)" in text:
            hits.append(path.relative_to(ROOT).as_posix())
    assert hits == ["docs/README.md"]
    index = (ROOT / "docs" / "README.md").read_text(encoding="utf-8")
    assert index.count("](troubleshooting.md)") == 1
