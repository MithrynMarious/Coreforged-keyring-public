"""The last gateway round: `bind` and `unbind` take a terminal and a typed answer when they let a key go further, the
gates say what the Magistrate approved, and a repeated `keyring remove` finishes the KeyRing's list of removed keys.

  1. `keyring bind`, and `keyring unbind` with no host named, ask for the terminal and the key's name typed at the console,
     before the records' lock and before anything is written or signed. An `unbind` that names hosts only takes them off,
     which narrows where the key may go, so it asks nothing;
  2. the refusals and prompts are the approved words (the commands on their own lines, "not the key itself" beside a
     visible name prompt, one name for the list of removed keys);
  3. a second `keyring remove NAME`, on a name already gone, writes it onto the list when the first run could not;
  4. `coreforged-mcp keyring set-caller|allow-caller|revoke-caller` asks the typed answer, as the module's own entry does.

Every test runs under a scratch HOME with invented values only.
"""
import argparse
import json
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_control_signing as control_signing  # noqa: E402
import cfkr_hostbind_cli as hostbind  # noqa: E402
import cfkr_intake as intake  # noqa: E402

OLD = "old-dummy-value-7701"  # pragma: allowlist secret
NEW = "new-dummy-value-7702"  # pragma: allowlist secret
NO_ANSWER = "no answer could be read at the console, so "
STOPPED = "you stopped, so "
BACKEND = "COREFORGED_MASTER_" + "KEY_BACKEND"
NOT_A_TERMINAL = ("and stdin here is not one (piped input, Git Bash's own window and agent shells all count as not "
                  "one). Open PowerShell, cmd or macOS Terminal yourself and run this there:\n")
MANIFEST = {"secrets": {
    "acme-tok": {"service": "acme"},
    "bound-tok": {"service": "acme", "hosts": ["api.one.example", "api.two.example"], "custom": True},
}}


def _held():
    import cfkr_held_names
    return cfkr_held_names


@pytest.fixture
def home(monkeypatch, tmp_path):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    for var in ("COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER", "KEYRING_SECRET_STORE"):
        monkeypatch.delenv(var, raising=False)
    return h


@pytest.fixture
def file_backend(monkeypatch):
    """The KeyRing's own file backend for its keys, set before the ring is made."""
    monkeypatch.setenv(BACKEND, "file")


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
    """Every file under ``root`` and its bytes, but for the empty lock files a locked run makes and the command line's
    first-run marker: neither is a write of the KeyRing's data."""
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*"))
            if p.is_file() and p.suffix != ".lock" and p.name != ".first_run_complete"}


def _file(tmp_path, name, text):
    p = tmp_path / "incoming" / name
    p.parent.mkdir(exist_ok=True)
    p.write_text(text + "\n", encoding="utf-8")
    return p


def _manifest(home, doc=None):
    p = home / ".coreforged" / "keyring" / "secret_manifest.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc or MANIFEST, indent=2) + "\n", encoding="utf-8")
    return p


@pytest.fixture
def signed(file_backend, home):
    """The manifest, signed with the other control files, as after the KeyRing's first run."""
    manifest = _manifest(home)
    control_signing.resign(require_terminal=False)
    return manifest


def _via(door, manifest, argv, monkeypatch):
    """One bind or unbind through a door: the module's own entry point, or `coreforged-mcp keyring ...`. The exit code."""
    if door == "module":
        return hostbind.main(["--manifest", str(manifest), *argv])
    from coreforged_mcp import cfmcp_cli
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "--quiet", "keyring", *argv])
    try:
        cfmcp_cli.main()
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else (1 if e.code else 0)
    return 0


def _entry(manifest, name):
    return json.loads(manifest.read_text(encoding="utf-8"))["secrets"][name]


DOORS = pytest.mark.parametrize("door", ["module", "cli"])


# --- 1. bind and unbind take a terminal and a typed answer when they let a key go further --------------------------------

@DOORS
@pytest.mark.parametrize("argv", [["bind", "acme-tok", "api.acme.example"],
                                  ["bind", "acme-tok", "api.acme.example", "--custom"],
                                  ["unbind", "bound-tok"]])
def test_a_command_that_lets_a_key_go_further_is_refused_without_a_terminal(signed, home, monkeypatch, capsys, door, argv):
    before = _tree(home)
    assert _via(door, signed, argv, monkeypatch) == 1
    err = capsys.readouterr().err
    assert "needs a person at a real terminal, " + NOT_A_TERMINAL + "    coreforged-mcp keyring " + argv[0] in err
    assert err.endswith("\nNothing was changed.\n")
    assert _tree(home) == before, "a refused command writes nothing and signs nothing"
    control_signing.verify(str(signed), "secret_manifest.json")


def test_the_refusal_names_the_command_as_it_was_given(signed, home, monkeypatch, capsys):
    assert _via("module", signed, ["bind", "acme-tok", "api.acme.example", "b.acme.example", "--custom"], monkeypatch) == 1
    assert capsys.readouterr().err == (
        "error: binding 'acme-tok' to api.acme.example, b.acme.example and marking it custom needs a person at a real "
        "terminal, " + NOT_A_TERMINAL +
        "    coreforged-mcp keyring bind acme-tok api.acme.example b.acme.example --custom\nNothing was changed.\n")


@DOORS
@pytest.mark.parametrize("answer,said", [(None, NO_ANSWER), ("", STOPPED), ("   ", STOPPED),
                                         ("acme", "what you typed isn't 'acme-tok'"),
                                         ("ACME-TOK", "what you typed isn't 'acme-tok'")])
def test_a_console_that_does_not_give_the_name_changes_nothing(signed, home, monkeypatch, at_a_console, capsys, door,
                                                                answer, said):
    before = _tree(home)
    shown = at_a_console([answer])
    assert _via(door, signed, ["bind", "acme-tok", "api.acme.example", "--custom"], monkeypatch) == 1
    err = capsys.readouterr().err
    assert said in err and "nothing was changed." in err and len(shown) == 1
    assert _tree(home) == before


@DOORS
def test_the_name_typed_at_a_console_binds_and_signs(signed, monkeypatch, at_a_console, capsys, door):
    shown = at_a_console(["acme-tok"])
    assert _via(door, signed, ["bind", "acme-tok", "api.acme.example", "--custom"], monkeypatch) == 0
    entry = _entry(signed, "acme-tok")
    assert entry["hosts"] == ["api.acme.example"] and entry["custom"] is True
    control_signing.verify(str(signed), "secret_manifest.json")  # signed after the answer, and reads back
    assert shown == ["This lets 'acme-tok' be sent to api.acme.example, and marks it custom, so a caller may choose which "
                     "of its bound hosts it goes to. Bind a key only to hosts you trust with it. To go on, type the key's "
                     "name, acme-tok, and press Enter. To stop, press Enter alone: "]


@DOORS
def test_a_bind_with_no_custom_says_only_where_the_key_may_go(signed, monkeypatch, at_a_console, door):
    shown = at_a_console(["acme-tok"])
    assert _via(door, signed, ["bind", "acme-tok", "api.acme.example"], monkeypatch) == 0
    assert shown == ["This lets 'acme-tok' be sent to api.acme.example. Bind a key only to hosts you trust with it. To go "
                     "on, type the key's name, acme-tok, and press Enter. To stop, press Enter alone: "]


@DOORS
def test_unbind_naming_hosts_only_narrows_so_it_asks_nothing(signed, monkeypatch, capsys, door):
    assert _via(door, signed, ["unbind", "bound-tok", "api.two.example"], monkeypatch) == 0, "no terminal, and none needed"
    assert _entry(signed, "bound-tok")["hosts"] == ["api.one.example"]
    control_signing.verify(str(signed), "secret_manifest.json")


@DOORS
def test_unbind_with_no_host_named_clears_the_binding_only_for_the_name_typed(signed, home, monkeypatch, at_a_console,
                                                                           capsys, door):
    before = _tree(home)
    at_a_console([None])
    assert _via(door, signed, ["unbind", "bound-tok"], monkeypatch) == 1
    assert "nothing was changed." in capsys.readouterr().err and _tree(home) == before
    shown = at_a_console(["bound-tok"])
    assert _via(door, signed, ["unbind", "bound-tok"], monkeypatch) == 0
    assert "hosts" not in _entry(signed, "bound-tok") and _entry(signed, "bound-tok")["custom"] is True
    assert shown[-1] == ("This clears the hosts 'bound-tok' is bound to. A custom key is then refused for every host until "
                         "you bind one again; a key for a service the KeyRing knows goes only to that service's own host. "
                         "To go on, type the key's name, bound-tok, and press Enter. To stop, press Enter alone: ")


@DOORS
@pytest.mark.parametrize("argv", [["bind", "ghost-tok", "api.acme.example"], ["bind", "acme-tok", "not a host"],
                                  ["bind", "acme-tok", "*.acme.example", "--custom"], ["unbind", "ghost-tok"]])
def test_a_command_refused_for_another_reason_asks_nothing(signed, home, monkeypatch, at_a_console, capsys, door, argv):
    before = _tree(home)
    shown = at_a_console(["acme-tok", "ghost-tok"])
    assert _via(door, signed, argv, monkeypatch) == 1
    assert shown == [] and "error: " in capsys.readouterr().err and _tree(home) == before


def test_bind_is_asked_outside_the_records_lock(signed, monkeypatch):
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
        return "acme-tok"
    monkeypatch.setattr(intake, "_stdin_is_terminal", lambda: True)
    monkeypatch.setattr(intake, "_console_answer", reader, raising=False)
    monkeypatch.setattr(cfkr_crypto, "records_lock", lambda wait=None: Spy())
    assert hostbind.main(["--manifest", str(signed), "bind", "acme-tok", "api.acme.example"]) == 0
    assert seen == [[]], "the question is asked before the lock is taken, never across it"


def test_a_caller_that_did_not_ask_first_is_asked_in_the_command(signed, home, monkeypatch, at_a_console, capsys):
    """cmd_bind itself never writes unasked: a caller that skipped ask_first is refused, or asked, there."""
    before = _tree(home)
    doc = json.loads(signed.read_text(encoding="utf-8"))
    ns = argparse.Namespace(manifest=str(signed), secret="acme-tok", hosts=["api.acme.example"], custom=False)
    assert hostbind.cmd_bind(doc, ns) == 1
    assert "needs a person at a real terminal" in capsys.readouterr().err and _tree(home) == before


# --- 2. the command line asks for the caller's name, as the module's own entry point does ------------------------------------

@pytest.mark.parametrize("argv", [["set-caller", "pmm"], ["allow-caller", "pmm"], ["revoke-caller", "pmm"]])
def test_the_command_line_asks_for_the_callers_name(home, monkeypatch, at_a_console, capsys, argv):
    from coreforged_mcp import cfmcp_cli
    callers = home / ".coreforged" / "keyring" / "callers.json"
    shown = at_a_console([None])
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "--quiet", "keyring", *argv])
    with pytest.raises(SystemExit) as stop:
        cfmcp_cli.main()
    assert stop.value.code == 1 and not callers.exists() and len(shown) == 1
    assert NO_ANSWER + "nothing was changed." in capsys.readouterr().err


# --- 3. the approved words -------------------------------------------------------------------------------------------------

@pytest.fixture
def ring(home, tmp_path):
    """A ring that holds k1 (OLD) for sparta, put there without a terminal, as a new key may be."""
    assert intake.main(["add", "k1", "--from-file", str(_file(tmp_path, "old.txt", OLD)), "--grant", "sparta"]) == 0
    return home


@pytest.fixture
def newer(tmp_path):
    return _file(tmp_path, "new.txt", NEW)


def test_the_replace_refusal_puts_the_command_on_its_own_line(ring, newer, capsys):
    capsys.readouterr()
    assert intake.main(["add", "k9", "--from-file", str(newer), "--grant", "sparta", "--service", "svc",
                        "--description", "two words", "--replace"]) == 1
    where = intake._quoted(str(newer))
    assert capsys.readouterr().err == (
        "error: --replace writes over a key already on the ring, so it needs a person at a real terminal, " + NOT_A_TERMINAL +
        f"    coreforged-mcp keyring add k9 --grant sparta --from-file {where} --service svc --description \"two words\" "
        "--replace\nIf 'k9' is a new key, leave out --replace. Nothing was read or stored.\n")


def test_the_put_back_refusal_has_the_same_layout(ring, newer, capsys):
    assert intake.main(["remove", "k1"]) == 0
    capsys.readouterr()
    assert intake.main(["add", "k1", "--from-file", str(newer), "--grant", "sparta"]) == 1
    where = intake._quoted(str(newer))
    assert capsys.readouterr().err == (
        "error: 'k1' was on this ring before and was removed, so putting it back needs a person at a real terminal, "
        + NOT_A_TERMINAL + f"    coreforged-mcp keyring add k1 --grant sparta --from-file {where}\n"
        "Nothing was read or stored.\n")


def test_the_two_name_prompts_say_not_the_key_itself(ring, newer, at_a_console, capsys):
    shown = at_a_console([None, None])
    assert intake.main(["add", "k1", "--from-file", str(newer), "--grant", "sparta", "--replace"]) == 1
    assert shown[0] == ("--replace writes over a key already on the ring. To go on, type the key's name, k1, not the key "
                        "itself, and press Enter. To stop, press Enter alone: ")
    assert intake.main(["remove", "k1"]) == 0
    assert intake.main(["add", "k1", "--from-file", str(newer), "--grant", "sparta"]) == 1
    assert shown[1] == ("'k1' was on this ring before. To put it back, type its name, k1, not the key itself, and press "
                        "Enter. To stop, press Enter alone: ")


def test_the_sign_control_prompt_repeats_the_guides_warning(home, at_a_console, capsys):
    shown = at_a_console([None])
    assert intake.main(["sign-control"]) == 1
    assert shown == ["Signing makes the KeyRing trust its control files exactly as they are now, whatever changed them. "
                     "Sign only right after a change you made yourself. To sign them, type sign and press Enter. To "
                     "stop, press Enter alone: "]


def test_the_caller_prompts(home, at_a_console):
    shown = at_a_console([None, None, None])
    for argv in (["set-caller", "pmm"], ["allow-caller", "pmm"], ["revoke-caller", "pmm"]):
        assert intake.main(argv) == 1
    assert shown == [
        "Type the caller's name, pmm, and press Enter to make it the KeyRing's default caller. To stop, press Enter alone: ",
        "Type the caller's name, pmm, and press Enter to let a launch that names it use its keys with no time limit. To "
        "stop, press Enter alone: ",
        "Type the caller's name, pmm, and press Enter to no longer let a launch that names it use its keys. To stop, press "
        "Enter alone: "]


@pytest.mark.parametrize("answer,line", [
    (None, "error: no answer could be read at the console, so nothing was changed. To go on, run the command again and "
           "type your answer when it asks.\n"),
    ("", "error: you stopped, so nothing was changed.\n"),
    ("other", "error: what you typed isn't 'pmm', so nothing was changed. To go on, run the command again and type it "
              "exactly as shown.\n")])
def test_the_three_answer_refusals_give_the_next_step(home, at_a_console, capsys, answer, line):
    at_a_console([answer])
    assert intake.main(["set-caller", "pmm"]) == 1
    assert capsys.readouterr().err == line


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
    (scan / ".env").write_text("ALPHA_API_" + "KEY=" + NEW + "\nBETA_API_" + "KEY=" + NEW + "-b\n", encoding="utf-8")
    names = sorted(s.keyring_name for s in mod.consolidate(mod.scan_directory(str(scan))))
    assert len(names) == 2, names

    def run():
        mod.cmd_consolidate(argparse.Namespace(dir=[str(scan)], verbose=False, dry_run=False, force=False))
    return names, run


def test_consolidates_two_lines_say_which_terminal_and_put_the_command_on_its_own_line(consolidating, tmp_path, capsys):
    (first, second), run = consolidating
    assert intake.main(["add", first, "--from-file", str(_file(tmp_path, "old.txt", OLD)), "--grant", "sparta"]) == 0
    assert intake.main(["add", second, "--from-file", str(_file(tmp_path, "old2.txt", OLD)), "--grant", "sparta"]) == 0
    assert intake.main(["remove", second]) == 0
    capsys.readouterr()
    run()
    out = capsys.readouterr().out
    assert (f"  Left as it is: {first} is already on your KeyRing, and consolidate never writes over a key. To replace it, "
            "run this yourself in PowerShell, cmd or macOS Terminal:\n"
            f"      coreforged-mcp keyring add {first} --prompt --grant CALLER --replace\n") in out
    assert (f"  Not added: {second} was on your KeyRing before and was removed, and consolidate never puts a key back. To "
            "put it back, run this yourself in PowerShell, cmd or macOS Terminal:\n"
            f"      coreforged-mcp keyring add {second} --prompt --grant CALLER\n") in out


def test_a_missing_list_is_refused_in_the_approved_words_and_re_signing_starts_it_again_empty(file_backend, ring, newer,
                                                                                                capsys):
    control_signing.resign(require_terminal=False)  # the KeyRing's signing is set up, as after its first run
    assert intake.main(["remove", "k1"]) == 0
    record = ring / ".coreforged" / "keyring" / "held_names.json"
    record.unlink()  # taken away while the KeyRing holds its signature
    capsys.readouterr()
    assert intake.main(["add", "k1", "--from-file", str(newer), "--grant", "sparta"]) == 1
    assert capsys.readouterr().err == (
        f"error: the KeyRing's list of removed keys ({record}) is missing, so it can't tell which keys were removed. "
        "Re-signing starts the list again, empty, so any key removed earlier can then be added back without the "
        "KeyRing asking you. If you didn't delete it, close your AI apps first. Then run this yourself "
        "at a terminal:\n    coreforged-mcp keyring sign-control\n")
    # The words say the list starts again, empty. From the code: re-signing signs only the files that are there, so the
    # missing list has no signature afterwards and reads as no removed names (the first removal makes and signs it).
    control_signing.resign(require_terminal=False)
    assert _held().removed() == frozenset()
    assert intake.main(["add", "k1", "--from-file", str(newer), "--grant", "sparta"]) == 0, "the list forgot k1"


def test_an_unreadable_list_is_refused_in_the_approved_words(file_backend, ring, newer, capsys):
    control_signing.resign(require_terminal=False)
    assert intake.main(["remove", "k1"]) == 0
    record = ring / ".coreforged" / "keyring" / "held_names.json"
    record.write_text("{ not a list of names", encoding="utf-8")
    control_signing.resign(require_terminal=False)  # signed as it is now, so it verifies and fails only to parse
    capsys.readouterr()
    assert intake.main(["add", "k1", "--from-file", str(newer), "--grant", "sparta"]) == 1
    assert capsys.readouterr().err == (
        f"error: the KeyRing's list of removed keys ({record}) could not be read, so it can't tell which keys were "
        "removed. If you edited it, undo the edit, then run this yourself at a terminal:\n"
        "    coreforged-mcp keyring sign-control\n")


def _deny_the_list(monkeypatch):
    def denied(*a, **k):
        raise PermissionError("denied")
    monkeypatch.setattr(_held(), "_write", denied)


def test_the_removal_warning_says_what_changes_and_how_to_finish(ring, monkeypatch, capsys):
    capsys.readouterr()
    _deny_the_list(monkeypatch)
    assert intake.main(["remove", "k1"]) == 0, "the removal itself goes through"
    assert ("warning: 'k1' is removed. If it is ever added back, the KeyRing won't ask you first, because its list of "
            "removed keys could not be updated: PermissionError\nTo finish, run the same command again:\n"
            "    coreforged-mcp keyring remove k1\n") in capsys.readouterr().err


def test_the_put_back_warning_says_what_happens_next(ring, newer, monkeypatch, at_a_console, capsys):
    assert intake.main(["remove", "k1"]) == 0
    capsys.readouterr()
    at_a_console(["k1"])
    _deny_the_list(monkeypatch)
    assert intake.main(["add", "k1", "--from-file", str(newer), "--grant", "sparta"]) == 0, "the key is stored"
    assert ("warning: the key is stored. The next time 'k1' is changed, the KeyRing will ask you to type its name at a "
            "terminal, because its list of removed keys could not be updated: PermissionError\n") in capsys.readouterr().err


# --- 4. a repeated remove finishes the list ----------------------------------------------------------------------------------

def test_a_second_remove_writes_the_name_onto_the_list_the_first_could_not(ring, newer, monkeypatch, capsys):
    held = _held()
    real = held._write
    _deny_the_list(monkeypatch)
    assert intake.main(["remove", "k1"]) == 0
    capsys.readouterr()
    assert held.removed() == frozenset(), "the first run could not write the list"
    assert intake.main(["add", "k1", "--from-file", str(newer), "--grant", "sparta"]) == 0, "so a put-back asked nothing"
    assert intake.main(["remove", "k1"]) == 0 and held.removed() == frozenset()  # (off the ring again, still unwritable)
    capsys.readouterr()
    monkeypatch.setattr(held, "_write", real)
    assert intake.main(["remove", "k1"]) == 0
    captured = capsys.readouterr()
    assert captured.out == f"'k1' was already off the KeyRing. It is now on the KeyRing's list of removed keys: {held.path()}\n"
    assert held.removed() == frozenset({"k1"})
    assert intake.main(["add", "k1", "--from-file", str(newer), "--grant", "sparta"]) == 1, "now a put-back needs a terminal"
    assert "needs a person at a real terminal" in capsys.readouterr().err
    assert intake.main(["remove", "k1"]) == 1, "a name the list already holds is refused as before"
    assert "'k1' is not on the KeyRing; nothing was removed." in capsys.readouterr().err


def test_a_name_the_ring_never_held_is_not_written_onto_the_list(ring, capsys):
    capsys.readouterr()
    assert intake.main(["remove", "k-typo"]) == 1
    assert "'k-typo' is not on the KeyRing; nothing was removed." in capsys.readouterr().err
    assert _held().removed() == frozenset() and not (ring / ".coreforged" / "keyring" / "held_names.json").exists()


def test_a_second_remove_that_cannot_write_the_list_either_says_to_run_it_again(ring, monkeypatch, capsys):
    _deny_the_list(monkeypatch)
    assert intake.main(["remove", "k1"]) == 0
    capsys.readouterr()
    assert intake.main(["remove", "k1"]) == 1
    assert capsys.readouterr().err == (
        "error: 'k1' was already removed, but the KeyRing's list of removed keys could not be updated: PermissionError\n"
        "To finish, run the same command again:\n    coreforged-mcp keyring remove k1\n")

from remove_console import a_person_at_the_terminal_for_remove  # noqa: E402,F401  (autouse: stands in for the person `keyring remove` asks)
