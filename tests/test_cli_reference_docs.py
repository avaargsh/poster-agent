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

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "docs" / "cli-reference.md"
HEADING = re.compile(r"^### `(app\.run_local|scripts\.[a-z][a-z0-9_]*)`\s*$", re.M)
NAMED = re.compile(r"(?<![A-Za-z0-9_])((?:scripts\.[a-z][a-z0-9_]*)|app\.run_local)\b")
LONG_OPTION = re.compile(r"`(--[A-Za-z0-9][A-Za-z0-9-]*)`")


def test_cli_reference_matches_parsers():
    text = REFERENCE.read_text(encoding="utf-8")
    documented = _sections(text)
    missing_scripts = []
    missing_options = []
    for module in _cli_modules():
        if module not in documented:
            missing_scripts.append(module)
            continue
        for option in _long_options(module):
            if not re.search(rf"`{re.escape(option)}`", documented[module]):
                missing_options.append(f"{module} {option}")
    assert missing_scripts == []
    assert missing_options == []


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
    # The option list is what the drift check consumes, so a renamed flag in
    # prose still has to appear as a code span somewhere in that script's section.
    assert LONG_OPTION.search(REFERENCE.read_text(encoding="utf-8"))


def _sections(text: str) -> dict[str, str]:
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
