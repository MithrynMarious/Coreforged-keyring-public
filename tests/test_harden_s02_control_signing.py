"""PRODUCTHARDEN-285 S-02: the KeyRing signs its own control files and refuses an edited one.

New file -- no existing test is touched. The signing key uses S-01's keystore; these tests force the
file fallback (COREFORGED_MASTER_KEY_BACKEND=file), so the key and the signature registry live under
the per-test scratch home (conftest), never a real OS keystore. Control files are tmp_path files
passed as explicit targets, so the module is exercised without the server.
"""
import os
import sys

import pytest

PLUGIN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "src", "coreforged_mcp", "plugins", "keyring")
if PLUGIN not in sys.path:
    sys.path.insert(0, PLUGIN)

import cfkr_control_signing as cs  # noqa: E402


@pytest.fixture(autouse=True)
def _file_backend(monkeypatch):
    """The signing key goes to the file fallback under the scratch home, not a real OS keystore."""
    monkeypatch.setenv("COREFORGED_MASTER_KEY_BACKEND", "file")


def _write(path, text) -> str:
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return str(path)


# --- the states of the decision table --------------------------------------------------------------

def test_verify_is_a_noop_before_adoption(tmp_path):
    # No signing key and no registry: a fresh install / pre-adoption reads unsigned, no refusal.
    p = _write(tmp_path / "permissions.json", '{"default": []}')
    cs.verify(p, "permissions.json")


def test_adopt_then_verify_passes_and_a_tampered_file_is_refused(tmp_path):
    p = _write(tmp_path / "permissions.json", '{"alice": ["k1"]}')
    m = _write(tmp_path / "secret_manifest.json", '{"secrets": {}}')
    targets = [("permissions.json", p), ("secret_manifest.json", m)]
    assert cs.adopt_if_fresh(targets) == ["permissions.json", "secret_manifest.json"]
    cs.verify(p, "permissions.json")  # unchanged -> passes
    cs.verify(m, "secret_manifest.json")
    _write(tmp_path / "permissions.json", '{"alice": ["k1", "k2"]}')  # a grant added on disk
    with pytest.raises(cs.ControlFileRefused) as e:
        cs.verify(p, "permissions.json")
    assert "permissions.json" in str(e.value) and cs.RESIGN_COMMAND in str(e.value)


def test_adoption_is_once_only_no_silent_resign(tmp_path):
    p = _write(tmp_path / "permissions.json", "{}")
    targets = [("permissions.json", p)]
    assert cs.adopt_if_fresh(targets) == ["permissions.json"]
    assert cs.adopt_if_fresh(targets) is None  # already adopted -> never re-adopt silently


def test_an_unsigned_file_is_refused_after_adoption(tmp_path):
    p = _write(tmp_path / "permissions.json", "{}")
    cs.adopt_if_fresh([("permissions.json", p)])
    other = _write(tmp_path / "caller_aliases.json", '{"aliases": {}}')  # present but never signed
    with pytest.raises(cs.ControlFileRefused):
        cs.verify(other, "caller_aliases.json")


def test_a_missing_key_refuses_with_the_resign_command(tmp_path):
    p = _write(tmp_path / "permissions.json", "{}")
    cs.adopt_if_fresh([("permissions.json", p)])
    os.remove(cs._sign_key_file())  # the key is lost but the registry remains
    with pytest.raises(cs.ControlFileRefused) as e:
        cs.verify(p, "permissions.json")
    assert cs.RESIGN_COMMAND in str(e.value)


def test_a_removed_registry_is_an_anomaly_and_refuses(tmp_path):
    p = _write(tmp_path / "permissions.json", "{}")
    cs.adopt_if_fresh([("permissions.json", p)])
    os.remove(cs._registry_path())  # registry gone, key present -> refuse, never re-adopt
    with pytest.raises(cs.ControlFileRefused):
        cs.verify(p, "permissions.json")


# --- the terminal-only write ------------------------------------------------------------------------

def test_resign_needs_a_real_terminal(tmp_path):
    p = _write(tmp_path / "permissions.json", "{}")
    targets = [("permissions.json", p)]
    with pytest.raises(cs.ControlFileRefused):
        cs.resign(targets, require_terminal=True, is_terminal=lambda: False)
    assert cs.resign(targets, require_terminal=True, is_terminal=lambda: True) == ["permissions.json"]
    cs.verify(p, "permissions.json")


def test_the_signing_key_is_a_separate_account_from_the_master_key():
    import cfkr_keystore
    assert cs.SIGN_KEY_ACCOUNT != cfkr_keystore.MASTER_KEY_ACCOUNT


# --- carried S-01 LOW #1: the CLI's hidden prompt refuses on GetPassWarning -------------------------

def test_cli_read_secret_refuses_on_getpass_warning(monkeypatch):
    import getpass
    from coreforged_mcp import cfmcp_cli
    monkeypatch.delenv("COREFORGED_SHOW_TYPING", raising=False)

    def would_echo(prompt=""):
        import warnings
        warnings.warn("cannot control echo on this terminal", getpass.GetPassWarning)
        return "echoed-in-the-clear"

    monkeypatch.setattr(getpass, "getpass", would_echo)
    with pytest.raises(cfmcp_cli.SecretInputError):
        cfmcp_cli.read_secret("pw: ")
