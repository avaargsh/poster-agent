"""Assess the completeness of a recorded CPU raster diagnostic, not glyph provenance."""

import re

_FAMILY = "Noto Sans CJK SC"
_SCOPE = "synthetic_linux_raster_diagnostics"
_STYLES = ("Regular", "Bold")
_KINDS = {
    "libcairo.so",
    "libfreetype.so",
    "libfontconfig.so",
    "libpixman-1.so",
    "libpng16.so",
}


def _digest(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _name(value):
    return isinstance(value, str) and bool(value) and "/" not in value and "\\" not in value


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def inspect_raster_record(value: dict | None) -> dict:
    """Distinguish absent/error/incomplete/complete records without attesting execution."""
    result = {
        "status": "not_recorded",
        "font_matches_exact": None,
        "recorded_library_kinds": [],
        "missing_library_kinds": sorted(_KINDS),
        "independently_attested": False,
    }
    if value is None:
        return result
    if not isinstance(value, dict) or type(value.get("schema")) is not int or value["schema"] != 1:
        raise ValueError("unsupported raster diagnostics")
    if "error" in value:
        if not _text(value["error"]):
            raise ValueError("invalid raster diagnostic error")
        return result | {"status": "collection_error"}

    result["status"] = "incomplete"
    if (
        value.get("scope") != _SCOPE
        or value.get("requested_font_family") != _FAMILY
        or value.get("fontconfig_matches_are_not_glyph_attestation") is not True
        or not _text(value.get("cairo_version"))
        or not _text(value.get("cairosvg_version"))
    ):
        return result
    fonts = value.get("fontconfig_matches")
    if not isinstance(fonts, list) or len(fonts) != len(_STYLES):
        return result
    exact = []
    for font, style in zip(fonts, _STYLES, strict=True):
        if (
            not isinstance(font, dict)
            or font.get("requested_style") != style
            or not _text(font.get("matched_family"))
            or not _text(font.get("matched_style"))
            or not _name(font.get("file_name"))
            or not _digest(font.get("file_sha256"))
            or type(font.get("face_index")) is not int
            or font["face_index"] < 0
            or type(font.get("fontconfig_diagnostic_present")) is not bool
        ):
            return result
        family_matches = _FAMILY in font["matched_family"].split(",")
        style_matches = style in font["matched_style"].split(",")
        matches = family_matches and style_matches
        if font.get("exact_family_and_style") is not matches:
            return result
        exact.append(matches)
    result["font_matches_exact"] = all(exact)

    libraries = value.get("native_libraries")
    if not isinstance(libraries, dict):
        return result
    kinds = set()
    for name, library in libraries.items():
        if not _name(name) or not isinstance(library, dict):
            return result
        kind = library.get("kind")
        if (
            not isinstance(kind, str)
            or kind not in _KINDS
            or not (name == kind or name.startswith(kind + "."))
            or not _digest(library.get("sha256"))
        ):
            return result
        kinds.add(kind)
    result["recorded_library_kinds"] = sorted(kinds)
    result["missing_library_kinds"] = sorted(_KINDS - kinds)
    if kinds == _KINDS:
        result["status"] = "complete"
    return result
