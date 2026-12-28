"""Offline checks for relative links and heading anchors in tracked Markdown.

External URLs (any ``scheme:`` target, or a protocol-relative ``//`` target)
are ignored and never fetched. Links inside fenced code blocks and inline code
spans are ignored. ``docs/archive`` is included because ``docs/README.md`` still
sends readers there.

Run: uv run pytest tests/test_markdown_links.py
"""

from __future__ import annotations

import posixpath
import re
import subprocess
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

# Dependency installs, virtualenvs, and generated trees. A tracked Markdown file
# in one of these directories is not a documentation source. `.github` is not
# listed, so pull-request templates are checked. `docs/archive` is not listed
# either; see ARCHIVE_LINK_ALLOWLIST.
SKIP_DIR_NAMES = frozenset(
    {
        ".git",
        ".pytest_cache",
        ".ruff_cache",
        ".venv",
        ".venv-ocr",
        ".vite",
        "__pycache__",
        "build",
        "dist",
        "htmlcov",
        "node_modules",
    }
)

# Repo-relative paths using forward slashes. docs/archive is checked with every
# other tracked Markdown file: docs/README.md still links to it, so a rename
# there can strand a new reader. Add one path only when that file is a
# historical snapshot whose links intentionally name removed drafts, and say so
# in the comment. Do not add a path to hide a typo.
_ARCHIVE_LINK_ALLOWLIST_ENTRIES: tuple[str, ...] = (
    # "docs/archive/example.md",  # links name drafts removed in YYYY-MM; kept as a snapshot
)
ARCHIVE_LINK_ALLOWLIST = frozenset(_ARCHIVE_LINK_ALLOWLIST_ENTRIES)

FENCE_RE = re.compile(r"^ {0,3}(?P<marker>`{3,}|~{3,})")
INLINE_LINK_RE = re.compile(
    r"!?(?P<open>\[)(?P<text>[^\]]*)\]"
    r"\(\s*(?P<dest><[^>]*>|[^)\s]+)"
    r"(?:\s+(?:\"[^\"]*\"|'[^']*'|\([^)]*\)))?\s*\)"
)
REF_DEF_RE = re.compile(r"^ {0,3}\[(?P<label>[^\]]+)\]:\s*(?P<dest><[^>]*>|\S+)")
HEADING_RE = re.compile(r"^ {0,3}#{1,6}\s+(.*?)\s*#*\s*$")
A_TAG_RE = re.compile(r"<a\b[^>]*>", re.IGNORECASE)
ATTR_RE = re.compile(
    r"""\b(?:id|name)\s*=\s*(?:"([^"]*)"|'([^']*)')""",
    re.IGNORECASE,
)
HEADING_LINK_RE = re.compile(r"!\[([^\]]*)\]\([^)]*\)|\[([^\]]*)\]\([^)]*\)")
HTML_TAG_RE = re.compile(r"<[^>]+>")
SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")


@dataclass(frozen=True)
class MarkdownLink:
    line: int
    text: str
    target: str


@dataclass(frozen=True)
class LinkScan:
    problems: list[str]
    links: int
    relative_links: int


def skipped_markdown_path(rel: str) -> bool:
    return any(part in SKIP_DIR_NAMES for part in PurePosixPath(rel).parts)


def tracked_markdown_files(root: Path) -> list[str]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z", "--cached"],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AssertionError(f"git ls-files failed: {exc}") from exc
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip()
        raise AssertionError(f"git ls-files failed: {detail}")
    files: list[str] = []
    for raw in proc.stdout.split(b"\x00"):
        if not raw:
            continue
        rel = raw.decode("utf-8", "surrogateescape")
        if not rel.lower().endswith(".md") or skipped_markdown_path(rel):
            continue
        files.append(rel)
    files.sort()
    return files


def _escaped(line: str, index: int) -> bool:
    slashes = 0
    cursor = index - 1
    while cursor >= 0 and line[cursor] == "\\":
        slashes += 1
        cursor -= 1
    return slashes % 2 == 1


def _code_span_ranges(line: str) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    index = 0
    length = len(line)
    while index < length:
        if line[index] != "`":
            index += 1
            continue
        end_run = index
        while end_run < length and line[end_run] == "`":
            end_run += 1
        run = end_run - index
        cursor = end_run
        close = -1
        while cursor < length:
            if line[cursor] != "`":
                cursor += 1
                continue
            marker_end = cursor
            while marker_end < length and line[marker_end] == "`":
                marker_end += 1
            if marker_end - cursor == run:
                close = marker_end
                break
            cursor = marker_end
        if close < 0:
            index = end_run
            continue
        ranges.append((index, close))
        index = close
    return ranges


def _mask_code_spans(line: str) -> str:
    chars = list(line)
    for start, end in _code_span_ranges(line):
        for index in range(start, end):
            chars[index] = " "
    return "".join(chars)


def _inside(index: int, ranges: list[tuple[int, int]]) -> bool:
    return any(start <= index < end for start, end in ranges)


def _clean_destination(dest: str) -> str:
    if dest.startswith("<") and dest.endswith(">"):
        return dest[1:-1]
    return dest


def _prose_lines(doc: str):
    fence = ""
    for number, line in enumerate(doc.split("\n"), start=1):
        if line.endswith("\r"):
            line = line[:-1]
        match = FENCE_RE.match(line)
        if match:
            marker = match.group("marker")
            if fence == "":
                fence = marker
                continue
            rest_at = line.find(marker)
            rest = line[rest_at + len(marker) :]
            if marker[0] == fence[0] and len(marker) >= len(fence) and rest.strip() == "":
                fence = ""
                continue
        if fence:
            continue
        yield number, line


def extract_links(doc: str) -> list[MarkdownLink]:
    links: list[MarkdownLink] = []
    for number, line in _prose_lines(doc):
        ref = REF_DEF_RE.match(line)
        if ref and not ref.group("label").startswith("^"):
            links.append(
                MarkdownLink(
                    number,
                    ref.group("label"),
                    _clean_destination(ref.group("dest")),
                )
            )
        ranges = _code_span_ranges(line)
        for match in INLINE_LINK_RE.finditer(line):
            open_at = match.start("open")
            if _escaped(line, open_at) or _inside(open_at, ranges):
                continue
            links.append(
                MarkdownLink(
                    number,
                    match.group("text"),
                    _clean_destination(match.group("dest")),
                )
            )
    return links


def _is_slug_char(char: str) -> bool:
    category = unicodedata.category(char)
    return category.startswith(("L", "M")) or category == "Nd"


def slugify(heading: str) -> str:
    """GitHub-style heading slug: lowercase, drop punctuation, keep CJK."""

    def _link_text(match: re.Match[str]) -> str:
        image_alt = match.group(1)
        return image_alt if image_alt is not None else (match.group(2) or "")

    heading = HEADING_LINK_RE.sub(_link_text, heading)
    heading = HTML_TAG_RE.sub("", heading).strip()
    pieces: list[str] = []
    for char in heading.lower():
        if char == " ":
            pieces.append("-")
        elif char in "-_" or _is_slug_char(char):
            pieces.append(char)
    return "".join(pieces)


def _assign_slug(slug: str, occurrences: dict[str, int]) -> str:
    original = slug
    while slug in occurrences:
        occurrences[original] += 1
        slug = f"{original}-{occurrences[original]}"
    occurrences[slug] = 0
    return slug


def heading_anchors(doc: str) -> set[str]:
    anchors: set[str] = set()
    occurrences: dict[str, int] = {}
    for _, line in _prose_lines(doc):
        for tag in A_TAG_RE.finditer(_mask_code_spans(line)):
            for attr in ATTR_RE.finditer(tag.group(0)):
                value = attr.group(1) if attr.group(1) is not None else attr.group(2)
                if value is not None:
                    anchors.add(value)
        match = HEADING_RE.match(line)
        if match:
            anchors.add(_assign_slug(slugify(match.group(1)), occurrences))
    return anchors


def _ignored_target(target: str) -> bool:
    return target.startswith("//") or SCHEME_RE.match(target) is not None


def _contained(root: Path, candidate: Path) -> bool:
    try:
        candidate.relative_to(root.resolve())
    except ValueError:
        return False
    return True


def check_link(
    root: Path,
    source: str,
    target: str,
    anchors_for: Callable[[str], set[str]],
) -> str:
    if _ignored_target(target):
        return ""
    path_part, sep, fragment = target.partition("#")
    fragment = unquote(fragment)
    if path_part == "":
        if sep == "" or fragment == "" or fragment in anchors_for(source):
            return ""
        return f"no heading or anchor {fragment!r} in this file"
    if "?" in path_part:
        path_part = path_part.split("?", 1)[0]
    path_part = unquote(path_part)
    if path_part.startswith("/"):
        resolved = posixpath.normpath(path_part.lstrip("/"))
    else:
        base = posixpath.dirname(source)
        resolved = posixpath.normpath(posixpath.join(base, path_part))
    if resolved == ".." or resolved.startswith(("../", "/")):
        return "resolves outside the repository"
    candidate = (root / resolved).resolve()
    if not _contained(root, candidate):
        return "resolves outside the repository"
    if not candidate.exists():
        return f"target {resolved} does not exist"
    if fragment and candidate.is_file() and resolved.lower().endswith(".md"):
        if fragment not in anchors_for(resolved):
            return f"no heading or anchor {fragment!r} in {resolved}"
    return ""


def collect_link_problems(
    root: Path,
    files: list[str],
    allowlist: frozenset[str] = frozenset(),
) -> LinkScan:
    problems: list[str] = []
    links = 0
    relative_links = 0
    cache: dict[str, set[str]] = {}
    exempt = set(allowlist)

    def anchors_for(rel: str) -> set[str]:
        if rel not in cache:
            try:
                text = (root / rel).read_text(encoding="utf-8-sig")
            except (OSError, UnicodeError) as exc:
                raise OSError(f"{rel}: {exc}") from exc
            cache[rel] = heading_anchors(text)
        return cache[rel]

    for rel in files:
        if rel in exempt:
            continue
        try:
            text = (root / rel).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError) as exc:
            problems.append(f"{rel}:1: [](): cannot read file ({exc})")
            continue
        cache[rel] = heading_anchors(text)
        for link in extract_links(text):
            links += 1
            if not _ignored_target(link.target):
                relative_links += 1
            try:
                reason = check_link(root, rel, link.target, anchors_for)
            except OSError as exc:
                reason = f"cannot read target ({exc})"
            if reason:
                problems.append(f"{rel}:{link.line}: [{link.text}]({link.target}): {reason}")
    return LinkScan(problems, links, relative_links)


def test_extract_links_skips_code_and_keeps_line_numbers():
    doc = "\n".join(
        [
            'See [guide](docs/a.md) and ![img](img/x.png "title").',
            "Inline `[not](a-link.md)` code and [ok](<b c.md>).",
            "```bash",
            "echo [nope](inside-fence.md)",
            "# not a heading",
            "```",
            "~~~~",
            "```",
            "[still](fenced.md)",
            "~~~~",
            "[ref]: ../other.md#part",
            "[web](https://example.com/x.md) [top](#intro)",
        ]
    )
    got = [(link.line, link.text, link.target) for link in extract_links(doc)]
    assert got == [
        (1, "guide", "docs/a.md"),
        (1, "img", "img/x.png"),
        (2, "ok", "b c.md"),
        (11, "ref", "../other.md#part"),
        (12, "web", "https://example.com/x.md"),
        (12, "top", "#intro"),
    ]


def test_code_formatted_link_text_keeps_the_target():
    links = extract_links("See [`LICENSE`](LICENSE).")
    assert len(links) == 1
    assert links[0].target == "LICENSE"
    assert "LICENSE" in links[0].text


def test_footnotes_are_not_reference_definitions():
    links = extract_links("[^1]: see [guide](docs/a.md)\n")
    assert [(link.text, link.target) for link in links] == [("guide", "docs/a.md")]


def test_escaped_brackets_are_not_links():
    links = extract_links(r"use \[not](a-link.md) and [yes](b.md)")
    assert [link.target for link in links] == ["b.md"]


def test_reference_definition_strips_angle_brackets_and_title():
    links = extract_links('[guide]: <docs/a b.md> "title"\n')
    assert [(link.text, link.target) for link in links] == [("guide", "docs/a b.md")]


def test_heading_anchors_follow_github_slugs():
    doc = "\n".join(
        [
            "# Compute Control Panel",
            "## Current status (2026-11-24)",
            "### Apply the database migrations",
            "## `make demo` & [Docker](docs/x.md) ##",
            "## 本地 Demo 快速开始",
            "## Repeat",
            "## Repeat",
            "```",
            "## Fenced",
            "```",
            '<a id="custom-anchor"></a>',
            "<a name='legacy-name'></a>",
            '## Title <a id="in-heading"></a>',
            '`<a id="hidden"></a>`',
        ]
    )
    anchors = heading_anchors(doc)
    expected = {
        "compute-control-panel",
        "current-status-2026-11-24",
        "apply-the-database-migrations",
        "make-demo--docker",
        "本地-demo-快速开始",
        "repeat",
        "repeat-1",
        "custom-anchor",
        "legacy-name",
        "title",
        "in-heading",
    }
    assert expected <= anchors
    assert "fenced" not in anchors
    assert "hidden" not in anchors


def test_slugify_strips_punctuation_and_keeps_cjk_digits_and_underscores():
    assert slugify("What's new?") == "whats-new"
    assert slugify("foo_bar") == "foo_bar"
    assert slugify("a  b") == "a--b"
    assert slugify("前提（Prerequisites）") == "前提prerequisites"
    assert slugify("1080×1350") == "10801350"
    assert slugify("本地 Demo 快速开始") == "本地-demo-快速开始"


def test_repeated_headings_skip_existing_suffixes():
    anchors = heading_anchors("\n".join(["## foo", "## foo-1", "## foo", "## foo"]))
    assert anchors == {"foo", "foo-1", "foo-2", "foo-3"}


def test_check_link_reports_broken_targets(tmp_path: Path):
    def write(rel: str, body: str) -> None:
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")

    write("README.md", "# Title\n## Local checks\n")
    write("docs/guide.md", "# Guide\n")
    write("docs/product/QUICK.md", "# Quick\n")
    write("docs/my file.md", "# Anchor\n")
    write("docs/notes.md", "# Anchor\n")
    write("docs/pic.png", "not really a png")
    cache: dict[str, set[str]] = {}

    def anchors_for(rel: str) -> set[str]:
        if rel not in cache:
            cache[rel] = heading_anchors((tmp_path / rel).read_text(encoding="utf-8"))
        return cache[rel]

    cases = [
        ("docs/guide.md", "../README.md#local-checks", ""),
        ("docs/guide.md", "../README.md", ""),
        ("docs/guide.md", "/README.md#title", ""),
        ("docs/guide.md", "#guide", ""),
        ("docs/guide.md", "product/", ""),
        ("docs/guide.md", "https://example.com/missing.md", ""),
        ("docs/guide.md", "mailto:someone@example.com", ""),
        ("docs/guide.md", "//cdn.example.com/a.md", ""),
        ("docs/guide.md", "my%20file.md#anchor", ""),
        ("docs/guide.md", "notes.md?plain=1#anchor", ""),
        ("docs/guide.md", "pic.png#nope", ""),
        ("docs/guide.md", "../README.md#missing", "no heading or anchor 'missing' in README.md"),
        ("docs/guide.md", "#missing", "no heading or anchor 'missing' in this file"),
        ("docs/guide.md", "missing.md", "target docs/missing.md does not exist"),
        ("docs/guide.md", "my+file.md", "target docs/my+file.md does not exist"),
        ("docs/guide.md", "../../outside.md", "resolves outside the repository"),
    ]
    for source, target, expect in cases:
        got = check_link(tmp_path, source, target, anchors_for)
        if expect:
            assert expect in got, (source, target, got)
        else:
            assert got == "", (source, target, got)


def test_problems_are_collected_together(tmp_path: Path):
    guide = tmp_path / "docs"
    guide.mkdir()
    (guide / "guide.md").write_text(
        "# Guide\n\n[missing](missing.md) and [bad](#nope).\n",
        encoding="utf-8",
    )
    scan = collect_link_problems(tmp_path, ["docs/guide.md"])
    assert scan.links == 2
    assert scan.relative_links == 2
    assert len(scan.problems) == 2
    assert scan.problems[0] == (
        "docs/guide.md:3: [missing](missing.md): target docs/missing.md does not exist"
    )
    assert scan.problems[1] == (
        "docs/guide.md:3: [bad](#nope): no heading or anchor 'nope' in this file"
    )


def test_allowlist_skips_only_the_named_file(tmp_path: Path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "old.md").write_text("[gone](gone.md)\n", encoding="utf-8")
    (docs / "new.md").write_text("[also](gone.md)\n", encoding="utf-8")
    scan = collect_link_problems(
        tmp_path,
        ["docs/old.md", "docs/new.md"],
        frozenset({"docs/old.md"}),
    )
    assert scan.links == 1
    assert len(scan.problems) == 1
    assert scan.problems[0].startswith("docs/new.md:1:")
    assert "[also](gone.md)" in scan.problems[0]


def test_schemes_are_not_fetched(tmp_path: Path):
    (tmp_path / "README.md").write_text(
        "\n".join(
            [
                "[web](https://example.com/missing.md)",
                "[mail](mailto:a@example.com)",
                "[proto](//cdn.example.com/a.md)",
            ]
        ),
        encoding="utf-8",
    )
    scan = collect_link_problems(tmp_path, ["README.md"])
    assert scan.problems == []
    assert scan.links == 3
    assert scan.relative_links == 0


def test_symlink_target_outside_repository(tmp_path: Path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.md").write_text("# Secret\n", encoding="utf-8")
    root = tmp_path / "repo"
    docs = root / "docs"
    docs.mkdir(parents=True)
    (docs / "link.md").write_text("[x](escape/secret.md)\n", encoding="utf-8")
    (docs / "escape").symlink_to(outside, target_is_directory=True)
    scan = collect_link_problems(root, ["docs/link.md"])
    assert scan.links == 1
    assert len(scan.problems) == 1
    assert "resolves outside the repository" in scan.problems[0]
    assert "[x](escape/secret.md)" in scan.problems[0]


@pytest.mark.parametrize(
    "rel",
    [
        ".git/info.md",
        ".venv/README.md",
        ".venv-ocr/README.md",
        "node_modules/pkg/README.md",
        "frontend/node_modules/pkg/README.md",
        "dist/README.md",
        "build/out.md",
        "htmlcov/index.md",
        "frontend/.vite/notes.md",
    ],
)
def test_skips_dependency_and_build_markdown(rel: str):
    assert skipped_markdown_path(rel)


def test_keeps_github_templates_and_archive():
    assert not skipped_markdown_path(".github/pull_request_template.md")
    assert not skipped_markdown_path("docs/archive/README.md")
    assert not skipped_markdown_path("docs/api-quickstart.md")


def test_tracked_markdown_links_resolve():
    files = tracked_markdown_files(REPO_ROOT)
    assert files, "no tracked Markdown files found"
    assert "README.md" in files
    assert ".github/pull_request_template.md" in files
    archive = [path for path in files if path.startswith("docs/archive/")]
    assert archive, "docs/archive is included; docs/README.md still links to it"
    exempt_archive = [path for path in archive if path in ARCHIVE_LINK_ALLOWLIST]
    assert len(exempt_archive) < len(archive)
    unknown = sorted(ARCHIVE_LINK_ALLOWLIST.difference(files))
    assert unknown == [], f"allowlist entries are not tracked Markdown files: {unknown}"

    scan = collect_link_problems(REPO_ROOT, files, ARCHIVE_LINK_ALLOWLIST)
    assert scan.links > 0, "no Markdown links were checked"
    assert scan.relative_links > 0, "no relative Markdown links were checked"
    print(
        f"checked {scan.links} links in {len(files)} Markdown files "
        f"({scan.relative_links} relative, "
        f"{scan.links - scan.relative_links} with a URL scheme ignored)"
    )
    if scan.problems:
        rendered = "\n".join(scan.problems)
        pytest.fail(
            f"{len(scan.problems)} broken Markdown link(s):\n{rendered}",
            pytrace=False,
        )
