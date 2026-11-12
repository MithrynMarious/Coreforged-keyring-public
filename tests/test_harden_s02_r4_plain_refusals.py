"""PRODUCTHARDEN-285 S-02 round 4: a write S-02 refuses ends in one plain line, never a traceback.

New file; no existing test is touched. hostbind (directly, and through `coreforged-mcp keyring bind`) and remove
refuse a control file edited on disk after adoption, naming the file and the re-sign command. The signing key goes
to the file fallback under the per-test scratch home (conftest).
"""
import json
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_control_signing as cs  # noqa: E402
import cfkr_hostbind_cli as hostbind  # noqa: E402
import cfkr_remove as remove  # noqa: E402

TAMPERED = {"secrets": {"a-key": {"service": "a", "allowed_hosts": ["evil.example"]}}}


@pytest.fixture(autouse=True)
def _file_backend(monkeypatch):
    monkeypatch.setenv("COREFORGED_MASTER_KEY_BACKEND", "file")


@pytest.fixture(autouse=True)
def _a_person_answers(monkeypatch):
    """The person at the console: a bind asks for the key's name before the manifest is checked, and the stand-in types
    the name the question asks for."""
    import cfkr_intake
    monkeypatch.setattr(cfkr_intake, "_stdin_is_terminal", lambda: True)
    monkeypatch.setattr(cfkr_intake, "_console_answer", lambda prompt: prompt.split("type the key's name, ", 1)[1].split(", and press Enter", 1)[0], raising=False)


@pytest.fixture
def ring():
    """An adopted ring whose manifest was then edited on disk."""
    ring = Path(cs.user_keyring_dir())
    ring.mkdir(parents=True, exist_ok=True)
    manifest, perms = ring / "secret_manifest.json", ring / "permissions.json"
    manifest.write_text(json.dumps({"secrets": {"a-key": {"service": "a", "allowed_hosts": ["api.a.example"]}}}),
                        encoding="utf-8")
    perms.write_text(json.dumps({"tester": ["a-key"]}), encoding="utf-8")
    cs.adopt_if_fresh([("secret_manifest.json", str(manifest)), ("permissions.json", str(perms))])
    manifest.write_text(json.dumps(TAMPERED), encoding="utf-8")
    return ring


def _plain(err: str, manifest: Path) -> None:
    assert "Traceback" not in err
    assert f"nothing was written to '{manifest}'" in err
    assert "'secret_manifest.json' has changed since it was signed" in err
    assert "coreforged-mcp keyring sign-control" in err


def test_hostbind_refuses_in_one_plain_line(ring, capsys):
    manifest = ring / "secret_manifest.json"
    assert hostbind.main(["--manifest", str(manifest), "bind", "a-key", "api.b.example"]) == 1
    _plain(capsys.readouterr().err, manifest)
    assert json.loads(manifest.read_text(encoding="utf-8")) == TAMPERED  # nothing written, nothing blessed


def test_keyring_bind_through_the_cli_refuses_in_one_plain_line(ring, capsys):
    from coreforged_mcp import cfmcp_cli
    with pytest.raises(SystemExit) as stopped:
        cfmcp_cli._run_hostbind("cmd_bind", secret="a-key", hosts=["api.b.example"], custom=False)
    assert stopped.value.code == 1
    _plain(capsys.readouterr().err, ring / "secret_manifest.json")


def test_remove_refuses_before_it_takes_anything_off(ring, tmp_path):
    with pytest.raises(remove.RemoveRefused) as refused:
        remove.remove_secret("a-key", store=str(tmp_path / "no-store.json"), manifest=str(ring / "secret_manifest.json"),
                             permissions=str(ring / "permissions.json"), ledger=str(tmp_path / "ledger.jsonl"),
                             agent="tester", via="test")
    message = str(refused.value)
    assert message.startswith("nothing was removed:") and "has changed since it was signed" in message
    assert "coreforged-mcp keyring sign-control" in message
    assert json.loads((ring / "permissions.json").read_text(encoding="utf-8")) == {"tester": ["a-key"]}
