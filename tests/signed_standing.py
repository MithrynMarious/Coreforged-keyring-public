"""The home a real buyer has once a standing yes counts only when signed (S-14i item 4): the KeyRing's first run done,
and each standing yes signed as the gateway signs one it writes.

S-21's tests make homes of their own (test_s21_isolation's set_home, terminal_fixtures' home_of), so the shared
conftest fixture's set-up never reaches them. A test that needs a yes to count calls file_key once, then writes its
yes through write (or signs one it wrote with sign): the KeyRing's first run happens in that home if it hasn't yet,
signing the KeyRing's control files as they are, as a first run does, and the yes is signed after it.

Safety: the signing key is the KeyRing's own file fallback (COREFORGED_MASTER_KEY_BACKEND=file) inside the test's
home, which a child process the test starts inherits, so no keystore is read or written, and the key is never shown.
"""
import contextlib
import json
import os
import sys
from pathlib import Path

from checkout_fixtures import SRC


def file_key(monkeypatch) -> None:
    """The KeyRing's file fallback for the signing key, for the rest of the test and in any child it starts."""
    monkeypatch.setenv("COREFORGED_MASTER_KEY_BACKEND", "file")


def set_up(monkeypatch) -> None:
    """file_key, and the gateway's own writer of the standing yes run as it runs on a buyer's machine, whose KeyRing has
    had its first run: that first run happens in the yes's home just before the writer signs, if it hasn't yet. The
    writer, the signature and every check on them are the gateway's own."""
    file_key(monkeypatch)
    from coreforged_mcp import cfmcp_docked
    real = cfmcp_docked._sign_standing

    def after_the_first_run(path):
        first_run(Path(path).parent.parent)
        real(path)

    monkeypatch.setattr(cfmcp_docked, "_sign_standing", after_the_first_run)


def _signing():
    folder = str(SRC / "coreforged_mcp" / "plugins" / "keyring")
    if folder not in sys.path:
        sys.path.insert(0, folder)
    import cfkr_control_signing
    return cfkr_control_signing


@contextlib.contextmanager
def _at(home):
    """HOME and USERPROFILE at ``home`` while the signing runs, and as they were after."""
    saved = {name: os.environ.get(name) for name in ("HOME", "USERPROFILE")}
    os.environ["HOME"] = os.environ["USERPROFILE"] = str(home)
    try:
        yield
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def first_run(home) -> None:
    """The KeyRing's first run in ``home``, if it hasn't had one: its control files there signed as they are."""
    assert os.environ.get("COREFORGED_MASTER_KEY_BACKEND") == "file", "call file_key first: no keystore is touched"
    with _at(home):
        signing = _signing()
        assert Path(signing._registry_path()).resolve().is_relative_to(Path(home).resolve())
        before = signing._ADOPTED_IN_THIS_PROCESS
        try:
            signing.adopt_if_fresh()
        finally:
            signing._ADOPTED_IN_THIS_PROCESS = before


def sign(home) -> None:
    """agent_dock.json in ``home`` signed as the gateway signs a yes it writes, after the KeyRing's first run there."""
    first_run(home)
    from coreforged_mcp import cfmcp_docked
    with _at(home):
        cfmcp_docked._sign_standing(str(Path(home) / ".coreforged" / "agent_dock.json"))


def write(home, content) -> None:
    """agent_dock.json as ``content`` (bytes as they are, anything else as JSON), then signed (sign)."""
    path = Path(home) / ".coreforged" / "agent_dock.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if isinstance(content, bytes) else json.dumps(content).encode("utf-8"))
    sign(home)
