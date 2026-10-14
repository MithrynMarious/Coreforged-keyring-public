"""BIAB-261 S-31 H3: the wheel carries none of the City's internal language.

Reading the source tree is not evidence of what ships, so this builds the wheel from a
scratch copy (the way test_pmm_wheel.py does) and scans every text file in it.

What counts is the company's own release gate for products, the K-240 leak sweep
(foundryline/output/*/check_leaks.py BASE_PATTERNS): doctrine tags, knack, EAM, EPIC and
decision IDs, City paths, the Magistrate, tailnet hostnames. Three more are added here
because the gate's list missed them in this package: "the City" in prose, the names of the
download service's own functions, and the encoder's internal file name. test_s27_scrub.py
already covers every KeyRing file for forgemind/sparta-style names, with no exception since
cloudsql.py left the package (the Magistrate's ruling of 2026-10-11); this test does not
repeat that list.

The AFM named two sites for H3: the "Encrypted store seam" comment block in consolidate.py
and the download service's function names in guidebook_decode.py. Both are pinned below,
and guidebook_decode.py's claim of HKDF key derivation went with them: derive_key is a
plain SHA-256, and a wheel module must not say otherwise.

Story numbers (S-45) and unprefixed tracker names (BIAB-261, KEYRING-220) are not in the
gate's list and are not scanned here.

Two hits are held on purpose, not forgotten (HELD_FOR_THE_DAM_PARITY_GATE below): DAM's
credentials.py and server.py are byte-compared with FoundryLine's copy by
foundryline/output/digital-analytics/assemble_digital_analytics.py --check, so an edit to
one copy alone fails that gate. They are scrubbed in both places in one commit, in DAM's
lane, and their entries come out of the list then.
"""
import ast
import importlib.util
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from checkout_fixtures import child_env

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src" / "coreforged_mcp"

# The FoundryLine K-240 sweep's own patterns (check_leaks.py BASE_PATTERNS), as written there.
K240 = [
    (r"\bcity_overlap\b", "K-240"),
    (r"\btownhall\b", "K-240"),
    (r"\bCrystalline\s*City\b", "K-240 / City name"),
    (r"\bcontext[ _-]sovereignty\b", "K-240"),
    (r"\bgrounding_bench\b", "K-240"),
    (r"\bCorebooks\b", "K-240"),
    (r"\bMagistrate\b", "S-26/S-27"),
    (r"C:[\\/]CrystallineCity\b", "City path"),
    (r"\bclaudecode[\\/]", "City path"),
    (r"\bFoundry[\\/]machinery\b", "City path"),
    (r"\bDC-1\b", "doctrine tag"),
    (r"\bK-\d{1,4}\b", "knack ID"),
    (r"\bE-\d{3,5}\b", "EAM ID"),
    (r"\bEPIC-[A-Z]+-\d+\b", "EPIC ID"),
    (r"\bDEC-\d{1,4}\b", "decision ID"),
    (r"\.ts\.net\b", "tailnet hostname"),
]
# What the gate's list missed in this package.
ALSO = [
    (r"\bthe City\b|\bCity['\u2019]s\b|\bCity (?:keyring|copy)\b", "the City"),
    (r"\bwalkie\b", "walkie finding ID"),
    (r"generate-download-url/|encodeJourneyFile|isGuideFile", "download service function"),
    (r"guidebook_encode", "encoder file name"),
    (r"\bConstruction Type\b", "internal guard vocabulary"),
]
PATTERNS = [(re.compile(p), label) for p, label in K240 + ALSO]

# One wheel file and one fragment of the hit line per entry. Not a place to park new leaks: the
# guard below fails an entry for any file but DAM's two.
HELD_FOR_THE_DAM_PARITY_GATE = [
    ("coreforged_mcp/plugins/digital-analytics/credentials.py", "(EPIC-BIAB-261 S-45)"),
    ("coreforged_mcp/plugins/digital-analytics/server.py", "(walkie 108 F-50)"),
]


def _held(hit: str) -> bool:
    return any(hit.startswith(member + ":") and fragment in hit
               for member, fragment in HELD_FOR_THE_DAM_PARITY_GATE)


def scan(name: str, text: str) -> list[str]:
    hits = []
    for rx, label in PATTERNS:
        for m in rx.finditer(text):
            line_no = text.count("\n", 0, m.start()) + 1
            snippet = text.splitlines()[line_no - 1].strip()[:110]
            hits.append(f"{name}:{line_no} [{label}] {snippet}")
    return hits


# ── the scanner finds what it is meant to find ──

@pytest.mark.parametrize("sample", [
    "city_overlap", "townhall", "Crystalline City", "context sovereignty", "grounding_bench", "Corebooks",
    "the Magistrate", r"C:\CrystallineCity", "claudecode/tools", "Foundry/machinery", "(DC-1)", "Scopes (K-21)",
    "see E-1457", "(EPIC-BIAB-261 S-31)", "DEC-011", "host.tail1234.ts.net",
    "ported from the City keyring", "the City's hostbind", "walkie 108", "generate-download-url/index.ts",
    "encodeJourneyFile", "isGuideFile", "guidebook_encode.py", "Construction Type 2",
])
def test_the_scanner_flags_each_pattern(sample):
    assert scan("seeded.py", f"# {sample}\n"), f"{sample!r} slipped past the scan"


@pytest.mark.parametrize("clean", [
    "Secret values are held in memory only during rotation.",
    "Whole-file envelope the product download's per-buyer encoder emits",
    "Scopes don't nest, so each service mints its own token.",
    "The KeyRing's store is encrypted.",
    "UTF-8, SHA-256 and HTTP-2 are fine; so is a file named E-1.txt",
])
def test_the_scanner_passes_ordinary_prose(clean):
    assert scan("clean.py", clean + "\n") == []


# ── the wheel as built ──

@pytest.fixture(scope="module")
def wheel_text(tmp_path_factory):
    """{member name: text} for every text file in a wheel built from a scratch copy of this tree."""
    if importlib.util.find_spec("setuptools") is None:
        pytest.skip("setuptools is needed to build the wheel offline (--no-build-isolation)")
    tmp = tmp_path_factory.mktemp("h3wheel")
    project = tmp / "project"
    project.mkdir()
    for name in ("pyproject.toml", "MANIFEST.in", "README.md", "LICENSE"):
        shutil.copy2(REPO / name, project / name)
    shutil.copytree(REPO / "src", project / "src", ignore=shutil.ignore_patterns("__pycache__", "*.egg-info"))
    out = tmp / "dist"
    result = subprocess.run(
        [sys.executable, "-m", "pip", "wheel", str(project), "--no-deps", "--no-build-isolation",
         "--no-cache-dir", "-w", str(out), "-q"],
        capture_output=True, text=True, timeout=600, cwd=str(tmp), env=child_env(checkout=False),
    )
    assert result.returncode == 0, result.stderr[-2000:]
    wheels = list(out.glob("*.whl"))
    assert len(wheels) == 1, wheels
    texts = {}
    with zipfile.ZipFile(wheels[0]) as zf:
        for member in zf.namelist():
            try:
                texts[member] = zf.read(member).decode("utf-8")
            except UnicodeDecodeError:
                continue
    return texts


def test_the_scan_covers_the_wheel_it_claims_to(wheel_text):
    """An empty or partial scan would pass for the wrong reason."""
    assert len(wheel_text) >= 40, sorted(wheel_text)
    for member in ("coreforged_mcp/cfmcp_cli.py", "coreforged_mcp/cfmcp_consolidate.py", "coreforged_mcp/cfmcp_guidebook_decode.py",
                   "coreforged_mcp/cfmcp_identity.py", "coreforged_mcp/plugins/keyring/cfkr_server.py",
                   "coreforged_mcp/plugins/keyring/cfkr_cli_bridge.py", "coreforged_mcp/plugins/keyring/cfkr_crypto.py",
                   "coreforged_mcp/plugins/digital-analytics/credentials.py",
                   "coreforged_mcp/guides/keyring/GUIDE.md", "coreforged_mcp/templates/cfkr_keyring-dashboard.html"):
        assert member in wheel_text, member
    assert not any("/paid-media/" in m for m in wheel_text)
    assert "coreforged_mcp/plugins/digital-analytics/journey.py" not in wheel_text, "DAM's paid modules stay out"


def test_the_wheel_carries_none_of_the_citys_internal_language(wheel_text):
    hits = []
    for member, text in sorted(wheel_text.items()):
        hits.extend(h for h in scan(member, text) if not _held(h))
    assert hits == [], "City-internal language in the wheel:\n  " + "\n  ".join(hits)


def test_the_held_list_names_only_the_two_dam_files_the_parity_gate_compares():
    assert sorted(m for m, _ in HELD_FOR_THE_DAM_PARITY_GATE) == [
        "coreforged_mcp/plugins/digital-analytics/credentials.py",
        "coreforged_mcp/plugins/digital-analytics/server.py",
    ]
    assert all(len(fragment) > 10 for _, fragment in HELD_FOR_THE_DAM_PARITY_GATE), "an entry names one line, not a file"


def test_a_held_hit_is_held_only_in_its_own_file_and_line():
    credentials = "coreforged_mcp/plugins/digital-analytics/credentials.py"
    assert any(_held(h) for h in scan(credentials, '"""DAM\'s one connection (EPIC-BIAB-261 S-45).\n'))
    assert not any(_held(h) for h in scan(credentials, "# a new leak: EPIC-BIAB-262 S-1\n"))
    assert not any(_held(h) for h in scan("coreforged_mcp/cfmcp_cli.py", "# (EPIC-BIAB-261 S-45)\n"))


# ── the two sites the AFM named ──

def test_the_encoders_own_names_are_not_in_the_decoder():
    text = (SRC / "cfmcp_guidebook_decode.py").read_text(encoding="utf-8")
    for leaked in ("generate-download-url", "index.ts", "guidebook_encode"):
        assert leaked not in text, leaked
    derive_key = next(n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef) and n.name == "derive_key")
    source = ast.get_source_segment(text, derive_key)
    assert "HKDF" not in source, "derive_key is a plain SHA-256 of shard:slug; the docstring must not say HKDF"
    assert "SHA-256" in text


def test_the_store_seam_comment_explains_the_code_and_leaves_the_history_out():
    text = (SRC / "cfmcp_consolidate.py").read_text(encoding="utf-8")
    start = text.index("# ── Encrypted store seam ──")
    block = text[start: text.index("def _crypto_module", start)]
    assert "decrypt_store" in block and "encrypt_store" in block, "the comment still says what the seam is"
    assert "refused" in block
    for gone in ("used to read", "The pattern this follows", "fix:"):
        assert gone not in block, gone
    assert "Adapted from a larger internal" not in text
