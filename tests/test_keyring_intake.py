"""Second-machine key intake for the product keyring (KEYRING-220 S-44).

`python -m coreforged_mcp.plugins.keyring.intake add NAME --from-file PATH --grant CALLER`
puts a machine's own key on its ring, encrypted, and grants it to the caller the gateway
is launched as. The value is never printed, logged or echoed. Every test runs under a
temp HOME, so the store, master key, manifest and permissions are scratch copies.
"""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

from checkout_fixtures import child_env

PLUGIN = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"
SRC_ROOT = PLUGIN.parents[2]  # the src/ dir: `-m coreforged_mcp...` from here runs the branch
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_intake as intake  # noqa: E402
import cli_adapter_fixtures as acme  # noqa: E402

VALUE ='{"type": "service_account", "private_key": "-----BEGIN PRIVATE KEY-----\\nDUMMYINTAKEVALUE0042\\n-----END PRIVATE KEY-----\\n"}'
MARK = "DUMMYINTAKEVALUE0042"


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
def keyfile(tmp_path):
    p = tmp_path / "incoming" / "key.json"
    p.parent.mkdir()
    p.write_text(VALUE + "\n", encoding="utf-8")
    return p


def _ring(home):
    return home / ".coreforged" / "keyring"


def _everything_written(home) -> str:
    ring = _ring(home)
    if not ring.exists():
        return ""
    return "".join(p.read_text(encoding="utf-8", errors="replace") for p in ring.rglob("*") if p.is_file())


def _server():
    spec = importlib.util.spec_from_file_location("_kr_intake_srv", PLUGIN / "cfkr_server.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_add_encrypts_records_and_grants_without_echoing(home, keyfile, capsys, monkeypatch):
    # The CLI service that uses the key is a built-in only the tests ship (cli_adapter_fixtures.py),
    # shaped as cloudsql was: the Magistrate's ruling of 2026-10-11 takes cloudsql out of the product.
    acme.ship(monkeypatch)
    monkeypatch.setenv(acme.MACHINE_ENV, "sparta")
    assert intake.main(["add", "sparta-sa-key", "--from-file", str(keyfile), "--grant", "sparta"]) == 0
    out = capsys.readouterr()
    assert MARK not in out.out + out.err
    assert "sparta-sa-key" in out.out and "granted 'sparta-sa-key' to 'sparta'" in out.out
    assert f"CLI service(s) that use it: {acme.SERVICE}" in out.out
    assert MARK not in _everything_written(home), "the store must be encrypted"
    manifest = json.loads((_ring(home) / "secret_manifest.json").read_text(encoding="utf-8"))
    assert manifest["secrets"]["sparta-sa-key"]["service"] == acme.SERVICE
    perms = json.loads((_ring(home) / "permissions.json").read_text(encoding="utf-8"))
    assert perms["sparta"] == ["sparta-sa-key"] and perms["_default"] == []
    # The server, started after intake, reads the same store, manifest and grants.
    srv = _server()
    assert srv._get_secret("sparta-sa-key") == VALUE
    monkeypatch.setenv("COREFORGED_CALLER", "sparta")
    assert srv._check_permission(srv._launch_caller(), "sparta-sa-key")
    assert acme.SERVICE in srv.keyring_list_available()["cli_services"]


@pytest.mark.parametrize("caller", ["default", "DEFAULT", "_default", "admin", "_admin", "*", "../x", "a b"])
def test_a_grant_goes_only_to_a_named_caller(home, keyfile, caller, capsys):
    assert intake.main(["add", "k1", "--from-file", str(keyfile), "--grant", caller]) == 1
    assert not _ring(home).exists() or not (_ring(home) / ".secrets.json").exists()
    assert MARK not in "".join(capsys.readouterr())


@pytest.mark.parametrize("name", ["*", "../evil", "a/b", "", ".hidden"])
def test_a_bad_secret_name_is_refused(home, keyfile, name):
    assert intake.main(["add", name, "--from-file", str(keyfile), "--grant", "sparta"]) == 1
    assert not (_ring(home) / ".secrets.json").exists()


def test_an_existing_key_needs_replace_and_keeps_its_binding(home, keyfile, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(intake, "_gate_a_replace", lambda *a, **k: None)  # a person at a terminal types the key's name
    monkeypatch.setattr(intake, "_ask_typed", lambda *a, **k: None)  # and the typed answer the other commands ask for
    assert intake.main(["add", "k1", "--from-file", str(keyfile), "--grant", "sparta"]) == 0
    manifest_path = _ring(home) / "secret_manifest.json"
    doc = json.loads(manifest_path.read_text(encoding="utf-8"))
    doc["secrets"]["k1"]["hosts"] = ["api.example.test"]
    manifest_path.write_text(json.dumps(doc), encoding="utf-8")
    newer = tmp_path / "newer.txt"
    newer.write_text("second-dummy-value-99", encoding="utf-8")
    assert intake.main(["add", "k1", "--from-file", str(newer), "--grant", "sparta"]) == 1
    assert "--replace" in capsys.readouterr().err
    assert intake.main(["add", "k1", "--from-file", str(newer), "--grant", "sparta", "--replace"]) == 0
    assert "replaced 'k1'" in capsys.readouterr().out
    assert _server()._get_secret("k1") == "second-dummy-value-99"
    assert json.loads(manifest_path.read_text(encoding="utf-8"))["secrets"]["k1"]["hosts"] == ["api.example.test"]


def test_other_keys_on_the_ring_survive(home, keyfile, tmp_path):
    other = tmp_path / "other.txt"
    other.write_text("other-dummy-value-77", encoding="utf-8")
    assert intake.main(["add", "k-other", "--from-file", str(other), "--grant", "ops"]) == 0
    assert intake.main(["add", "k1", "--from-file", str(keyfile), "--grant", "sparta"]) == 0
    srv = _server()
    assert srv._get_secret("k-other") == "other-dummy-value-77" and srv._get_secret("k1") == VALUE
    perms = json.loads((_ring(home) / "permissions.json").read_text(encoding="utf-8"))
    assert perms["ops"] == ["k-other"] and perms["sparta"] == ["k1"]


@pytest.mark.parametrize("content", [b"", b"   \n", b"\xff\xfe\x00bad", b"x" * (64 * 1024 + 1)],
                         ids=["empty", "blank", "not-utf8", "too-large"])
def test_an_unusable_file_is_refused_and_nothing_is_written(home, tmp_path, content, capsys):
    p = tmp_path / "bad.bin"
    p.write_bytes(content)
    assert intake.main(["add", "k1", "--from-file", str(p), "--grant", "sparta"]) == 1
    assert not _ring(home).exists()


def test_a_missing_file_is_refused(home, tmp_path):
    assert intake.main(["add", "k1", "--from-file", str(tmp_path / "nope.json"), "--grant", "sparta"]) == 1
    assert not _ring(home).exists()


def test_an_unreadable_store_is_refused_not_replaced(home, keyfile):
    ring = _ring(home)
    ring.mkdir(parents=True)
    store = ring / ".secrets.json"
    store.write_text('{"__coreforged_encrypted__": true, "v": 1, "data": "not-a-fernet-token"}', encoding="utf-8")
    before = store.read_bytes()
    assert intake.main(["add", "k1", "--from-file", str(keyfile), "--grant", "sparta"]) == 1
    assert store.read_bytes() == before


def test_a_corrupt_manifest_stops_intake_before_any_write(home, keyfile):
    ring = _ring(home)
    ring.mkdir(parents=True)
    (ring / "secret_manifest.json").write_text("{broken", encoding="utf-8")
    assert intake.main(["add", "k1", "--from-file", str(keyfile), "--grant", "sparta"]) == 1
    assert not (ring / ".secrets.json").exists() and not (ring / "permissions.json").exists()


def test_the_grant_follows_the_alias_the_server_uses(home, keyfile, capsys):
    ring = _ring(home)
    ring.mkdir(parents=True)
    (ring / "caller_aliases.json").write_text(json.dumps({"aliases": {"Sparta": "sparta@agentmail.to"}}),
                                              encoding="utf-8")
    assert intake.main(["add", "k1", "--from-file", str(keyfile), "--grant", "sparta"]) == 0
    assert "(the launch name 'sparta' maps to it)" in capsys.readouterr().out
    perms = json.loads((ring / "permissions.json").read_text(encoding="utf-8"))
    assert perms["sparta@agentmail.to"] == ["k1"] and "sparta" not in perms


def test_keyring_secret_store_is_honoured(home, keyfile, tmp_path, monkeypatch):
    store = tmp_path / "elsewhere" / "store.json"
    monkeypatch.setenv("KEYRING_SECRET_STORE", str(store))
    assert intake.main(["add", "k1", "--from-file", str(keyfile), "--grant", "sparta"]) == 0
    assert store.exists() and MARK not in store.read_text(encoding="utf-8")
    assert not (_ring(home) / ".secrets.json").exists()
    assert _server()._get_secret("k1") == VALUE


def test_the_module_runs_as_documented(home, keyfile):
    # cwd=SRC_ROOT and child_env's PYTHONPATH, so `-m coreforged_mcp.plugins.keyring.intake` imports the
    # branch's module, not whatever coreforged-mcp is installed in site-packages (finding 5).
    env = child_env(home, drop=("KEYRING_SECRET_STORE",))
    proc = subprocess.run([sys.executable, "-m", "coreforged_mcp.plugins.keyring.intake", "add", "k1",
                           "--from-file", str(keyfile), "--grant", "sparta"],
                          capture_output=True, text=True, env=env, cwd=str(SRC_ROOT), timeout=120)
    assert proc.returncode == 0, proc.stderr
    assert "granted 'k1' to 'sparta'" in proc.stdout
    assert MARK not in proc.stdout + proc.stderr + _everything_written(home)


def test_the_module_refuses_an_oauth_user_credential_for_a_service_account_name(home, tmp_path):
    """The branch's intake validates a declared name. cf-ga4-credentials takes a service account
    key; an OAuth user credential (it carries a refresh token) is refused, the process exits 1,
    and nothing is written (finding 5). Run from SRC_ROOT so it is the branch's entry under test."""
    bad = tmp_path / "incoming" / "user.json"
    bad.parent.mkdir()
    bad.write_text(json.dumps({"type": "authorized_user", "client_id": "x.apps.googleusercontent.com",
                               "client_secret": "dummy", "refresh_token": "dummy-not-a-real-token"}),
                   encoding="utf-8")
    env = child_env(home, drop=("KEYRING_SECRET_STORE",))
    proc = subprocess.run([sys.executable, "-m", "coreforged_mcp.plugins.keyring.intake", "add",
                           "cf-ga4-credentials", "--from-file", str(bad), "--grant", "dam"],
                          capture_output=True, text=True, env=env, cwd=str(SRC_ROOT), timeout=120)
    assert proc.returncode == 1, proc.stdout
    assert not (_ring(home) / ".secrets.json").exists()
    assert "dummy-not-a-real-token" not in proc.stdout + proc.stderr + _everything_written(home)
