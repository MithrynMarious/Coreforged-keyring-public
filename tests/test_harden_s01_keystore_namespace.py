"""S-01: the keystore service and account names are overridable by env, so a self-check or test can
use a throwaway namespace and never touch the real KeyRing key on the machine it runs on (the
Keychain and Secret Service are system-wide, not isolated by HOME). Defaults are unchanged."""
import importlib.util
import sys
from pathlib import Path

KEYRING_DIR = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"


def _load_keystore_fresh(name):
    if str(KEYRING_DIR) not in sys.path:
        sys.path.insert(0, str(KEYRING_DIR))
    spec = importlib.util.spec_from_file_location(name, KEYRING_DIR / "cfkr_keystore.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_defaults_are_the_real_names(monkeypatch):
    monkeypatch.delenv("COREFORGED_KEYSTORE_SERVICE", raising=False)
    monkeypatch.delenv("COREFORGED_KEYSTORE_ACCOUNT", raising=False)
    ks = _load_keystore_fresh("_ks_default_names")
    assert ks._SERVICE == "coreforged-keyring"
    assert ks.MASTER_KEY_ACCOUNT == "master_key"


def test_env_overrides_the_service_and_account(monkeypatch):
    monkeypatch.setenv("COREFORGED_KEYSTORE_SERVICE", "coreforged-keyring-selftest")
    monkeypatch.setenv("COREFORGED_KEYSTORE_ACCOUNT", "selftest_master_key")
    ks = _load_keystore_fresh("_ks_override_names")
    assert ks._SERVICE == "coreforged-keyring-selftest"
    assert ks.MASTER_KEY_ACCOUNT == "selftest_master_key", "a check can point the keystore at a throwaway namespace"
