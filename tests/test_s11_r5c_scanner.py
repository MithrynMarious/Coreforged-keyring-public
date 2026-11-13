"""Every key shape in the pre-push scanner is carried by a pattern the scrub compiles, not just by text somewhere in
its file, such as a comment (PRODUCTHARDEN-285 S-11, round 5c).
"""
from __future__ import annotations

import importlib
import re
from pathlib import Path

import pytest


def bare(text):
    """``text`` without word boundaries or the lower-case guard, which the scrub drops or adds on purpose."""
    return re.sub(r"\\b|\(\?<!\[a-z\]\)", "", text)


def test_each_scanner_shape_is_a_pattern_the_scrub_compiles():
    found = [p / "claudecode" / "tools" / "git_hooks" / "pre_push_scan.py" for p in Path(__file__).resolve().parents]
    scanner = next((p for p in found if p.is_file()), Path("missing"))
    if not scanner.is_file():
        pytest.skip("the pre-push scanner sits beside claudecode, which this checkout doesn't have")
    shapes = re.findall(r'^\s+\("[^"]+",\s*\n?\s*r"(.+)"\),?$', scanner.read_text(encoding="utf-8"), re.M)
    compiled = [bare(pattern.pattern) for pattern in importlib.import_module("coreforged_mcp.cfmcp_errors")._KEY_SHAPES]
    assert shapes and [shape for shape in shapes if not any(bare(shape) in pattern for pattern in compiled)] == []
