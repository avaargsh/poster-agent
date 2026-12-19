"""Fail when docs/cli-reference.md drifts from the real command-line parsers.

Imports each argparse entry point and reads the parser object. Does not open
the network, start a GPU job, or load OCR weights. scripts.generate_demo is
not imported: executing that module writes sample images.
"""

from __future__ import annotations

import argparse
import ast
import importlib
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "docs" / "cli-reference.md"
HEADING = re.compile(r"^### `(app\.run_local|scripts\.[a-z][a-z0-9_]*)`\s*$", re.M)
NAMED = re.compile(r"(?<![A-Za-z0-9_])((?:scripts\.[a-z][a-z0-9_]*)|app\.run_local)\b")
OPTION_ROW = re.compile(r"^\|[ \t]*`(--[A-Za-z0-9][A-Za-z0-9-]*)`[ \t]*\|", re.M)


def test_cli_reference_matches_parsers():
    text = REFERENCE.read_text(encoding="utf-8")
    documented = _sections(text)
    missing_scripts = []
    missing_options = []
    stale_options = []
    duplicate_options = []
    for module in _cli_modules():
        if module not in documented:
            missing_scripts.append(module)
            continue
        rows = OPTION_ROW.findall(documented[module])
        actual = _long_options(module)
        declared = set(rows)
        missing_options.extend(f"{module} {flag}" for flag in sorted(actual - declared))
        stale_options.extend(f"{module} {flag}" for flag in sorted(declared - actual))
        # A flag may legitimately appear in different subcommand tables.
        for group in re.split(r"^####[ \t]+", documented[module], flags=re.M):
            group_rows = OPTION_ROW.findall(group)
            duplicate_options.extend(
                f"{module} {flag}" for flag in sorted(set(group_rows)) if group_rows.count(flag) > 1
            )
    assert missing_scripts == [], f"missing CLI sections: {missing_scripts}"
    assert missing_options == [], f"missing option rows: {missing_options}"
    assert stale_options == [], f"stale option rows: {stale_options}"
    assert duplicate_options == [], f"duplicate option rows: {duplicate_options}"


def test_cli_reference_names_only_real_modules():
    text = REFERENCE.read_text(encoding="utf-8")
    missing = []
    for name in sorted(set(NAMED.findall(text))):
        path = _module_path(name)
        if not path.is_file():
            missing.append(name)
    assert missing == []


def test_indexes_link_cli_reference():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    docs_index = (ROOT / "docs" / "README.md").read_text(encoding="utf-8")
    assert "docs/cli-reference.md" in readme
    assert "cli-reference.md" in docs_index
    # The drift check consumes actual option table rows, not prose mentions.
    assert OPTION_ROW.search(REFERENCE.read_text(encoding="utf-8"))


def _without_fenced_examples(text: str) -> str:
    """Ignore top-level Markdown code fences when reading the CLI reference."""
    fence = None
    visible = []
    for line in text.splitlines(keepends=True):
        match = re.fullmatch(r" {0,3}(`{3,}|~{3,})([^\r\n]*)", line.rstrip("\r\n"))
        if fence is not None:
            if match:
                marker, rest = match.groups()
                if marker[0] == fence[0] and len(marker) >= len(fence) and not rest.strip():
                    fence = None
            continue
        if match:
            marker, rest = match.groups()
            if marker[0] == "~" or "`" not in rest:
                fence = marker
                visible.append("\n")
                continue
        visible.append(line)
    return "".join(visible)


def _sections(text: str) -> dict[str, str]:
    text = _without_fenced_examples(text)
    matches = list(HEADING.finditer(text))
    found: dict[str, str] = {}
    for index, match in enumerate(matches):
        name = match.group(1)
        assert name not in found, name
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        found[name] = text[match.end() : end]
    return found


def _cli_modules() -> list[str]:
    names = ["app.run_local"]
    for path in sorted((ROOT / "scripts").glob("*.py")):
        if path.name == "__init__.py":
            continue
        if _is_cli(ast.parse(path.read_text(encoding="utf-8"))):
            names.append(f"scripts.{path.stem}")
    return names


def _is_cli(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "ArgumentParser":
                return True
        if isinstance(node, ast.If) and _is_main_guard(node.test):
            return True
        if _imports_click_or_typer(node):
            return True
    if not isinstance(tree, ast.Module):
        return False
    for node in tree.body:
        if isinstance(node, ast.Try):
            return True
        if isinstance(node, ast.Expr) and not isinstance(node.value, ast.Constant):
            return True
    return False


def _is_main_guard(test: ast.AST) -> bool:
    return (
        isinstance(test, ast.Compare)
        and isinstance(test.left, ast.Name)
        and test.left.id == "__name__"
        and len(test.ops) == 1
        and isinstance(test.ops[0], ast.Eq)
        and len(test.comparators) == 1
        and isinstance(test.comparators[0], ast.Constant)
        and test.comparators[0].value == "__main__"
    )


def _imports_click_or_typer(node: ast.AST) -> bool:
    if isinstance(node, ast.Import):
        return any(alias.name.split(".", 1)[0] in {"click", "typer"} for alias in node.names)
    if isinstance(node, ast.ImportFrom) and node.module:
        return node.module.split(".", 1)[0] in {"click", "typer"}
    return False


def _module_path(module: str) -> Path:
    if module == "app.run_local":
        return ROOT / "app" / "run_local.py"
    stem = module.split(".", 1)[1]
    return ROOT / "scripts" / f"{stem}.py"


def _long_options(module: str) -> set[str]:
    path = _module_path(module)
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    uses_other = any(_imports_click_or_typer(node) for node in ast.walk(tree))
    if "ArgumentParser" not in source:
        if uses_other:
            return _help_long_options(module)
        return set()
    return _parser_long_options(_capture_parser(module))


def _parser_long_options(parser: argparse.ArgumentParser) -> set[str]:
    found: set[str] = set()
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for subparser in action.choices.values():
                found.update(_parser_long_options(subparser))
            continue
        if action.help is argparse.SUPPRESS:
            continue
        for flag in action.option_strings:
            if flag.startswith("--") and flag != "--help":
                found.add(flag)
    return found


def _capture_parser(module: str) -> argparse.ArgumentParser:
    captured: list[argparse.ArgumentParser] = []
    original = argparse.ArgumentParser.parse_args

    def capture(self, args=None, namespace=None):
        captured.append(self)
        raise SystemExit(0)

    argparse.ArgumentParser.parse_args = capture
    try:
        mod = importlib.import_module(module)
        try:
            mod.main()
        except SystemExit:
            pass
    finally:
        argparse.ArgumentParser.parse_args = original
    assert captured, module
    return captured[0]


def _help_long_options(module: str) -> set[str]:
    completed = subprocess.run(
        [sys.executable, "-m", module, "--help"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
        env={**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"},
    )
    assert completed.returncode == 0, completed.stderr
    flags = set(re.findall(r"(?<![A-Za-z0-9-])(--[A-Za-z0-9][A-Za-z0-9-]*)", completed.stdout))
    flags.discard("--help")
    return flags


@pytest.mark.parametrize(
    ("section", "options", "error"),
    [
        ("正文提到 `--port`。", {"--port"}, "missing"),
        ("| `--port` | `8000` | 端口 |\n| `--removed` | 无 | 旧参数 |", {"--port"}, "stale"),
        ("| `--port` | `8000` | 端口 |\n| `--port` | `9000` | 重复 |", {"--port"}, "duplicate"),
    ],
)
def test_cli_option_table_rejects_drift(tmp_path, monkeypatch, section, options, error):
    reference = tmp_path / "cli-reference.md"
    reference.write_text(f"### `app.run_local`\n\n{section}\n", encoding="utf-8")
    module = sys.modules[__name__]
    monkeypatch.setattr(module, "REFERENCE", reference)
    monkeypatch.setattr(module, "_cli_modules", lambda: ["app.run_local"])
    monkeypatch.setattr(module, "_long_options", lambda _: options)
    with pytest.raises(AssertionError, match=error):
        test_cli_reference_matches_parsers()


def test_cli_option_table_accepts_exact_flags_and_prose(tmp_path, monkeypatch):
    reference = tmp_path / "cli-reference.md"
    reference.write_text(
        "### `app.run_local`\n\n使用 `--help` 查看选项。\n\n"
        "| `--port` | `8000` | 端口 |\n| `--host` | `127.0.0.1` | 主机 |\n",
        encoding="utf-8",
    )
    module = sys.modules[__name__]
    monkeypatch.setattr(module, "REFERENCE", reference)
    monkeypatch.setattr(module, "_cli_modules", lambda: ["app.run_local"])
    monkeypatch.setattr(module, "_long_options", lambda _: {"--host", "--port"})
    test_cli_reference_matches_parsers()


def test_cli_option_table_accepts_shared_subcommand_flags(tmp_path, monkeypatch):
    reference = tmp_path / "cli-reference.md"
    reference.write_text(
        "### `scripts.local_model_candidate`\n\n"
        "#### `edit`\n| `--apply` | `false` | 执行 |\n"
        "#### `critique`\n| `--apply` | `false` | 执行 |\n",
        encoding="utf-8",
    )
    module = sys.modules[__name__]
    monkeypatch.setattr(module, "REFERENCE", reference)
    monkeypatch.setattr(module, "_cli_modules", lambda: ["scripts.local_model_candidate"])
    monkeypatch.setattr(module, "_long_options", lambda _: {"--apply"})
    test_cli_reference_matches_parsers()


def _assert_subcommand_options(section: str, parser: argparse.ArgumentParser) -> None:
    commands = {}
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            commands.update(action.choices)
    headings = list(re.finditer(r"^####[ \t]+`([a-z][a-z0-9_-]*)`[ \t]*$", section, re.M))
    names = [heading.group(1) for heading in headings]
    assert len(names) == len(set(names)), "duplicate subcommand heading"
    assert set(names) == set(commands), "subcommand headings differ from parser"
    root = section[: headings[0].start()] if headings else section
    root_flags = {
        flag
        for action in parser._actions
        if action.help is not argparse.SUPPRESS
        for flag in action.option_strings
        if flag.startswith("--") and flag != "--help"
    }
    assert set(OPTION_ROW.findall(root)) == root_flags, "root option rows differ from parser"
    for index, heading in enumerate(headings):
        end = headings[index + 1].start() if index + 1 < len(headings) else len(section)
        name = heading.group(1)
        declared = set(OPTION_ROW.findall(section[heading.end() : end]))
        actual = _parser_long_options(commands[name])
        assert declared == actual, (
            f"subcommand {name}: missing {sorted(actual - declared)}, "
            f"stale {sorted(declared - actual)}"
        )


@pytest.mark.parametrize(
    "module",
    [
        "scripts.local_model_candidate",
        "scripts.data_backup",
        "scripts.summarize_template_edit_study",
    ],
)
def test_cli_reference_matches_subcommand_options(module):
    section = _sections(REFERENCE.read_text(encoding="utf-8"))[module]
    _assert_subcommand_options(section, _capture_parser(module))


def _subcommand_fixture():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    edit = commands.add_parser("edit")
    edit.add_argument("--prompt")
    edit.add_argument("--apply", action="store_true")
    critique = commands.add_parser("critique")
    critique.add_argument("--apply", action="store_true")
    return parser


@pytest.mark.parametrize(
    "section",
    [
        "#### `edit`\n| `--apply` | x |\n#### `critique`\n| `--apply` | x |\n| `--prompt` | x |\n",
        "#### `edit`\n| `--prompt` | x |\n| `--apply` | x |\n",
        "#### `edit`\n| `--prompt` | x |\n| `--apply` | x |\n#### `edit`\n| `--apply` | x |\n",
        "| `--prompt` | x |\n#### `edit`\n| `--apply` | x |\n#### `critique`\n| `--apply` | x |\n",
    ],
)
def test_subcommand_option_scope_rejects_drift(section):
    with pytest.raises(AssertionError, match="subcommand|root"):
        _assert_subcommand_options(section, _subcommand_fixture())


def test_subcommand_option_scope_accepts_shared_flag():
    _assert_subcommand_options(
        "#### `edit`\n| `--prompt` | x |\n| `--apply` | x |\n#### `critique`\n| `--apply` | x |\n",
        _subcommand_fixture(),
    )


@pytest.mark.parametrize("fence", ["```", "~~~~", "  ````"])
def test_cli_sections_ignore_fenced_examples(fence):
    text = (
        "### `app.run_local`\n\n"
        f"{fence}markdown\n"
        "| `--fake` | x |\n"
        "### `scripts.fake`\n"
        f"{fence}\n\n"
        "| `--port` | 8000 |\n"
    )
    sections = _sections(text)
    assert set(sections) == {"app.run_local"}
    assert OPTION_ROW.findall(sections["app.run_local"]) == ["--port"]


def test_cli_sections_ignore_unclosed_fence_and_shorter_nested_marker():
    text = "### `app.run_local`\n\n| `--port` | x |\n````markdown\n```\n| `--fake` | x |\n"
    sections = _sections(text)
    assert OPTION_ROW.findall(sections["app.run_local"]) == ["--port"]
