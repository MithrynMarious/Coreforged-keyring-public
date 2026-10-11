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

2. The wheel-shipped keyring plugin files named in S-27's acceptance criteria
   (cli_adapters/cloudsql.py, intake.py, server.py, templates/keyring-dashboard.html)
   carry no City-internal names, with one documented, load-bearing exception:
   cloudsql.py's FORGEMIND_MACHINE/FORGEMIND_CLOUDSQL_SA_JSON/KEYRING_FORGEMIND_ROOT
   env var names, its "forgemind-{machine}-sa-key" secret-name format (default
   machine "claudecode"), and its tools/forgemind-mcp/*.py pinned script paths
   are asserted *literally* by tests/test_keyring_run_cli.py
   (test_cloudsql_secret_name_follows_the_machine, test_cloudsql_runs_its_pinned_scripts,
   the `forgemind` fixture, test_a_relative_pin_never_resolves_against_the_working_dir,
   and others) and tests/test_keyring_intake.py
   (test_add_encrypts_records_and_grants_without_echoing) -- neither of which
   this story's lane may touch. Renaming those identifiers breaks the full
   suite; since the module's own docstring says it is "ported from the City
   keyring" verbatim, renaming them would also orphan whatever secret the
   City's real ForgeMind Cloud SQL automation already holds on its ring under
   these exact names. Only the prose around them was scrubbed: the module
   title, the config() description, "the ForgeMind scripts" -> "these pinned
   scripts" / "its pinned scripts", and the illustrative "sparta" example
   machine name -> "teammate".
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
# 2. The grep sweep: wheel-shipped keyring files carry no City-internal names
#    outside the one documented, test-coupled exception (see module docstring)
# =============================================================================

CITY_NAME_RE = re.compile(
    r"forgemind|morningwatch|bifrost|sparta|claudecode|crystallinecity|magistrate|tailnet",
    re.IGNORECASE,
)

SCRUBBED_FILES = [
    PLUGIN / "cli_adapters" / "cfkr_cloudsql.py",
    PLUGIN / "cfkr_intake.py",
    PLUGIN / "cfkr_server.py",
    ROOT / "src" / "coreforged_mcp" / "templates" / "cfkr_keyring-dashboard.html",
]

# Every hit left in cloudsql.py must be explained by one of these -- the exact
# identifiers test_keyring_run_cli.py / test_keyring_intake.py assert on
# literally (see the module docstring above for the full trace). A hit that
# matches none of these is a fresh, unexplained leak and must fail the test.
CLOUDSQL_LOAD_BEARING_TOKENS = (
    "FORGEMIND_MACHINE",
    "FORGEMIND_CLOUDSQL_SA_JSON",
    "KEYRING_FORGEMIND_ROOT",
    "forgemind-{machine}-sa-key",
    "forgemind-teammate-sa-key",
    "forgemind-claudecode-sa-key",
    "tools/forgemind-mcp/",
)


def _matching_lines(path: Path) -> list[str]:
    return [line for line in path.read_text(encoding="utf-8").splitlines() if CITY_NAME_RE.search(line)]


def test_intake_server_and_dashboard_carry_no_city_names():
    for path in SCRUBBED_FILES:
        if path.name == "cfkr_cloudsql.py":
            continue
        hits = _matching_lines(path)
        assert not hits, f"{path}: City-name leak: {hits}"


def test_cloudsql_only_keeps_the_documented_load_bearing_names():
    path = PLUGIN / "cli_adapters" / "cfkr_cloudsql.py"
    hits = _matching_lines(path)
    assert hits, "expected cloudsql.py to still carry its load-bearing forgemind identifiers"
    unexplained = [line for line in hits if not any(tok in line for tok in CLOUDSQL_LOAD_BEARING_TOKENS)]
    assert not unexplained, (
        "cloudsql.py has a City-name hit outside the documented, test-coupled exception "
        f"(see this file's module docstring): {unexplained}")


def test_cloudsql_title_and_description_are_scrubbed():
    """The parts of cloudsql.py that were NOT test-coupled (prose only) are the
    actual, positive proof the scrub happened -- not just an absence check."""
    text = (PLUGIN / "cli_adapters" / "cfkr_cloudsql.py").read_text(encoding="utf-8")
    assert '"""Cloud SQL adapter' in text, "the module title should no longer brand itself ForgeMind"
    assert "ForgeMind Cloud SQL adapter" not in text
    assert "the City's main station" not in text
    assert "the pinned ForgeMind scripts" not in text
    assert "sparta -> forgemind-sparta-sa-key" not in text, "the illustrative example should be neutral"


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
