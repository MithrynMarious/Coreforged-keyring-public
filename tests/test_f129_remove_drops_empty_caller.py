"""keyring remove drops a caller it leaves with no keys (1.4.1, finding F-129).

After the only key granted to a caller was removed, permissions.json still held `"<caller>": []`, and no command removes a
caller. Both doors share cfkr_remove.remove_secret: the command (`coreforged-mcp keyring remove`, which cfkr_intake.cmd_remove
runs) and the keyring_remove_secret tool. A caller left with no keys is now dropped in the same write that takes the key out
of the grants, and each door says so once.

An unlisted caller reads the `_default` entry (cfkr_server._check_permission), and a listed one reads its own, so dropping a
caller whose list is empty is the same as leaving it only while `_default` grants nothing. The caller stays when `_default`
grants anything, or the removal would give it keys it did not have.

Every test runs under a scratch HOME with fabricated values.
"""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

# The KeyRing and a tool call need these loaded at collection (test_up265_s06_remove.py does the same).
import cryptography.fernet  # noqa: F401
import mcp.server.fastmcp  # noqa: F401

SRC = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp"
PLUGIN = SRC / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_crypto as crypto  # noqa: E402
import cfkr_intake as intake  # noqa: E402
import cfkr_remove  # noqa: E402

A, B = "F129-VALUE-A-0001", "F129-VALUE-B-0002"
STORE = {"alpha": A, "beta": B}
MANIFEST = {"secrets": {"alpha": {"service": "svc-a", "description": "the first"},
                        "beta": {"service": "svc-b", "description": "the second"}}}
ONE_LINE = "removed the caller left with no keys: {}"
MANY_LINE = "removed the callers left with no keys: {}"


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


def _build(home, permissions: dict) -> Path:
    ring = _ring(home)
    ring.mkdir(parents=True, exist_ok=True)
    crypto.update_store(str(ring / ".secrets.json"), STORE)
    (ring / "secret_manifest.json").write_text(json.dumps(MANIFEST, indent=2), encoding="utf-8")
    (ring / "permissions.json").write_text(json.dumps(permissions, indent=2), encoding="utf-8")
    return ring


def _grants(ring: Path) -> dict:
    return json.loads((ring / "permissions.json").read_text(encoding="utf-8"))


def _remove(name: str) -> int:
    return intake.main(["remove", name])


def _served_as(monkeypatch, caller: str):
    """The KeyRing server, launched as ``caller``, after the ring exists."""
    monkeypatch.setenv("COREFORGED_CALLER", caller)
    return _load(PLUGIN / "cfkr_server.py", f"_f129_server_{caller}")


# --- the command ----------------------------------------------------------------------------------------------------

def test_the_command_drops_a_caller_whose_only_key_it_removed_and_says_so_in_one_line(home, capsys):
    ring = _build(home, {"solo": ["alpha"], "pair": ["alpha", "beta"], "other": ["beta"], "idle": [], "_default": []})
    assert _remove("alpha") == 0
    out = capsys.readouterr().out
    assert "removed its grants to: pair, solo" in out
    assert ONE_LINE.format("solo") in out.splitlines()
    assert out.count("left with no keys") == 1
    assert _grants(ring) == {"pair": ["beta"], "other": ["beta"], "idle": [], "_default": []}, (
        "solo is gone; pair keeps beta; idle was empty before and held nothing, so it is not this removal's to drop")


def test_several_callers_left_with_no_keys_share_the_one_line(home, capsys):
    ring = _build(home, {"zed": ["alpha"], "ann": ["alpha"], "keep": ["alpha", "beta"], "_default": []})
    assert _remove("alpha") == 0
    out = capsys.readouterr().out
    assert MANY_LINE.format("ann, zed") in out.splitlines() and out.count("left with no keys") == 1
    assert _grants(ring) == {"keep": ["beta"], "_default": []}


def test_a_caller_that_still_has_a_key_stays_and_the_line_is_not_printed(home, capsys):
    ring = _build(home, {"pair": ["alpha", "beta"], "_default": []})
    assert _remove("alpha") == 0
    assert "left with no keys" not in capsys.readouterr().out
    assert _grants(ring) == {"pair": ["beta"], "_default": []}


def test_a_removal_no_caller_held_leaves_the_grants_file_alone(home, capsys, monkeypatch):
    ring = _build(home, {"idle": [], "other": ["alpha"], "_default": []})
    before = (ring / "permissions.json").read_bytes()
    written = []
    real = cfkr_remove._write_json
    monkeypatch.setattr(cfkr_remove, "_write_json", lambda path, doc: written.append(path) or real(path, doc))
    assert _remove("beta") == 0  # on the ring, granted to nobody
    assert "left with no keys" not in capsys.readouterr().out
    assert (ring / "permissions.json").read_bytes() == before
    assert not [p for p in written if p.endswith("permissions.json")]


def test_the_gateway_command_prints_the_same_line(home, monkeypatch, capsys):
    ring = _build(home, {"solo": ["alpha"], "_default": []})
    cli = _load(SRC / "cfmcp_cli.py", "_f129_cli")
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "keyring", "remove", "alpha"])
    cli.main()
    assert ONE_LINE.format("solo") in capsys.readouterr().out.splitlines()
    assert _grants(ring) == {"_default": []}


def test_a_dropped_caller_can_be_granted_a_key_again(home, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(intake, "_gate_a_replace", lambda *a, **k: None)  # a person at a terminal types the key's name
    monkeypatch.setattr(intake, "_ask_typed", lambda *a, **k: None)  # and the typed answer the other commands ask for
    ring = _build(home, {"solo": ["alpha"], "_default": []})
    assert _remove("alpha") == 0
    value = tmp_path / "value.txt"
    value.write_text(A, encoding="utf-8")
    assert intake.main(["add", "alpha", "--from-file", str(value), "--grant", "solo"]) == 0
    assert _grants(ring) == {"_default": [], "solo": ["alpha"]}


# --- the caller stays when dropping it would give it keys --------------------------------------------------------------

@pytest.mark.parametrize("fallback", [["beta"], ["*"], ["alpha", "beta"], "beta", {"beta": True}],
                         ids=["a name", "a wildcard", "the removed name and another", "text", "a map"])
def test_a_default_that_grants_anything_keeps_the_caller_with_its_empty_list(home, capsys, fallback):
    """An unlisted caller reads _default. This caller is listed with no keys, so dropping it would hand it _default's."""
    ring = _build(home, {"solo": ["alpha"], "_default": fallback})
    assert _remove("alpha") == 0
    assert "left with no keys" not in capsys.readouterr().out
    held = _grants(ring)
    assert held["solo"] == [] and "_default" in held


def test_the_caller_the_default_would_have_widened_still_cannot_use_a_key(home, monkeypatch):
    _build(home, {"solo": ["alpha"], "_default": ["beta"]})
    server = _served_as(monkeypatch, "solo")
    assert server._check_permission("solo", "beta") is False
    assert _remove("alpha") == 0
    assert server._check_permission("solo", "beta") is False, "the removal gave solo nothing"
    assert server._check_permission("stranger", "beta") is True, "while an unlisted caller still has _default's key"


def test_a_missing_default_counts_as_granting_nothing(home, capsys):
    ring = _build(home, {"solo": ["alpha"]})
    assert _remove("alpha") == 0
    assert ONE_LINE.format("solo") in capsys.readouterr().out.splitlines()
    assert _grants(ring) == {}


@pytest.mark.parametrize("reserved", ["_default", "default", "admin", "_admin"])
def test_a_reserved_principal_is_never_dropped(home, capsys, reserved):
    """None of the four is a caller a grant can go to (cfkr_intake._NOT_A_CALLER), so none is a caller left behind."""
    grants = {"solo": ["alpha"], "_default": []}
    grants[reserved] = ["alpha"]  # for "_default" this holds the removed name too, which the removal then empties
    ring = _build(home, grants)
    assert _remove("alpha") == 0
    out = capsys.readouterr().out
    assert _grants(ring)[reserved] == []
    assert ONE_LINE.format("solo") in out.splitlines() and out.count("left with no keys") == 1


def test_the_reserved_principals_are_the_ones_the_intake_refuses_a_grant_to():
    assert set(cfkr_remove._RESERVED) == set(intake._NOT_A_CALLER)


# --- one write, through the safe path ---------------------------------------------------------------------------------

def test_the_grants_are_written_once_and_the_dropped_caller_is_not_in_what_is_written(home, monkeypatch):
    ring = _build(home, {"solo": ["alpha"], "keep": ["alpha", "beta"], "_default": []})
    real, written = cfkr_remove._write_json, []

    def watch(path, doc):
        written.append((Path(path).name, json.loads(json.dumps(doc))))
        return real(path, doc)

    monkeypatch.setattr(cfkr_remove, "_write_json", watch)
    assert _remove("alpha") == 0
    assert [name for name, _ in written].count("permissions.json") == 1
    assert dict(written)["permissions.json"] == {"keep": ["beta"], "_default": []}
    assert _grants(ring) == {"keep": ["beta"], "_default": []}


def test_a_write_that_fails_leaves_the_grants_as_they_were_and_no_temp_file(home, monkeypatch, capsys):
    ring = _build(home, {"solo": ["alpha"], "_default": []})
    before = (ring / "permissions.json").read_bytes()
    real = crypto._replace

    def refuse_the_grants(source, destination):
        if str(destination).endswith("permissions.json"):
            raise OSError("the disk said no")
        return real(source, destination)

    monkeypatch.setattr(crypto, "_replace", refuse_the_grants)
    assert _remove("alpha") == 1
    assert "run the same command again to finish" in capsys.readouterr().err
    assert (ring / "permissions.json").read_bytes() == before, "solo is neither half-dropped nor emptied"
    assert not list(ring.glob("*.tmp"))

    monkeypatch.setattr(crypto, "_replace", real)
    assert _remove("alpha") == 0, "the same command finishes it"
    assert ONE_LINE.format("solo") in capsys.readouterr().out.splitlines()
    assert _grants(ring) == {"_default": []}


# --- the tool ---------------------------------------------------------------------------------------------------------

def test_the_tool_reports_the_callers_it_dropped_and_the_caller_that_asked_is_one_of_them(home, monkeypatch):
    ring = _build(home, {"solo": ["alpha"], "pair": ["alpha", "beta"], "_default": []})
    server = _served_as(monkeypatch, "solo")
    reply = server.keyring_remove_secret("alpha")
    assert reply == {"status": "removed", "secret": "alpha", "value_removed": True, "manifest_entry_removed": True,
                     "grants_removed": ["pair", "solo"], "callers_removed": ["solo"]}
    assert _grants(ring) == {"pair": ["beta"], "_default": []}
    assert server._check_permission("solo", "beta") is False


def test_the_tool_adds_nothing_to_its_reply_when_no_caller_is_left_empty(home, monkeypatch):
    _build(home, {"pair": ["alpha", "beta"], "_default": []})
    server = _served_as(monkeypatch, "pair")
    assert server.keyring_remove_secret("alpha") == {
        "status": "removed", "secret": "alpha", "value_removed": True, "manifest_entry_removed": True,
        "grants_removed": ["pair"]}


def test_the_tool_keeps_a_caller_the_default_would_widen(home, monkeypatch):
    ring = _build(home, {"solo": ["alpha"], "_default": ["beta"]})
    server = _served_as(monkeypatch, "solo")
    reply = server.keyring_remove_secret("alpha")
    assert reply["status"] == "removed" and "callers_removed" not in reply
    assert _grants(ring) == {"solo": [], "_default": ["beta"]}

from remove_console import a_person_at_the_terminal_for_remove  # noqa: E402,F401  (autouse: stands in for the person `keyring remove` asks)
