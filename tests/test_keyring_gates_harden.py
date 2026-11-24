"""The KeyRing's gates hold against the two ways round them, and two more commands stop writing over stored keys.

A terminal check alone is passed by a console nobody sits at (a child started with stdin from CONIN$, or in a new hidden
console), and `keyring remove` was not gated, so `remove NAME` then `add NAME` put a new value on a stored key with no
person there. Now:

  1. a name the ring held before and let go of counts as a replace (a signed record, held_names.json);
  2. each terminal-gated command that asked nothing typed asks for one typed answer at the console first, read the way a
     person at the console gives it (``_console_answer``, the seam beside ``_stdin_is_terminal``);
  3. `keyring proxy anthropic --replace` takes the same gate;
  4. `consolidate` never writes over a key already on the ring, or puts back a removed one;
  5. the refusal is CipherWard's words, and names the whole command;
  6. `keyring oauth` asks for the token's name when it replaces a stored refresh token.

Every test runs under a scratch HOME with invented values only. A refused run must read nothing from the value's source
(no value file, no store, no records) and write and sign nothing.
"""
import argparse
import getpass
import json
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_anthropic_intake as anthropic_intake  # noqa: E402
import cfkr_control_signing as control_signing  # noqa: E402
import cfkr_intake as intake  # noqa: E402

OLD = "old-dummy-value-5501"  # pragma: allowlist secret
NEW = "new-dummy-value-5502"  # pragma: allowlist secret
CLIENT_ID = "123456789012-gh5dummyclient.apps.googleusercontent.com"  # pragma: allowlist secret
CLIENT_PIECE = "GOC" + "SPX-dummyCLIENTpieceGH5x"  # pragma: allowlist secret
RENEWED = "1/" + "/0dummyREFRESHvalueGH5-abcdefghijklmnop"  # pragma: allowlist secret
CLIENT_JSON = json.dumps({"installed": {
    "client_id": CLIENT_ID, "client_" + "secret": CLIENT_PIECE,
    "auth_uri": "https://accounts.google.com/o/oauth2/auth", "token_uri": "https://oauth2.googleapis.com/token",
    "redirect_uris": ["http://localhost"]}})
NO_ANSWER = "no answer could be read at the console, so "
STOPPED = "you stopped, so "
API_VAR = "ANTHROPIC_API_" + "KEY"
BACKEND = "COREFORGED_MASTER_" + "KEY_BACKEND"


def _held():
    import cfkr_held_names
    return cfkr_held_names


def _env_text(*pairs):
    """The text of a .env file: one NAME=value line for each (name, value) pair."""
    return "".join(name + "=" + value + "\n" for name, value in pairs)


@pytest.fixture
def home(monkeypatch, tmp_path):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    for var in ("COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER", "KEYRING_SECRET_STORE"):
        monkeypatch.delenv(var, raising=False)
    return h


def _file(tmp_path, name, text):
    p = tmp_path / "incoming" / name
    p.parent.mkdir(exist_ok=True)
    p.write_text(text + "\n", encoding="utf-8")
    return p


@pytest.fixture
def ring(home, tmp_path):
    """A ring that holds k1 (OLD) for sparta, put there without a terminal, as a new key may be."""
    assert intake.main(["add", "k1", "--from-file", str(_file(tmp_path, "old.txt", OLD)), "--grant", "sparta"]) == 0
    return home


@pytest.fixture
def newer(tmp_path):
    return _file(tmp_path, "new.txt", NEW)


@pytest.fixture
def spies(monkeypatch):
    """What a refused run must never reach: the value file, the store, and the writer of the store and the records."""
    reached = []
    for fn in ("_read_value", "_load_store", "_commit"):
        real = getattr(intake, fn)

        def spy(*a, _real=real, _fn=fn, **k):
            reached.append(_fn)
            return _real(*a, **k)

        monkeypatch.setattr(intake, fn, spy)
    return reached


@pytest.fixture
def no_prompt(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("the hidden prompt was reached")
    monkeypatch.setattr(getpass, "getpass", refuse)


@pytest.fixture
def at_a_console(monkeypatch):
    """A console that is a terminal. Called with the answers the person will type, in order; a prompt past the last one
    gets no answer, as a console nobody sits at gives none. Returns the prompts shown."""
    shown = []

    def present(answers):
        monkeypatch.setattr(intake, "_stdin_is_terminal", lambda: True)
        queue = iter(answers)

        def reader(prompt):
            shown.append(prompt)
            return next(queue, None)

        monkeypatch.setattr(intake, "_console_answer", reader, raising=False)
        return shown
    return present


def _tree(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def _stored(name):
    return intake._load_store(intake._store_path()[0]).get(name)


def _perms(home):
    return json.loads((home / ".coreforged" / "keyring" / "permissions.json").read_text(encoding="utf-8"))


def _gone(ring, capsys):
    """k1 taken off the ring by `keyring remove`, with the stand-in typing its name (remove_console); the files as they are afterwards."""
    assert intake.main(["remove", "k1"]) == 0
    capsys.readouterr()
    return _tree(ring)


# --- 1. a name the ring held before counts as a replace ---------------------------------------------------------

def test_putting_back_a_removed_name_without_a_terminal_is_refused(ring, newer, spies, capsys):
    before = _gone(ring, capsys)
    assert intake.main(["add", "k1", "--from-file", str(newer), "--grant", "sparta"]) == 1
    reached, err = list(spies), capsys.readouterr().err
    assert "'k1' was on this ring before and was removed, so putting it back needs a person at a real terminal" in err
    assert f"run this there:\n    coreforged-mcp keyring add k1 --grant sparta --from-file {intake._quoted(str(newer))}\n" in err
    assert err.endswith("Nothing was read or stored.\n")
    assert reached == [], "a refused put-back reads no value file, opens no store and writes nothing"
    assert _tree(ring) == before and _stored("k1") is None and NEW not in err


# INTENT: code does: `keyring remove` refuses with no person at a real terminal, and asks for the key's name before it deletes
# (cfkr_intake.cmd_remove); check expected: removal goes through at no terminal with no answer ("it asks for no terminal"); spec says
# (the Magistrate's yes, 2026-11-23, CipherWard's N1 and N2): nothing brings a removed key back, so it asks first and refuses at no terminal.
def test_removal_needs_a_person_at_a_real_terminal_and_records_the_name(ring, at_a_console, capsys):
    assert intake.main(["remove", "k1"]) == 1, "nothing brings a removed key back, so it needs a person at a real terminal"
    assert "Removing a key needs a person at a real terminal" in capsys.readouterr().err
    assert _stored("k1") == OLD and _held().removed() == frozenset(), "a refused removal removes nothing and records nothing"
    shown = at_a_console(["k1"])
    assert intake.main(["remove", "k1"]) == 0
    assert len(shown) == 1 and "type the key's name, k1" in shown[0]
    assert _held().removed() == frozenset({"k1"})
    assert (ring / ".coreforged" / "keyring" / "held_names.json").exists()


def test_putting_back_at_a_console_asks_for_the_name_and_puts_it_back(ring, newer, at_a_console, capsys):
    _gone(ring, capsys)
    shown = at_a_console(["k1"])
    assert intake.main(["add", "k1", "--from-file", str(newer), "--grant", "sparta"]) == 0
    assert len(shown) == 1 and "'k1' was on this ring before" in shown[0] and "type its name, k1" in shown[0]
    assert _stored("k1") == NEW and "k1" in _perms(ring)["sparta"]
    assert _held().removed() == frozenset(), "the name is on the ring again, so it leaves the record"


@pytest.mark.parametrize("answer", [None, "", "   ", "k2", "K1", "k1 please"])
def test_putting_back_without_the_name_typed_is_refused(ring, newer, spies, at_a_console, capsys, answer):
    before = _gone(ring, capsys)
    at_a_console([answer])
    assert intake.main(["add", "k1", "--from-file", str(newer), "--grant", "sparta"]) == 1
    reached, err = list(spies), capsys.readouterr().err
    assert any(w in err for w in (NO_ANSWER, STOPPED, "what you typed isn't 'k1'")) and "nothing was read or stored." in err
    assert reached == [] and _tree(ring) == before and _stored("k1") is None


@pytest.fixture
def file_backend(monkeypatch):
    """The KeyRing's own file backend for its keys, set before the ring is made."""
    monkeypatch.setenv(BACKEND, "file")


def test_the_record_is_signed_like_the_other_control_files(file_backend, ring, newer, spies, capsys):
    control_signing.resign(require_terminal=False)  # the KeyRing's signing is set up, as after its first run
    _gone(ring, capsys)
    record = ring / ".coreforged" / "keyring" / "held_names.json"
    control_signing.verify(str(record), "held_names.json")  # signed as it landed
    assert "held_names.json" in [identity for identity, _ in control_signing.default_targets()]
    good = record.read_bytes()
    record.write_bytes(good.replace(b'"k1"', b'"k9"'))  # edited on disk: k1 dropped from the record
    assert intake.main(["add", "k1", "--from-file", str(newer), "--grant", "sparta"]) == 1
    assert "'held_names.json' has changed since it was signed" in capsys.readouterr().err
    record.unlink()  # taken away while the KeyRing holds its signature
    assert intake.main(["add", "k1", "--from-file", str(newer), "--grant", "sparta"]) == 1
    assert "is missing" in capsys.readouterr().err
    reached = list(spies)
    assert reached == [] and _stored("k1") is None, "a record that does not verify stops the add before it reads anything"


# --- 2. a typed answer, read at the console -------------------------------------------------------------------

def test_replace_at_a_console_nobody_answers_is_refused(ring, newer, spies, at_a_console, capsys):
    before = _tree(ring)
    at_a_console([])  # stdin is the console, and no one answers
    assert intake.main(["add", "k1", "--from-file", str(newer), "--grant", "sparta", "--replace"]) == 1
    reached, err = list(spies), capsys.readouterr().err
    assert f"error: {NO_ANSWER}nothing was read or stored." in err
    assert reached == [] and _tree(ring) == before and _stored("k1") == OLD


def test_replace_from_a_file_at_a_console_with_the_name_typed_replaces(ring, newer, at_a_console):
    shown = at_a_console(["k1"])
    assert intake.main(["add", "k1", "--from-file", str(newer), "--grant", "sparta", "--replace"]) == 0
    assert len(shown) == 1 and "type the key's name, k1" in shown[0]
    assert _stored("k1") == NEW and _perms(ring)["sparta"] == ["k1"]


@pytest.mark.parametrize("source", ["file", "prompt"])
@pytest.mark.parametrize("answer", [None, "", "k2"])
def test_replace_from_any_source_needs_the_typed_name(ring, newer, spies, no_prompt, at_a_console, capsys, source, answer):
    before = _tree(ring)
    at_a_console([answer])
    where = ["--from-file", str(newer)] if source == "file" else ["--prompt"]
    assert intake.main(["add", "k1", *where, "--grant", "sparta", "--replace"]) == 1
    reached, err = list(spies), capsys.readouterr().err
    assert "nothing was read or stored." in err
    assert reached == [] and _tree(ring) == before and _stored("k1") == OLD


def test_replace_by_prompt_at_a_console_with_the_name_typed_replaces(ring, at_a_console, monkeypatch):
    shown = at_a_console(["k1"])
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": NEW)
    assert intake.main(["add", "k1", "--prompt", "--grant", "sparta", "--replace"]) == 0
    assert len(shown) == 1 and _stored("k1") == NEW


def test_the_console_reader_gives_no_answer_when_there_is_nobody_to_ask(monkeypatch):
    import builtins
    asked = []
    monkeypatch.setattr(builtins, "input", lambda prompt="": asked.append(prompt) or "typed")
    monkeypatch.setattr(intake, "_stdin_is_terminal", lambda: False)
    assert intake._console_answer("name? ") is None and asked == [], "a pipe is never asked"
    monkeypatch.setattr(intake, "_stdin_is_terminal", lambda: True)

    def eof(prompt=""):
        raise EOFError
    monkeypatch.setattr(builtins, "input", eof)
    assert intake._console_answer("name? ") is None, "a console at the end of its input gives no line"
    from coreforged_mcp import cfmcp_terminal
    monkeypatch.setattr(builtins, "input", lambda prompt="": asked.append(prompt) or "typed")
    monkeypatch.setattr(cfmcp_terminal, "_dropped_before_asking", lambda: "typeahead not dropped")
    assert intake._console_answer("name? ") is None and asked == [], "typeahead that can't be dropped means no question"
    monkeypatch.setattr(cfmcp_terminal, "_dropped_before_asking", lambda: None)
    assert intake._console_answer("name? ") == "typed" and asked == ["name? "]


def test_sign_control_without_a_typed_answer_signs_nothing(home, at_a_console, monkeypatch, capsys):
    signed = []
    monkeypatch.setattr(control_signing, "resign", lambda *a, **k: signed.append(1) or [])
    for answers, said in (([], NO_ANSWER), ([""], STOPPED), (["yes"], "what you typed isn't 'sign'")):
        at_a_console(answers)
        assert intake.main(["sign-control"]) == 1
        assert said in capsys.readouterr().err and signed == []
    at_a_console(["sign"])
    assert intake.main(["sign-control"]) == 0 and signed == [1]


@pytest.mark.parametrize("argv", [["set-caller", "pmm"], ["allow-caller", "pmm"], ["allow-caller", "pmm", "--for", "8h"],
                                  ["revoke-caller", "pmm"]])
def test_each_caller_command_needs_the_callers_name_typed(home, at_a_console, capsys, argv):
    callers = home / ".coreforged" / "keyring" / "callers.json"
    shown = at_a_console([])
    assert intake.main(argv) == 1
    assert f"{NO_ANSWER}nothing was changed." in capsys.readouterr().err and not callers.exists()
    assert len(shown) == 1 and "Type the caller's name, pmm, and press Enter" in shown[0]
    at_a_console(["other"])
    assert intake.main(argv) == 1 and not callers.exists()
    assert "what you typed isn't 'pmm'" in capsys.readouterr().err
    at_a_console(["pmm"])
    assert intake.main(argv) == 0
    if argv[0] != "revoke-caller":
        assert callers.exists()


def test_the_caller_commands_are_asked_outside_the_records_lock(home, monkeypatch):
    import cfkr_crypto
    held = []
    real = cfkr_crypto.records_lock

    class Spy:
        def __enter__(self):
            held.append("in")
            self.inner = real()
            return self.inner.__enter__()

        def __exit__(self, *a):
            held.append("out")
            return self.inner.__exit__(*a)

    seen = []

    def reader(prompt):
        seen.append(list(held))
        return "pmm"
    monkeypatch.setattr(intake, "_stdin_is_terminal", lambda: True)
    monkeypatch.setattr(intake, "_console_answer", reader, raising=False)
    monkeypatch.setattr(cfkr_crypto, "records_lock", lambda wait=None: Spy())
    assert intake.main(["set-caller", "pmm"]) == 0
    assert seen == [[]], "the question is asked before the lock is taken, never across it"


# --- 3. keyring proxy anthropic --replace ---------------------------------------------------------------------

def _proxy(**kw):
    ns = dict(replace=False, prompt=False, env_file=None, remove_from_file=False)
    ns["env_" + "var"] = API_VAR
    ns.update(kw)
    return argparse.Namespace(**ns)


def _nothing_is_read(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("the .env file, the store or the records were read")
    for fn in ("_env_file", "_read_var"):
        monkeypatch.setattr(anthropic_intake, fn, boom)
    for fn in ("_load_store", "_read_json", "_commit"):
        monkeypatch.setattr(intake, fn, boom)


def _env_file(tmp_path):
    env = tmp_path / ".env"
    env.write_text(_env_text((API_VAR, NEW)), encoding="utf-8")
    return env


def test_proxy_replace_without_a_terminal_is_refused(home, tmp_path, monkeypatch):
    env = _env_file(tmp_path)
    before = _tree(home)
    _nothing_is_read(monkeypatch)
    with pytest.raises(intake.IntakeError) as refused:
        anthropic_intake.cmd_intake(_proxy(replace=True, env_file=str(env)))
    text = str(refused.value)
    assert text.startswith("--replace writes over a key already on the ring, so it needs a person at a real terminal")
    assert f"run this there:\n    coreforged-mcp keyring proxy anthropic --env-file {intake._quoted(str(env))} --replace\n" in text
    assert text.endswith("Nothing was read or stored.") and _tree(home) == before and NEW not in text


@pytest.mark.parametrize("answer", [None, "", "x"])
def test_proxy_replace_at_a_console_needs_the_typed_name(home, tmp_path, monkeypatch, at_a_console, answer):
    env = _env_file(tmp_path)
    before = _tree(home)
    at_a_console([answer])
    _nothing_is_read(monkeypatch)
    with pytest.raises(intake.IntakeError) as refused:
        anthropic_intake.cmd_intake(_proxy(replace=True, env_file=str(env)))
    assert "nothing was read or stored." in str(refused.value) and _tree(home) == before


def test_proxy_will_not_put_back_a_removed_key_without_a_terminal(home, tmp_path, monkeypatch):
    name = anthropic_intake.declarations.anthropic().KEY_NAME
    _held().record_removed(name)
    env = _env_file(tmp_path)
    _nothing_is_read(monkeypatch)
    with pytest.raises(intake.IntakeError) as refused:
        anthropic_intake.cmd_intake(_proxy(env_file=str(env)))
    assert f"'{name}' was on this ring before and was removed, so putting it back needs a person" in str(refused.value)


# --- 4. consolidate never writes over a key already on the ring -------------------------------------------------

@pytest.fixture
def consolidating(home, tmp_path, monkeypatch):
    from coreforged_mcp import cfmcp_consolidate as mod
    keyring = home / ".coreforged" / "keyring"
    keyring.mkdir(parents=True)
    monkeypatch.setattr(mod, "KEYRING_DIR", str(keyring))
    for attr, name in (("SECRETS_PATH", ".secrets.json"), ("MANIFEST_PATH", "secret_manifest.json"),
                       ("PERMISSIONS_PATH", "permissions.json")):
        monkeypatch.setattr(mod, attr, str(keyring / name))
    scan = tmp_path / "scan"
    scan.mkdir()
    (scan / ".env").write_text(_env_text(("ALPHA_API_" + "KEY", NEW), ("BETA_API_" + "KEY", NEW + "-b")), encoding="utf-8")
    names = sorted(s.keyring_name for s in mod.consolidate(mod.scan_directory(str(scan))))
    assert len(names) == 2, names

    def run():
        mod.cmd_consolidate(argparse.Namespace(dir=[str(scan)], verbose=False, dry_run=False, force=False))
    return names, run


def test_consolidate_leaves_a_key_already_on_the_ring_as_it_is(consolidating, tmp_path, capsys):
    (first, second), run = consolidating
    assert intake.main(["add", first, "--from-file", str(_file(tmp_path, "old.txt", OLD)), "--grant", "sparta"]) == 0
    capsys.readouterr()
    run()
    out = capsys.readouterr().out
    assert _stored(first) == OLD, "consolidate never writes over a key already on the ring"
    assert _stored(second) == NEW + "-b", "a new key still goes on"
    assert (f"Left as it is: {first} is already on your KeyRing, and consolidate never writes over a key. To replace it, "
            "run this yourself in PowerShell, cmd or macOS Terminal:\n"
            f"      coreforged-mcp keyring add {first} --prompt --grant CALLER --replace") in out
    assert f"Left as it is: {second}" not in out and OLD not in out and NEW not in out


def test_consolidate_does_not_put_back_a_removed_name(consolidating, tmp_path, capsys):
    (first, second), run = consolidating
    assert intake.main(["add", first, "--from-file", str(_file(tmp_path, "old.txt", OLD)), "--grant", "sparta"]) == 0
    assert intake.main(["remove", first]) == 0
    capsys.readouterr()
    run()
    out = capsys.readouterr().out
    assert _stored(first) is None and _stored(second) == NEW + "-b"
    assert f"Not added: {first} was on your KeyRing before and was removed, and consolidate never puts a key back." in out


# --- 5. the refusal's words ---------------------------------------------------------------------------------

def test_the_refusal_is_cipherwards_words_and_names_the_whole_command(ring, newer, capsys):
    assert intake.main(["add", "k9", "--from-file", str(newer), "--grant", "sparta", "--service", "svc",
                        "--description", "two words", "--replace"]) == 1
    where = intake._quoted(str(newer))
    assert capsys.readouterr().err == (
        "error: --replace writes over a key already on the ring, so it needs a person at a real terminal, and stdin here "
        "is not one (piped input, Git Bash's own window and agent shells all count as not one). Open PowerShell, cmd or "
        "macOS Terminal yourself and run this there:\n"
        f"    coreforged-mcp keyring add k9 --grant sparta --from-file {where} "
        "--service svc --description \"two words\" --replace\n"
        "If 'k9' is a new key, leave out --replace. Nothing was read or stored.\n")


def test_a_path_with_a_shell_character_is_quoted_in_the_named_command(ring, tmp_path, capsys):
    odd = _file(tmp_path, "a&b%c$d.txt", NEW)
    assert intake.main(["add", "k1", "--from-file", str(odd), "--grant", "sparta", "--replace"]) == 1
    assert f'--from-file "{odd}" --replace\n' in capsys.readouterr().err
    assert intake._quoted("plain/path-1.txt") == "plain/path-1.txt"


# --- 6. keyring oauth over a stored refresh token ----------------------------------------------------------------

@pytest.mark.parametrize("answer", [None, "", "x"])
def test_oauth_over_a_stored_refresh_token_needs_the_typed_name_before_the_consent(home, tmp_path, at_a_console, capsys,
                                                                               monkeypatch, answer):
    f = tmp_path / "client_dummy.json"
    f.write_text(CLIENT_JSON, encoding="utf-8")
    assert intake.main(["add", "cf-gads-oauth-client", "--from-file", str(f), "--grant", "pmm"]) == 0
    intake._write_store(intake._store_path()[1], {"cf-gads-refresh-token": RENEWED})
    capsys.readouterr()
    consent = []

    def run(*a, **k):
        consent.append(1)
        raise intake.oauth_loopback.FlowError("stopped for the test")
    monkeypatch.setattr(intake.oauth_loopback, "run", run)
    at_a_console([answer])
    assert intake.main(["oauth", "google-ads", "--grant", "pmm"]) == 1
    assert "nothing was stored." in capsys.readouterr().err and consent == [], "no consent starts without the answer"
    assert _stored("cf-gads-refresh-token") == RENEWED
    shown = at_a_console(["cf-gads-refresh-token"])
    assert intake.main(["oauth", "google-ads", "--grant", "pmm"]) == 1  # the consent is reached, and the test stops it
    assert consent == [1] and "writes a new refresh token over the one on the ring" in shown[0]

from remove_console import a_person_at_the_terminal_for_remove  # noqa: E402,F401  (autouse: stands in for the person `keyring remove` asks)
