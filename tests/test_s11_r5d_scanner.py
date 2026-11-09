"""Each key shape the pre-push scanner names is a pattern the scrub compiles that matches a fake key of its shape, and
so are the scrub's two extras, bearer and the secret gap (PRODUCTHARDEN-285 S-11, round 5d).
"""
from __future__ import annotations

import importlib
import re
from pathlib import Path

import pytest

# Fake keys, one per shape, built so no whole key sits in this file.
FAKES = [
    "sk-ant-" + "A" * 24, " sk-" + "B" * 40, "AKIA" + "Q7" * 8, "ghp_" + "A1b2" * 9,  # pragma: allowlist secret
    "github_pat_" + "a" * 55, "xoxb-" + "1" * 12, "AIza" + "B3c" * 11 + "de",  # pragma: allowlist secret
    "-----BEGIN RSA " + "PRIVATE KEY-----\nMIIE\n-----END RSA " + "PRIVATE KEY-----",  # pragma: allowlist secret
    "GOCSPX-" + "C" * 28, "sk_live_" + "Z9y8" * 6, "whsec_" + "D" * 30, " re_" + "E" * 24,  # pragma: allowlist secret
    "pypi-AgEIcHlwaS5vcmc" + "F" * 60, "npm_" + "G1" * 18, "sb_secret_" + "I" * 24,  # pragma: allowlist secret
    "eyJ" + "a" * 12 + ".eyJ" + "b" * 12 + "." + "c" * 12, "123456789:AA" + "H" * 33,  # pragma: allowlist secret
    "1//0" + "J" * 32, "developer_token: " + "K" * 24, 'password: "' + "L" * 12 + '"',  # pragma: allowlist secret
    "secret: " + "a1" * 16, "0123456789abcdef" * 2,  # a hex value after "secret", and alone on its line
]
# Beyond the scanner's list: bearer, and "secret" before a key-like value that isn't hex. pragma: allowlist secret
EXTRAS = {"bearer": "Bearer " + "M" * 24, "secret": "secret: " + "Zz9_" * 5}  # pragma: allowlist secret


def bare(text):
    """``text`` without word boundaries or the lower-case guard, which the scrub drops or adds on purpose."""
    return re.sub(r"\\b|\(\?<!\[a-z\]\)", "", text)


def patterns():
    return importlib.import_module("coreforged_mcp.cfmcp_errors")._KEY_SHAPES


def test_each_scanner_shape_is_a_compiled_pattern_that_matches_a_fake_key_of_its_shape():
    found = [p / "claudecode" / "tools" / "git_hooks" / "pre_push_scan.py" for p in Path(__file__).resolve().parents]
    scanner = next((p for p in found if p.is_file()), Path("missing"))
    if not scanner.is_file():
        pytest.skip("the pre-push scanner sits beside claudecode, which this checkout doesn't have")
    shapes = re.findall(r'^\s+\("[^"]+",\s*\n?\s*r"(.+)"\),?$', scanner.read_text(encoding="utf-8"), re.M)
    unmatched = [shape for shape in shapes
                 if not any(bare(shape) in bare(p.pattern) and any(p.search(fake) for fake in FAKES) for p in patterns())]
    assert shapes and unmatched == []


@pytest.mark.parametrize("extra", list(EXTRAS))
def test_the_scrubs_two_extras_match_a_fake_key_too(extra):
    assert any(extra in p.pattern.lower() and p.search(EXTRAS[extra]) for p in patterns())
