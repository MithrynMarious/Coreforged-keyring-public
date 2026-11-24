"""The KeyRing takes a key from the menu: add_secret makes the checks `keyring add` makes, commits with via "menu", never
replaces a key, and lets the value into no answer, repr, message, ledger line or file.

Every test runs under a scratch HOME with invented values only; nothing here reaches a keychain or the network.
"""
import json
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_control_signing as control_signing  # noqa: E402
import cfkr_intake as intake  # noqa: E402
import cfkr_server as server  # noqa: E402
from test_keyring_gates_harden import _file, at_a_console, file_backend, home  # noqa: E402,F401

FAKE_PHRASE = "fake-menu-phrase-0001-abcdef"  # pragma: allowlist secret
OTHER_PHRASE = "fake-menu-phrase-0002-uvwxyz"  # pragma: allowlist secret
MANY_LINES = "fake-line-one-0001\nfake-line-two-0002\r\nfake-line-three-0003"  # pragma: allowlist secret


def _keyring(home_dir):
    return home_dir / ".coreforged" / "keyring"


def _stored(name):
    return intake._load_store(intake._store_path()[0]).get(name)


def _ledger(home_dir):
    path = _keyring(home_dir) / "checkout_ledger.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _entry(manifest, name):
    secrets = manifest["secrets"]
    return secrets[name] if isinstance(secrets, dict) else next(e for e in secrets if e["name"] == name)


def _nowhere(needles, home_dir, *shown):
    """None of ``needles`` is in any text shown, nor in any file under the home as plain text."""
    for needle in needles:
        for text in shown:
            assert needle not in text
        for path in Path(home_dir).rglob("*"):
            if path.is_file():
                assert needle.encode("utf-8") not in path.read_bytes(), path.name


def _shown(res, out=None):
    texts = [repr(res), json.dumps(res.as_dict()), res.message]
    if out is not None:
        texts += [out.out, out.err]
    return texts


# --- the key goes in: stored, granted, ledgered as from the menu ---------------------------------------------------

def test_a_new_key_is_stored_granted_and_ledgered_as_from_the_menu(home, file_backend, capsys, caplog):
    res = intake.add_secret("menu-key", FAKE_PHRASE, service="example", grant="my-agent", description="from the form")
    assert res.ok and res.reason is None
    assert (res.name, res.service, res.grant) == ("menu-key", "example", "my-agent")
    assert _stored("menu-key") == FAKE_PHRASE  # no terminal was needed
    manifest = json.loads((_keyring(home) / "secret_manifest.json").read_text(encoding="utf-8"))
    entry = _entry(manifest, "menu-key")
    assert (entry["service"], entry["via"], entry["description"]) == ("example", "menu", "from the form")
    perms = json.loads((_keyring(home) / "permissions.json").read_text(encoding="utf-8"))
    assert perms["my-agent"] == ["menu-key"]
    last = _ledger(home)[-1]
    assert (last["status"], last["secret"], last["service"], last["via"], last["grant"]) == (
        "added", "menu-key", "example", "menu", "my-agent")
    out = capsys.readouterr()
    assert out.out == ""  # a menu action prints nothing
    _nowhere([FAKE_PHRASE], home, *_shown(res, out), json.dumps(last), caplog.text)  # nor the answer, ledger, log or any file


def test_the_value_may_run_over_several_lines_as_a_file_does(home, file_backend):
    assert intake.add_secret("menu-key", "\n  " + MANY_LINES + "  \n", service="example", grant="my-agent").ok
    assert _stored("menu-key") == MANY_LINES  # trimmed at the ends, as --from-file trims


def test_a_service_left_out_is_found_as_the_command_line_finds_it(home, file_backend):
    assert intake.add_secret("menu-key", FAKE_PHRASE, service=None, grant="my-agent").service == "unknown"
    assert intake.add_secret("cf-gads-customer-id", "123-456-7890", service="", grant="my-agent").service == "google-ads"
    assert _stored("cf-gads-customer-id") == "1234567890"  # the declaration's own normal form


def test_a_menu_key_is_signed_as_it_lands_and_served_at_once(home, file_backend, at_a_console, monkeypatch):
    monkeypatch.setenv("COREFORGED_CALLER", "my-agent")
    control_signing.resign(require_terminal=False)  # signing is set up, as after the gateway's first run
    at_a_console(["my-agent"])
    assert intake.standing_at_init("my-agent") == "standing"
    assert "menu-key" not in json.dumps(server.keyring_list_available(), default=str)
    assert intake.add_secret("menu-key", FAKE_PHRASE, service="example", grant="my-agent").ok
    control_signing.verify(str(_keyring(home) / "secret_manifest.json"), "secret_manifest.json")
    control_signing.verify(str(_keyring(home) / "permissions.json"), "permissions.json")
    assert "menu-key" in json.dumps(server.keyring_list_available(), default=str)  # no restart
    assert server.caller_refusal("my-agent") is None


# --- never replaces ------------------------------------------------------------------------------------------------

def test_an_existing_key_is_never_replaced(home, file_backend, tmp_path, capsys):
    assert intake.add_secret("menu-key", FAKE_PHRASE, service="example", grant="my-agent").ok
    assert intake.main(["add", "cli-key", "--from-file", str(_file(tmp_path, "c.txt", "fake-cli-value-0001")),
                        "--grant", "my-agent"]) == 0
    capsys.readouterr()
    for name in ("menu-key", "cli-key"):  # one the menu put there, and one the command line did
        again = intake.add_secret(name, OTHER_PHRASE, service="example", grant="my-agent")
        assert not again.ok and again.reason == "already_on_ring" and again.name is None
        assert "not changed" in again.message
        out = capsys.readouterr()
        _nowhere([OTHER_PHRASE], home, *_shown(again, out))
    assert _stored("menu-key") == FAKE_PHRASE and _stored("cli-key") == "fake-cli-value-0001"
    assert len([line for line in _ledger(home) if line.get("secret") == "menu-key"]) == 1  # no second line


def test_the_same_name_landing_while_waiting_for_the_lock_is_not_written_over(home, file_backend, monkeypatch):
    assert intake.add_secret("menu-key", FAKE_PHRASE, service="example", grant="my-agent").ok
    real, calls = intake._name_is_on_the_ring, []

    def first_look_finds_nothing(name, source):  # the check before the lock, made before the other add landed
        calls.append(name)
        return False if len(calls) == 1 else real(name, source)
    monkeypatch.setattr(intake, "_name_is_on_the_ring", first_look_finds_nothing)
    res = intake.add_secret("menu-key", OTHER_PHRASE, service="example", grant="my-agent")
    assert not res.ok and res.reason == "already_on_ring" and len(calls) == 2  # the look under the lock caught it
    assert _stored("menu-key") == FAKE_PHRASE


def test_a_name_the_ring_let_go_is_refused_and_nothing_is_asked(home, file_backend, tmp_path, at_a_console):
    control_signing.resign(require_terminal=False)
    assert intake.main(["add", "old-key", "--from-file", str(_file(tmp_path, "o.txt", "fake-old-value-0001")),
                        "--grant", "my-agent"]) == 0
    assert intake.main(["remove", "old-key"]) == 0
    shown = at_a_console(["old-key"])  # a console that would answer the typed name, if anything asked for it
    res = intake.add_secret("old-key", FAKE_PHRASE, service="example", grant="my-agent")
    assert not res.ok and res.reason == "was_removed" and "terminal" in res.message
    assert shown == [] and _stored("old-key") is None  # a page is not a person at a terminal


# --- the checks keyring add makes ----------------------------------------------------------------------------------

REFUSALS = [
    pytest.param("bad name!", FAKE_PHRASE, "example", "my-agent", None, "bad_name", id="a name with a space"),
    pytest.param("menu-key", FAKE_PHRASE, "example", "with space", None, "bad_grant", id="a caller with a space"),
    pytest.param("menu-key", FAKE_PHRASE, "example", "default", None, "bad_grant", id="the reserved caller"),
    pytest.param("menu-key", FAKE_PHRASE, "example", "menu-key", None, "bad_grant", id="the key's own name as caller"),
    pytest.param("menu-key", FAKE_PHRASE, "Bad Service", "my-agent", None, "bad_service", id="a service in capitals"),
    pytest.param("menu-key", FAKE_PHRASE, "git-signing", "my-agent", None, "bad_service", id="a service not recorded"),
    pytest.param("menu-key", FAKE_PHRASE, "example", "my-agent", "two\nlines", "bad_description", id="a long description"),
    pytest.param("menu-key", "   ", "example", "my-agent", None, "bad_value", id="a value of spaces"),
    pytest.param("menu-key", "has a \x00 in it " + FAKE_PHRASE, "example", "my-agent", None, "bad_value", id="a nul"),
    pytest.param("menu-key", "x" * (intake._MAX_BYTES + 1), "example", "my-agent", None, "value_too_long", id="too long"),
    pytest.param("menu-key", "menu-key", "example", "my-agent", None, "value_is_a_name", id="the name as the key"),
    pytest.param("cf-gads-refresh-token", FAKE_PHRASE, None, "my-agent", None, "oauth_only", id="the oauth-only name"),
    pytest.param("cf-gads-developer-token", FAKE_PHRASE, None, "my-agent", None, "declared_name", id="a retired name"),
    pytest.param("cf-gads-customer-id", "not an id " + FAKE_PHRASE, None, "my-agent", None, "value_rejected",
                 id="a declared name's own check"),
    pytest.param("cf-gads-customer-id", "123-456-7890", "other", "my-agent", None, "service_mismatch",
                 id="another service for a declared name"),
]


@pytest.mark.parametrize("name,value,service,grant,description,reason", REFUSALS)
def test_a_refusal_has_its_code_stores_nothing_and_never_quotes_the_value(
        home, file_backend, capsys, caplog, name, value, service, grant, description, reason):
    res = intake.add_secret(name, value, service=service, grant=grant, description=description)
    assert not res.ok and res.reason == reason and reason in intake.ADD_REFUSALS
    assert intake._load_store(intake._store_path()[0]) == {}  # no half-intake
    assert not (_keyring(home) / "permissions.json").exists()
    needles = {value.strip(), FAKE_PHRASE} if FAKE_PHRASE in value else {value.strip()}
    needles = {n for n in needles if len(n) >= 8 and n != name}
    _nowhere(needles, home, *_shown(res, capsys.readouterr()), caplog.text)


# --- the same checks, case by case, as the command line makes them -------------------------------------------------

PARITY = [
    pytest.param("menu-key", "fake-plain-0001", "example", "my-agent", True, id="an ordinary key"),
    pytest.param("bad name", "fake-plain-0002", "example", "my-agent", False, id="a name with a space"),
    pytest.param("menu-key", "fake-plain-0003", "example", "default", False, id="the reserved caller"),
    pytest.param("menu-key", "fake-plain-0004", "example", "menu-key", False, id="the key's name as caller"),
    pytest.param("menu-key", "menu-key", "example", "my-agent", False, id="the name as the key"),
    pytest.param("cf-gads-refresh-token", "fake-plain-0005", None, "my-agent", False, id="the oauth-only name"),
    pytest.param("cf-gads-developer-token", "fake-plain-0006", None, "my-agent", False, id="a retired name"),
    pytest.param("cf-gads-customer-id", "123-456-7890", None, "my-agent", True, id="a declared name, good"),
    pytest.param("cf-gads-customer-id", "not a customer id", None, "my-agent", False, id="a declared name, bad value"),
    pytest.param("cf-gads-customer-id", "123-456-7890", "other", "my-agent", False, id="a declared name, other service"),
    pytest.param("menu-key", "fake-plain-0007", "Bad Service", "my-agent", False, id="a service in capitals"),
    pytest.param("menu-key", "fake-plain-0008", "git-signing", "my-agent", False, id="a service not recorded"),
]


@pytest.mark.parametrize("name,value,service,grant,ok", PARITY)
def test_it_agrees_with_keyring_add_on_every_case(tmp_path, monkeypatch, file_backend, name, value, service, grant, ok):
    for var in ("COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER", "KEYRING_SECRET_STORE"):
        monkeypatch.delenv(var, raising=False)

    def live_in(folder):
        folder.mkdir()
        monkeypatch.setenv("HOME", str(folder))
        monkeypatch.setenv("USERPROFILE", str(folder))
    live_in(tmp_path / "cli")
    argv = ["add", name, "--from-file", str(_file(tmp_path, "v.txt", value)), "--grant", grant]
    rc = intake.main(argv + (["--service", service] if service else []))
    live_in(tmp_path / "menu")
    res = intake.add_secret(name, value, service=service, grant=grant)
    assert (rc == 0) == res.ok == ok


# --- nothing leaves that holds the value ---------------------------------------------------------------------------

def test_an_unplanned_failure_is_named_by_its_type_and_never_raised(home, file_backend, monkeypatch, capsys, caplog):
    def breaks(*args, **kwargs):
        raise RuntimeError("could not write " + FAKE_PHRASE)
    monkeypatch.setattr(intake, "_commit", breaks)
    res = intake.add_secret("menu-key", FAKE_PHRASE, service="example", grant="my-agent")
    assert not res.ok and res.reason == "failed" and res.detail == "RuntimeError"
    _nowhere([FAKE_PHRASE], home, *_shown(res, capsys.readouterr()), caplog.text)


def test_a_check_that_quotes_the_value_is_scrubbed(home, file_backend, monkeypatch, capsys, caplog):
    def quotes(*args, **kwargs):
        raise intake.IntakeError(f"'{FAKE_PHRASE}' is not a name the KeyRing knows.")
    monkeypatch.setattr(intake, "_declaration", quotes)  # a check whose own words are shown
    res = intake.add_secret("menu-key", FAKE_PHRASE, service="example", grant="my-agent")
    assert not res.ok and res.reason == "declared_name" and "[the value]" in res.message
    _nowhere([FAKE_PHRASE], home, *_shown(res, capsys.readouterr()), caplog.text)


def test_a_check_whose_words_are_not_shown_never_quotes_what_a_person_typed(home, file_backend, monkeypatch, capsys):
    def quotes(*args, **kwargs):
        raise intake.IntakeError(f"'{OTHER_PHRASE}' is not a caller you can grant to.")
    monkeypatch.setattr(intake, "_grant_principal", quotes)
    res = intake.add_secret("menu-key", FAKE_PHRASE, service="example", grant="my-agent")
    assert not res.ok and res.reason == "bad_grant" and OTHER_PHRASE not in repr(res)  # the reason's line stands in


def test_every_reason_has_words_of_its_own_or_shows_the_checks():
    for reason in intake.ADD_REFUSALS:
        assert reason in intake.ADD_REFUSAL_DRAFT or reason in intake._SAYS_ITS_OWN, reason
    assert set(intake.ADD_REFUSAL_DRAFT) <= set(intake.ADD_REFUSALS)


# --- the check under the lock reads what the commit will write; names let go are asked again there; a name first ------

def _another_writer_first(monkeypatch, after_it):
    """The first time add_secret takes the records lock, another writer gets in ahead of it and does ``after_it`` (a
    callable returning what to remember). The guard is set before that writer runs, or its own lock would recurse."""
    import contextlib
    import cfkr_crypto as crypto
    real, seen = crypto.records_lock, []

    @contextlib.contextmanager
    def lock(*args, **kwargs):
        if not seen:
            seen.append("entered")
            seen.append(after_it())
        with real(*args, **kwargs):
            yield
    monkeypatch.setattr(crypto, "records_lock", lock)
    return seen


def test_a_key_another_writer_makes_on_a_ring_with_no_store_yet_is_not_written_over(home, file_backend, tmp_path,
                                                                                    monkeypatch):
    other = _file(tmp_path, "other.txt", OTHER_PHRASE)
    source, target = intake._store_path()
    assert source != target and not Path(target).exists()  # a fresh ring: the store path still points at the plugin folder
    seen = _another_writer_first(monkeypatch, lambda: intake.main(
        ["add", "race-key", "--from-file", str(other), "--grant", "my-agent"]))
    res = intake.add_secret("race-key", FAKE_PHRASE, service=None, grant="my-agent")
    assert seen[1] == 0  # the other writer's add went in first
    assert not res.ok and res.reason == "already_on_ring"
    assert _stored("race-key") == OTHER_PHRASE  # and its key is the one the ring holds
    assert [line["via"] for line in _ledger(home) if line.get("secret") == "race-key"] == ["file"]


def test_a_name_removed_while_waiting_for_the_lock_is_refused_under_it(home, file_backend, tmp_path, monkeypatch):
    control_signing.resign(require_terminal=False)
    old = _file(tmp_path, "old.txt", "fake-old-value-0001")  # pragma: allowlist secret

    def lands_and_goes():
        assert intake.main(["add", "old-key", "--from-file", str(old), "--grant", "my-agent"]) == 0
        return intake.main(["remove", "old-key"])
    seen = _another_writer_first(monkeypatch, lands_and_goes)
    res = intake.add_secret("old-key", FAKE_PHRASE, service="example", grant="my-agent")
    assert seen[1] == 0  # the key came and went while add_secret waited, so the ring let the name go
    assert not res.ok and res.reason == "was_removed"
    assert _stored("old-key") is None


@pytest.mark.parametrize("value", ["   ", "menu-key", "x" * (intake._MAX_BYTES + 1), "has a \x00 in it"],
                         ids=["no value", "the name as the value", "too long", "a nul"])
def test_a_name_on_the_ring_is_refused_before_the_value_is_looked_at(home, file_backend, value):
    assert intake.add_secret("menu-key", FAKE_PHRASE, service="example", grant="my-agent").ok
    res = intake.add_secret("menu-key", value, service="example", grant="my-agent")
    assert not res.ok and res.reason == "already_on_ring"  # the refusal the owner sees is the same whatever was typed
    assert _stored("menu-key") == FAKE_PHRASE

from remove_console import a_person_at_the_terminal_for_remove  # noqa: E402,F401  (autouse: stands in for the person `keyring remove` asks)
