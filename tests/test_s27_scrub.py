"""EPIC-BIAB-261 S-27 -- PyPI package scrub, riding the 1.1.2 gateway release.

Two things proven here:

1. keyring_authenticated_request wraps its _get_secret call the same way its
   sibling keyring_run_cli already does (server.py ~line 671): a corrupt
   KeyRing store raises StoreDecryptError inside _load_secrets(), and the tool
   must turn that into a clean {"error": ...} dict -- never a raw traceback,
   never touching the store. Before this story, keyring_run_cli had the
   try/except (`except Exception as e: return refuse("store_unreadable", ...)`)
   and keyring_authenticated_request did not -- a corrupt store would have
   raised straight through the MCP tool boundary.

2. The wheel-shipped keyring files carry no City-internal names, with no
   exception. S-27's acceptance criteria named four files
   (cli_adapters/cloudsql.py, intake.py, server.py, templates/keyring-dashboard.html),
   and cloudsql.py was the one documented exception: its FORGEMIND_MACHINE,
   FORGEMIND_CLOUDSQL_SA_JSON and KEYRING_FORGEMIND_ROOT variables, its
   "forgemind-{machine}-sa-key" secret names and its tools/forgemind-mcp/ pins
   were asserted literally by tests/test_keyring_run_cli.py and
   tests/test_keyring_intake.py, so only the prose around them was scrubbed.
   The Magistrate ruled on 2026-10-11 that the cloudsql adapter comes out of
   the product ("CloudSQL is city infrastructure not something we can rely on
   in a product"; EPIC-LAUNCHTRAIN-266 bullet S08g). The file is gone, those
   tests run on a built-in adapter only the tests ship
   (tests/cli_adapter_fixtures.py), and the exception went with them: the
   sweep reads every file in the KeyRing's folder and the dashboard template,
   and allows nothing. Each of the exception's names contains "forgemind",
   which the pattern below matches.
"""
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "src" / "coreforged_mcp" / "plugins" / "keyring"


def _load_server(name: str):
    if str(PLUGIN) not in sys.path:
        sys.path.insert(0, str(PLUGIN))
    spec = importlib.util.spec_from_file_location(name, PLUGIN / "cfkr_server.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


# =============================================================================
# 1. keyring_authenticated_request: a corrupt store surfaces as a clean error
# =============================================================================

@pytest.fixture
def srv(request, monkeypatch, tmp_path):
    monkeypatch.delenv("COREFORGED_CALLER", raising=False)
    monkeypatch.delenv("KEYRING_DEFAULT_CALLER", raising=False)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))

    server = _load_server(f"_s27_scrub_{request.node.name}")

    # _launch_caller() defaults to "default" with no env override; grant it
    # everything so the request reaches _get_secret (same shape as
    # test_keyring_r2.py's `srv` fixture).
    perms = tmp_path / "permissions.json"
    perms.write_text(json.dumps({"default": ["*"], "_default": []}), encoding="utf-8")
    monkeypatch.setattr(server, "PERMISSIONS_PATH", str(perms))
    monkeypatch.setattr(server, "MANIFEST_PATH", str(tmp_path / "secret_manifest.json"))
    monkeypatch.setattr(server, "LEDGER_PATH", str(tmp_path / "ledger.jsonl"))

    # Same corruption test_s31_h2_store_refusal.py proved raises StoreDecryptError
    # out of _load_secrets() rather than a bare {} or a raw json.JSONDecodeError:
    # a hand-edited trailing comma in an envelope-shaped store.
    store = tmp_path / "ring_store.json"
    store.write_text('{"__coreforged_encrypted__": true, "v": 1, "data": "x",}', encoding="utf-8")
    monkeypatch.setattr(server, "SECRETS_PATH", str(store))

    server._scrub_test_store = store
    server._scrub_test_store_before = store.read_bytes()
    return server


def test_keyring_authenticated_request_surfaces_store_corruption_cleanly(srv):
    result = srv.keyring_authenticated_request(service="github", secret_name="anything", endpoint="x")

    assert isinstance(result, dict) and "error" in result, (
        "a corrupt store must come back as a tool-level error dict, not raise "
        f"StoreDecryptError through the MCP tool boundary; got {result!r}")
    assert "Traceback" not in result["error"]
    # Same message shape as the sibling keyring_run_cli's existing wrapper
    # (server.py's `except Exception as e: return refuse("store_unreadable",
    # f"The KeyRing store could not be read ({type(e).__name__}).", ...)`) --
    # naming the exception TYPE is the established, intentional pattern; it is
    # the raw traceback/raw exception escaping the tool boundary that's barred.
    assert result["error"] == "The KeyRing store could not be read (StoreDecryptError)."
    assert srv._scrub_test_store.read_bytes() == srv._scrub_test_store_before, (
        "a corrupt store must never be rewritten by a read")


def test_keyring_authenticated_request_denial_is_ledgered_as_store_unreadable(srv):
    srv.keyring_authenticated_request(service="github", secret_name="anything", endpoint="x")

    ledger = Path(srv.LEDGER_PATH)
    assert ledger.exists(), "the refusal must still be written to the checkout ledger"
    lines = [json.loads(x) for x in ledger.read_text(encoding="utf-8").splitlines() if x]
    assert any(entry.get("status") == "denied" and entry.get("reason") == "store_unreadable"
              for entry in lines), lines


# =============================================================================
# 2. The grep sweep: wheel-shipped keyring files carry no City-internal names,
#    with no exception (see module docstring)
# =============================================================================

CITY_NAME_RE = re.compile(
    r"forgemind|morningwatch|bifrost|sparta|claudecode|crystallinecity|magistrate|tailnet",
    re.IGNORECASE,
)

DASHBOARD = ROOT / "src" / "coreforged_mcp" / "templates" / "cfkr_keyring-dashboard.html"
# The three of S-27's four files the package still ships.
SCRUBBED_FILES = [
    PLUGIN / "cfkr_intake.py",
    PLUGIN / "cfkr_server.py",
    DASHBOARD,
]
# Every file the KeyRing ships: its folder, and the dashboard template the gateway serves for it.
KEYRING_FILES = sorted(p for p in PLUGIN.rglob("*")
                       if p.is_file() and "__pycache__" not in p.parts) + [DASHBOARD]


def _matching_lines(path: Path) -> list[str]:
    return [line for line in path.read_text(encoding="utf-8").splitlines() if CITY_NAME_RE.search(line)]


def test_intake_server_and_dashboard_carry_no_city_names():
    for path in SCRUBBED_FILES:
        hits = _matching_lines(path)
        assert not hits, f"{path}: City-name leak: {hits}"


def test_every_keyring_file_carries_no_city_name_and_none_is_excepted():
    """cloudsql.py's exception went with the file, by the Magistrate's ruling of 2026-10-11:
    every file the KeyRing ships is swept, S-27's three among them, and no hit is allowed,
    its old load-bearing names included."""
    assert not (PLUGIN / "cli_adapters" / "cfkr_cloudsql.py").exists()
    assert set(SCRUBBED_FILES) <= set(KEYRING_FILES) and len(KEYRING_FILES) > len(SCRUBBED_FILES)
    hits = {path.relative_to(ROOT).as_posix(): lines
            for path in KEYRING_FILES if (lines := _matching_lines(path))}
    assert hits == {}, f"City-name leaks: {hits}"


# =============================================================================
# 3. The scrub catches a value encoded mid-stream, not only as the whole value
# =============================================================================

def test_a_token_base64_encoded_after_a_prefix_is_scrubbed():
    """A bearer token base64-encoded together with a prefix ("Bearer " + token) starts at a byte
    offset that shifts its encoding, so the whole-value base64 needle never appears. The scrub
    must redact it anyway, at every alignment (finding 4, BIAB-261 S-45 round 2c)."""
    import base64

    server = _load_server("_s27_scrub_b64_embedded")
    token = "ya29-SCRUBTEST-not-a-real-token-0123456789abcdefXYZ"
    needles = server._ads_needles(token)
    for encode in (base64.b64encode, base64.urlsafe_b64encode):
        blob = encode(("Bearer " + token).encode()).decode()
        whole = encode(token.encode()).decode().rstrip("=")
        assert whole not in blob, "precondition: the whole-value form is not a substring here"
        cleaned = server._scrubbed({"h": f"authorization: {blob}"}, needles)
        assert blob not in json.dumps(cleaned), "the mid-stream encoded token must be scrubbed"
