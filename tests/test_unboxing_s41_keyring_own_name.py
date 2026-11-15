# INTENT: code does revoke-grant and writes grant_revoked; check expects ungrant and ungranted; spec says revoke-grant, his name for it
"""`keyring add` refuses the secret's own name, and `keyring revoke-grant` takes back one grant (1.5.4, UNBOXING-228 S-41).

walkie 339 (Mazkir, 2026-11-13). In Athens's session this ran with the key's name on the clipboard instead of a key:

    pbpaste | coreforged-mcp keyring add anthropic-api-key-athens --from-file /dev/stdin --grant anthropic-api-key-athens

`keyring add` stored the name as the key, granted it to a caller of that name, and printed a restart line naming that
caller. There was also no way to take back one grant short of `keyring remove`, which takes the whole secret.

The guards are in cfkr_intake, the one intake that `coreforged-mcp keyring add`, `python -m coreforged_mcp.plugins.keyring.
intake add` and `keyring oauth` all run. The new command is `keyring revoke-grant NAME --grant CALLER`. Its name is a draft for
the Magistrate's yes, and these tests follow it if he changes it.

Every test runs under a scratch HOME with fabricated values. No output, error or ledger line carries one.
"""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

# The KeyRing and a tool call need these loaded at collection (test_f129_remove_drops_empty_caller.py does the same).
import cryptography.fernet  # noqa: F401
import mcp.server.fastmcp  # noqa: F401

SRC = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp"
PLUGIN = SRC / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_crypto as crypto  # noqa: E402
import cfkr_intake as intake  # noqa: E402

NAME = "s41-example-key"
ATHENS = "anthropic-api-key-athens"  # the secret in Athens's session
FAKE = "s41-fake-value-0001"
STORE = {"alpha": "s41-fake-alpha-0002", "beta": "s41-fake-beta-0003"}
MANIFEST = {"secrets": {"alpha": {"service": "svc-a", "description": "the first"},
                        "beta": {"service": "svc-b", "description": "the second"}}}
GRANTS = {"demiourgia": ["alpha", "beta"], "pmm": ["alpha"], "_default": []}


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def home(monkeypatch, tmp_path):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    for var in ("KEYRING_SECRET_STORE", "COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(crypto, "_restrict_file_permissions", lambda path: None)
    monkeypatch.setattr(crypto, "_LOCK_POLL", 0.01)
    return h


def _ring(home) -> Path:
    return home / ".coreforged" / "keyring"


def _build(home, permissions: dict, store: dict | None = None) -> Path:
    """A ring that holds ``store`` (alpha and beta unless told otherwise), granted as ``permissions`` says."""
    ring = _ring(home)
    ring.mkdir(parents=True, exist_ok=True)
    crypto.update_store(str(ring / ".secrets.json"), STORE if store is None else store)
    (ring / "secret_manifest.json").write_text(json.dumps(MANIFEST, indent=2), encoding="utf-8")
    (ring / "permissions.json").write_text(json.dumps(permissions, indent=2), encoding="utf-8")
    return ring


def _grants(ring: Path) -> dict:
    return json.loads((ring / "permissions.json").read_text(encoding="utf-8"))


def _held(ring: Path) -> dict:
    return crypto.decrypt_store((ring / ".secrets.json").read_text(encoding="utf-8"))


def _snapshot(ring: Path) -> dict:
    """Every file under the ring, by relative name, with its bytes: what a refusal must leave exactly as it found it."""
    if not ring.exists():
        return {}
    return {str(p.relative_to(ring)): p.read_bytes() for p in sorted(ring.rglob("*")) if p.is_file()}


def _nothing_saved(ring: Path, before: dict) -> None:
    assert _snapshot(ring) == before, "a refusal changes no file on the ring"
    for name in (".secrets.json", "permissions.json", "secret_manifest.json", "checkout_ledger.jsonl"):
        assert not (ring / name).exists(), f"{name} was written by a refused add"


def _value_file(tmp_path, text: str) -> Path:
    path = tmp_path / "incoming" / "value.txt"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


def _said(capsys) -> tuple[str, str]:
    seen = capsys.readouterr()
    return seen.out, seen.err


def _add(*argv) -> int:
    return intake.main(["add", *argv])


# --- a value that is the secret's own name -------------------------------------------------------------------------

@pytest.mark.parametrize("text", [NAME, NAME + "\n", NAME + "\r\n", "  " + NAME + "  \n", NAME.upper()],
                         ids=["exact", "newline", "crlf", "spaces", "upper"])
def test_add_refuses_a_value_that_is_the_secrets_own_name(home, tmp_path, capsys, text):
    ring = _ring(home)
    before = _snapshot(ring)
    rc = _add(NAME, "--from-file", str(_value_file(tmp_path, text)), "--grant", "demiourgia")
    out, err = _said(capsys)
    assert rc == 1, "a refusal exits non-zero"
    assert "own name" in err, "it says why"
    assert out == "" and "Restart" not in err, "nothing is reported as done"
    assert NAME not in out + err and NAME.upper() not in out + err, "the value is never echoed, and here it is the name"
    _nothing_saved(ring, before)


def test_add_refuses_a_name_typed_at_the_prompt_as_the_key(home, capsys, monkeypatch):
    monkeypatch.setattr(intake, "_stdin_is_terminal", lambda: True)  # a person at a terminal...
    monkeypatch.setattr(intake, "_prompt_hidden", lambda name, declared: NAME)  # ...who pastes the name
    ring = _ring(home)
    before = _snapshot(ring)
    rc = _add(NAME, "--prompt", "--grant", "demiourgia")
    out, err = _said(capsys)
    assert rc == 1 and "own name" in err
    assert out == "" and NAME not in out + err
    _nothing_saved(ring, before)


def test_add_still_stores_a_key_that_merely_contains_the_name(home, tmp_path, capsys):
    key = f"{NAME}-{FAKE}"
    rc = _add(NAME, "--from-file", str(_value_file(tmp_path, key + "\n")), "--grant", "demiourgia")
    out, err = _said(capsys)
    ring = _ring(home)
    assert rc == 0
    assert _held(ring) == {NAME: key}
    assert _grants(ring)["demiourgia"] == [NAME]
    assert FAKE not in out + err, "a key that was stored is never echoed either"


# --- a grant that is the secret's own name -------------------------------------------------------------------------

@pytest.mark.parametrize("caller", [NAME, NAME.upper()], ids=["exact", "upper"])
def test_add_refuses_a_grant_that_is_the_secrets_own_name(home, tmp_path, capsys, caller):
    ring = _ring(home)
    before = _snapshot(ring)
    rc = _add(NAME, "--from-file", str(_value_file(tmp_path, FAKE)), "--grant", caller)
    out, err = _said(capsys)
    assert rc == 1 and "own name" in err
    assert out == "" and "Restart" not in err, "no restart line names such a caller"
    assert FAKE not in out + err
    _nothing_saved(ring, before)


def test_add_refuses_a_launch_name_that_maps_to_the_secrets_own_name(home, tmp_path, capsys):
    ring = _ring(home)
    ring.mkdir(parents=True)
    (ring / "caller_aliases.json").write_text(json.dumps({"aliases": {"demiourgia": NAME}}), encoding="utf-8")
    before = _snapshot(ring)
    rc = _add(NAME, "--from-file", str(_value_file(tmp_path, FAKE)), "--grant", "demiourgia")
    out, err = _said(capsys)
    assert rc == 1 and "own name" in err
    assert out == "" and "Restart" not in err
    assert _snapshot(ring) == before and not (ring / "permissions.json").exists()


def test_the_athens_line_through_the_gateway_command_saves_nothing(home, tmp_path, monkeypatch, capsys):
    ring = _ring(home)
    before = _snapshot(ring)
    cli = _load(SRC / "cfmcp_cli.py", "_s41_athens_cli")
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "keyring", "add", ATHENS, "--from-file",
                                      str(_value_file(tmp_path, ATHENS + "\n")), "--grant", ATHENS])
    with pytest.raises(SystemExit) as stop:
        cli.main()
    out, err = _said(capsys)
    assert stop.value.code == 1
    assert "own name" in err, "refused for the name, not for some other reason"
    assert "Restart" not in out + err
    _nothing_saved(ring, before)


def test_oauth_refuses_a_grant_that_is_the_refresh_tokens_own_name(home, capsys):
    token = intake._google_ads().REFRESH_TOKEN
    ring = _ring(home)
    before = _snapshot(ring)
    rc = intake.main(["oauth", "google-ads", "--grant", token])
    out, err = _said(capsys)
    assert rc == 1 and "own name" in err
    assert "Restart" not in out + err
    _nothing_saved(ring, before)


# --- taking back one grant ---------------------------------------------------------------------------------------

def test_revoke_grant_takes_back_one_grant_and_leaves_the_secret_and_the_other_grants(home, capsys):
    ring = _build(home, GRANTS)
    store_before = (ring / ".secrets.json").read_bytes()
    manifest_before = (ring / "secret_manifest.json").read_bytes()
    assert intake.main(["revoke-grant", "alpha", "--grant", "demiourgia"]) == 0
    out, err = _said(capsys)
    assert _grants(ring) == {"demiourgia": ["beta"], "pmm": ["alpha"], "_default": []}, (
        "demiourgia keeps beta; pmm still holds alpha; only demiourgia's grant of alpha is gone")
    assert (ring / ".secrets.json").read_bytes() == store_before and _held(ring) == STORE, "the secret is as it was"
    assert (ring / "secret_manifest.json").read_bytes() == manifest_before, "and so is its manifest entry"
    assert "alpha" in out and "demiourgia" in out, "it says what was taken back, and from whom"
    assert "Restart" not in out + err, "the server reads the grants on every call, so nothing is restarted"
    assert not [v for v in STORE.values() if v in out + err], "no value in anything it says"


def test_revoke_grant_runs_through_the_gateway_command_too(home, monkeypatch, capsys):
    ring = _build(home, GRANTS)
    cli = _load(SRC / "cfmcp_cli.py", "_s41_revoke_grant_cli")
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "keyring", "revoke-grant", "alpha", "--grant", "demiourgia"])
    cli.main()
    assert _grants(ring) == {"demiourgia": ["beta"], "pmm": ["alpha"], "_default": []}
    assert _held(ring) == STORE


def test_revoke_grant_writes_one_ledger_line_without_a_value(home, capsys):
    ring = _build(home, GRANTS)
    assert intake.main(["revoke-grant", "alpha", "--grant", "demiourgia"]) == 0
    text = (ring / "checkout_ledger.jsonl").read_text(encoding="utf-8")
    lines = [json.loads(line) for line in text.splitlines() if line.strip()]
    assert [(row["status"], row["secret"], row["grant"]) for row in lines] == [("grant_revoked", "alpha", "demiourgia")]
    assert not [v for v in STORE.values() if v in text]


def test_a_launch_name_takes_back_the_grant_of_the_caller_it_maps_to(home, capsys):
    ring = _build(home, {"analytics-seat": ["alpha", "beta"], "pmm": ["alpha"], "_default": []})
    (ring / "caller_aliases.json").write_text(json.dumps({"aliases": {"DAM": "analytics-seat"}}), encoding="utf-8")
    assert intake.main(["revoke-grant", "alpha", "--grant", "DAM"]) == 0
    out, _ = _said(capsys)
    assert _grants(ring) == {"analytics-seat": ["beta"], "pmm": ["alpha"], "_default": []}
    assert "DAM" in out and "analytics-seat" in out


def test_a_caller_left_with_no_keys_is_dropped_as_remove_drops_it(home, capsys):
    ring = _build(home, {"solo": ["alpha"], "other": ["alpha", "beta"], "_default": []})
    assert intake.main(["revoke-grant", "alpha", "--grant", "solo"]) == 0
    out, _ = _said(capsys)
    assert _grants(ring) == {"other": ["alpha", "beta"], "_default": []}
    assert "removed the caller left with no keys: solo" in out.splitlines()
    assert _held(ring) == STORE


def test_a_caller_left_with_no_keys_stays_when_default_grants_something(home, capsys):
    ring = _build(home, {"solo": ["alpha"], "_default": ["beta"]})
    assert intake.main(["revoke-grant", "alpha", "--grant", "solo"]) == 0
    assert _grants(ring) == {"solo": [], "_default": ["beta"]}, "dropping it would give solo beta, which it was not given"


@pytest.mark.parametrize("secret, caller", [("beta", "pmm"), ("nosuch", "demiourgia"), ("alpha", "nobody"), ("alpha", "star")],
                         ids=["caller-lacks-it", "no-such-secret", "no-such-caller", "wildcard-is-not-a-grant-of-it"])
def test_taking_back_a_grant_nobody_holds_changes_nothing(home, capsys, secret, caller):
    ring = _build(home, {**GRANTS, "star": ["*"]})
    before = _snapshot(ring)
    assert intake.main(["revoke-grant", secret, "--grant", caller]) == 0
    out, err = _said(capsys)
    assert "nothing was changed" in out
    assert _snapshot(ring) == before, "not even the grants file is rewritten"
    assert err == ""


def test_a_grant_named_after_its_own_secret_can_still_be_taken_back(home, capsys):
    # What `keyring add` made before it refused one, as in Athens's ring: the secret stays, only the grant goes.
    ring = _build(home, {ATHENS: [ATHENS], "demiourgia": ["alpha"], "_default": []}, store={**STORE, ATHENS: FAKE})
    assert intake.main(["revoke-grant", ATHENS, "--grant", ATHENS]) == 0
    out, err = _said(capsys)
    assert _grants(ring) == {"demiourgia": ["alpha"], "_default": []}
    assert _held(ring) == {**STORE, ATHENS: FAKE}
    assert FAKE not in out + err


@pytest.mark.parametrize("secret, caller", [("al*", "demiourgia"), ("al?", "demiourgia"), ("[ab]lpha", "demiourgia"),
                                            ("alpha beta", "demiourgia"), ("alpha", "demi*"), ("alpha", "*"),
                                            ("alpha", "demiourgia pmm")],
                         ids=["star", "question", "class", "space", "caller-star", "caller-only-star", "caller-space"])
def test_revoke_grant_takes_one_secret_and_one_caller_exactly_never_a_pattern(home, capsys, secret, caller):
    ring = _build(home, GRANTS)
    before = _snapshot(ring)
    assert intake.main(["revoke-grant", secret, "--grant", caller]) == 1
    _, err = _said(capsys)
    assert err.startswith("error: ")
    assert _snapshot(ring) == before
