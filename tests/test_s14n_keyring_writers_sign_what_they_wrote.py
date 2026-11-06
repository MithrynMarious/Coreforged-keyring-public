"""The KeyRing's own writers (the bind manifest's, intake's and removal's) sign the bytes they wrote, never what is on
disk: a file swapped in, or the old signed bytes put back, between a writer's replace and its signing is refused, and
the file on disk never verifies. A writer's own write, with nothing swapped, still reads back.

New file; no existing test is touched. The signing key goes to the file fallback under the per-test scratch home
(conftest), never a real OS keystore; every file here is a stand-in under that home.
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
import cfkr_intake as intake  # noqa: E402
import cfkr_remove as remove  # noqa: E402

WRITERS = [
    pytest.param(hostbind._save, "secret_manifest.json", id="bind-manifest"),
    pytest.param(intake._write_json, "permissions.json", id="intake"),
    pytest.param(remove._write_json, "permissions.json", id="removal"),
]
NEW = {"secrets": {"a-key": {"service": "a", "allowed_hosts": ["api.a.example"]}}}
OTHER = {"secrets": {"a-key": {"service": "a", "allowed_hosts": ["evil.example"]}}}


@pytest.fixture(autouse=True)
def _file_backend(monkeypatch):
    monkeypatch.setenv("COREFORGED_MASTER_KEY_BACKEND", "file")


def _adopted(identity: str) -> tuple[Path, bytes]:
    ring = Path(cs.user_keyring_dir())
    ring.mkdir(parents=True, exist_ok=True)
    path = ring / identity
    path.write_text(json.dumps({"secrets": {}}), encoding="utf-8")
    assert cs.adopt_if_fresh([(identity, str(path))]) == [identity]
    return path, path.read_bytes()


def _before_signing(monkeypatch, then):
    """Run ``then(path)`` after the writer's replace, just before it signs, as another program could."""
    real = cs.record_write

    def swapped(path, *data):
        then(Path(path))
        return real(path, *data)

    monkeypatch.setattr(cs, "record_write", swapped)


@pytest.mark.parametrize("writer,identity", WRITERS)
def test_a_file_swapped_in_before_the_signing_is_refused_and_never_verifies(writer, identity, monkeypatch):
    path, _ = _adopted(identity)
    _before_signing(monkeypatch, lambda target: target.write_text(json.dumps(OTHER), encoding="utf-8"))
    with pytest.raises((cs.ControlFileRefused, intake.IntakeError), match="changed on disk while it was being written"):
        writer(str(path), NEW)
    with pytest.raises(cs.ControlFileRefused):
        cs.verify(str(path), identity)


@pytest.mark.parametrize("writer,identity", WRITERS)
def test_the_old_signed_bytes_put_back_before_the_signing_never_verify_again(writer, identity, monkeypatch):
    path, old = _adopted(identity)
    _before_signing(monkeypatch, lambda target: target.write_bytes(old))
    with pytest.raises((cs.ControlFileRefused, intake.IntakeError), match="changed on disk while it was being written"):
        writer(str(path), NEW)
    with pytest.raises(cs.ControlFileRefused):
        cs.verify(str(path), identity)


@pytest.mark.parametrize("writer,identity", WRITERS)
def test_control_a_writers_own_write_reads_back(writer, identity):
    path, _ = _adopted(identity)
    writer(str(path), NEW)
    cs.verify(str(path), identity)
    assert json.loads(path.read_text(encoding="utf-8")) == NEW


def test_the_bind_command_says_the_change_was_written_when_the_manifest_changed_under_it(monkeypatch):
    path, _ = _adopted("secret_manifest.json")
    _before_signing(monkeypatch, lambda target: target.write_text(json.dumps(OTHER), encoding="utf-8"))
    with pytest.raises(cs.ControlFileRefused) as refused:
        hostbind._save(str(path), NEW)
    line = hostbind.refused_message(str(path), refused.value)
    assert "nothing was written" not in line
    assert line.startswith(f"error: your change was written to '{path}', but ")
    assert cs.RESIGN_COMMAND in line
