"""S-01 (Mark42 finding 1): neither keystore backend puts the key on the command line. The key goes
on stdin, so it can't be read from the process list (`ps`) while the call runs. subprocess is mocked,
so this runs on any platform without a real `security` or `secret-tool`."""
import importlib.util
import subprocess
import sys
import types
from pathlib import Path

KEYRING_DIR = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"
# A key that even begins with '-', to prove it is never mistaken for a flag and never lands in argv.
KEY = b"-Ab_cd0123456789-XYZ_abcDEF0123456789ghijklmn=="


def _load_keystore():
    if str(KEYRING_DIR) not in sys.path:
        sys.path.insert(0, str(KEYRING_DIR))
    spec = importlib.util.spec_from_file_location("_ks_argv", KEYRING_DIR / "cfkr_keystore.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _capture(monkeypatch):
    seen = {}

    def fake_run(argv, *args, **kwargs):
        seen["argv"] = list(argv)
        seen["input"] = kwargs.get("input")
        return types.SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    return seen


def test_keychain_set_keeps_the_key_off_argv(monkeypatch):
    ks = _load_keystore()
    seen = _capture(monkeypatch)
    ks._KeychainKeyStore().set("master_key", KEY)
    assert all(KEY.decode() not in str(a) for a in seen["argv"]), "the key must not appear in argv"
    assert KEY in (seen["input"] or b""), "the key is written on stdin"
    assert seen["argv"][:2] == ["security", "-i"], "uses `security -i`, which reads the command from stdin"


def test_secret_tool_set_keeps_the_key_off_argv(monkeypatch):
    ks = _load_keystore()
    seen = _capture(monkeypatch)
    ks._SecretToolKeyStore().set("master_key", KEY)
    assert all(KEY.decode() not in str(a) for a in seen["argv"]), "the key must not appear in argv"
    assert seen["input"] == KEY, "secret-tool reads the secret from stdin"
