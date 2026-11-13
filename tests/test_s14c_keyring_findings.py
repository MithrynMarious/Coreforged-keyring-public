"""The S-14 judges' findings: whom the key file is granted to, the order of its first byte, the writers' lock, the
scrub's short forms, and the boundaries the judges' mutants moved.

Safety: HOME, USERPROFILE, APPDATA, LOCALAPPDATA and the keystore folder point at tmp_path, asserted before each call.
icacls is a stand-in that records its command and runs nothing. Every value is a fake marked for the key scanner, and
checks use any() or hashes, so a failure shows no value. No file is made in a package or plugin folder.
"""
import base64
import importlib.util
import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_cli_bridge as cli_bridge  # noqa: E402
import cfkr_crypto as crypto  # noqa: E402
import cfkr_hostbind_cli as hostbind  # noqa: E402
import cfkr_intake as intake  # noqa: E402
import cfkr_notes as notes  # noqa: E402

FAKE_KEY = b"czE0Yy1mYWtlLW1hc3Rlci1rZXktMDAwMDAwMDAwMDAw"  # pragma: allowlist secret
ALPHA = "S14C-FAKE-VALUE-ALPHA-0001"  # pragma: allowlist secret
GAMMA = "S14C-FAKE-VALUE-GAMMA-0003"  # pragma: allowlist secret
SHORT = "s3cr3t"  # pragma: allowlist secret


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    for var in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        monkeypatch.setenv(var, str(h))
    monkeypatch.setenv("COREFORGED_KEYSTORE_DIR", str(tmp_path / "ks"))
    for var in ("KEYRING_SECRET_STORE", "COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER"):
        monkeypatch.delenv(var, raising=False)
    assert Path(os.path.expanduser("~")).resolve().is_relative_to(tmp_path.resolve())
    return h


@pytest.fixture
def key_crypto(home, tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("_s14c_cfkr_crypto", PLUGIN / "cfkr_crypto.py")
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "_s14c_cfkr_crypto", mod)
    spec.loader.exec_module(mod)
    assert Path(mod._master_key_path()).resolve().is_relative_to(tmp_path.resolve())
    monkeypatch.setattr(mod, "_WINDOWS", True, raising=False)
    return mod


@pytest.fixture
def icacls(monkeypatch):
    events = []

    def run(cmd, *args, **kwargs):
        assert isinstance(cmd, (list, tuple)) and cmd and cmd[0] == "icacls", "only icacls is started here"
        events.append(("icacls", list(cmd)))
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(subprocess, "run", run)
    return events


@pytest.mark.skipif(os.name != "nt", reason="the process token's SID is Windows'")
@pytest.mark.parametrize("username", ["Authenticated Users", "INTERACTIVE"])
def test_the_key_file_is_granted_to_the_tokens_own_sid_never_to_username(username, key_crypto, icacls, monkeypatch):
    monkeypatch.setenv("USERNAME", username)

    key_crypto._write_key_file(FAKE_KEY)

    (cmd,) = [c for kind, c in icacls if kind == "icacls"]
    grant = cmd[cmd.index("/grant:r") + 1]
    assert grant.startswith("*S-1-5-") and grant.endswith(":(F)"), "the grant names a SID"
    assert username not in " ".join(cmd), "the launch environment chose whom the key file is granted to"
    assert cmd[cmd.index("/remove") + 1:] == ["*S-1-1-0", "*S-1-5-32-545"], "Everyone and Users go by SID"


def test_the_key_reaches_the_file_only_after_icacls(key_crypto, icacls, monkeypatch):
    monkeypatch.setattr(key_crypto, "_windows_user", lambda: "*S-1-5-21-0-0-0-1000", raising=False)
    monkeypatch.setenv("USERNAME", "s14c-user")
    real_fdopen = os.fdopen

    class Recording:
        def __init__(self, f):
            self._f = f

        def write(self, data):
            icacls.append(("write", None))
            return self._f.write(data)

        def __getattr__(self, name):
            return getattr(self._f, name)

        def __enter__(self):
            self._f.__enter__()
            return self

        def __exit__(self, *exc):
            return self._f.__exit__(*exc)

    monkeypatch.setattr(os, "fdopen", lambda fd, *a, **k: Recording(real_fdopen(fd, *a, **k)))
    key_crypto._write_key_file(FAKE_KEY)
    monkeypatch.undo()

    assert [kind for kind, _ in icacls] == ["icacls", "write"], "the key was handed to the file before icacls ran"


def _ring(home) -> Path:
    ring = home / ".coreforged" / "keyring"
    ring.mkdir(parents=True, exist_ok=True)
    crypto.update_store(str(ring / ".secrets.json"), {"alpha": ALPHA})
    (ring / "secret_manifest.json").write_text(json.dumps(
        {"secrets": {"alpha": {"service": "svc-a", "description": "the first"}}}, indent=2), encoding="utf-8")
    (ring / "permissions.json").write_text(json.dumps({"solo": ["alpha"], "_default": []}, indent=2),
                                           encoding="utf-8")
    return ring


@pytest.fixture
def ring(home, monkeypatch):
    monkeypatch.setattr(crypto, "_restrict_file_permissions", lambda path: None)
    monkeypatch.setattr(crypto, "_restrict_or_raise", lambda path: None, raising=False)
    monkeypatch.setattr(crypto, "_LOCK_POLL", 0.01)
    assert Path(crypto._master_key_path()).resolve().is_relative_to(Path(home).parent.resolve())
    return _ring(home)


def _held() -> bool:
    try:
        with crypto.records_lock(wait=0):
            return False
    except crypto.StoreWriteRefused:
        return True


def _watch_writes(monkeypatch, module, name):
    seen = []
    real = getattr(module, name)

    def write(path, doc, *args, **kwargs):
        seen.append((os.path.basename(path), _held()))
        return real(path, doc, *args, **kwargs)

    monkeypatch.setattr(module, name, write)
    return seen


def test_adds_write_back_is_committed_under_the_records_lock(ring, monkeypatch):
    seen = _watch_writes(monkeypatch, intake, "_write_json")
    monkeypatch.setattr(intake, "_require_terminal", lambda flag: None)
    monkeypatch.setattr(intake, "_prompt_hidden", lambda name, declared: GAMMA)

    assert intake.main(["add", "gamma", "--grant", "solo", "--prompt"]) == 0

    assert {name for name, _ in seen} >= {"secret_manifest.json", "permissions.json"}
    assert all(held for _, held in seen), "a record was written without the lock"


def test_a_caller_command_writes_under_the_records_lock(ring, monkeypatch):
    monkeypatch.setattr(intake, "_gate_a_replace", lambda *a, **k: None)  # a person at a terminal types the key's name
    monkeypatch.setattr(intake, "_ask_typed", lambda *a, **k: None)  # and the typed answer the other commands ask for
    seen = _watch_writes(monkeypatch, intake, "_write_json")
    monkeypatch.setattr(intake, "_require_terminal", lambda what: None)  # set-caller asks for a real terminal

    assert intake.main(["set-caller", "solo"]) == 0

    assert seen and all(held for _, held in seen), "the caller file was written without the lock"


def test_hostbind_binds_under_the_records_lock(ring, monkeypatch):
    monkeypatch.setattr(intake, "_stdin_is_terminal", lambda: True)  # a bind asks for a real terminal and the key's name
    monkeypatch.setattr(intake, "_console_answer", lambda prompt: "alpha", raising=False)  # and a person types it
    seen = _watch_writes(monkeypatch, hostbind, "_save")

    assert hostbind.main(["--manifest", str(ring / "secret_manifest.json"), "bind", "alpha", "api.example.test"]) == 0

    assert seen and all(held for _, held in seen), "the manifest was bound without the lock"


def _run_cli_output(monkeypatch, tmp_path, secret, printed):
    for name, stand_in in (("_check_command_allowed", lambda *a, **k: None),
                           ("_launch_argv", lambda command, cfg, wd: (command, None, None)),
                           ("_build_env", lambda cfg, s: {}), ("_windows_env_pins", lambda env: env),
                           ("_companion_env", lambda *a, **k: {}),
                           ("_run_bounded", lambda argv, env, wd, timeout, stdin: (0, printed.encode(), b"", False))):
        monkeypatch.setattr(cli_bridge, name, stand_in)
    return cli_bridge.run_cli({}, secret, ["acme", "status"], working_dir=str(tmp_path))["stdout"]


@pytest.mark.parametrize("wrapped", [b"Basic " + base64.b64encode(b"user:" + SHORT.encode()),
                                     base64.b64encode(b"Bearer " + SHORT.encode()),
                                     base64.urlsafe_b64encode(b"Authorization: Basic " + SHORT.encode())],
                         ids=["basic", "bearer", "urlsafe-header"])
def test_a_short_secret_inside_base64_after_a_prefix_is_cut(wrapped, monkeypatch, tmp_path):
    out = _run_cli_output(monkeypatch, tmp_path, SHORT, "auth " + wrapped.decode() + " done")
    runs = [r for r in cli_bridge._BASE64_RUN.findall(out)]
    assert not any(SHORT.encode() in base64.b64decode(r.replace("-", "+").replace("_", "/") + "===")
                   for r in runs if len(r) >= 8), "a base64 run that decodes to the fake secret survived"


def test_the_routes_cut_a_short_secrets_whole_forms():
    needles = cli_bridge._route_needles(SHORT)
    text = " ".join(sorted(cli_bridge._whole_forms(SHORT)))
    assert not any(form in cli_bridge._scrub(text, needles) for form in cli_bridge._whole_forms(SHORT))


def test_a_short_sensitive_json_field_is_cut(monkeypatch, tmp_path):
    secret = json.dumps({"type": "acme", "client_secret": "abc123"})  # pragma: allowlist secret
    out = _run_cli_output(monkeypatch, tmp_path, secret, 'client_secret="abc123"')  # pragma: allowlist secret
    assert "abc123" not in out  # pragma: allowlist secret


def test_a_proxied_plugin_keeps_its_proxy_and_system_variables(monkeypatch):
    from coreforged_mcp import cfmcp_gateway as gw
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example.test:3128")
    monkeypatch.setenv("SYSTEMROOT", os.environ.get("SYSTEMROOT", "C:\\Windows"))
    env = gw._proxy_env({"env": {}})
    assert env.get("HTTPS_PROXY") == "http://proxy.example.test:3128" and "SYSTEMROOT" in {k.upper() for k in env}


def test_a_nine_to_twelve_character_base64_form_is_cut():
    raw = b"eightbyt"  # 8 bytes: its base64 is 12 characters, 11 unpadded, above the 9-character floor
    forms = cli_bridge._b64_embedded_forms(raw)
    assert base64.b64encode(raw).decode() in forms and base64.b64encode(raw).decode().rstrip("=") in forms


def test_the_note_cap_is_two_thousand_characters(tmp_path, monkeypatch):
    folder = tmp_path / "home" / ".coreforged"
    monkeypatch.setattr(notes, "_COREFORGED_DIR", str(folder))
    monkeypatch.setattr(notes, "NOTES_PATH", str(folder / "KEYRING_NOTES.md"))
    assert Path(notes.NOTES_PATH).resolve().is_relative_to(tmp_path.resolve())
    notes.add_section("acme", ["acme-api-key"])
    assert notes.append_to_section("acme", "Gotchas", "x" * 2000) is True
    with pytest.raises(ValueError):
        notes.append_to_section("acme", "Gotchas", "y" * 2001)
