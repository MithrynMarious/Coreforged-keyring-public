"""The decode pass's offsets and URL-safe runs, UTF-16LE needles, and the records' lock in oauth and consolidate.

- A base64 run is decoded at each of its four offsets, so a run that starts after a "/path/" prefix is still read;
  a URL-safe run's "-" and "_" are read as base64's own; and a needle is looked for in UTF-16LE too, as PowerShell's
  -EncodedCommand carries it.
- `keyring oauth` and `consolidate` write the records only while they hold the records' lock.

Safety: nothing is run and nothing leaves tmp_path: run_cli's program, the OAuth flow and the scan are stand-ins.
HOME and USERPROFILE point at tmp_path, every path is asserted inside it, every value is a fake marked for the key
scanner, and checks use any(), so a failure shows no value.
"""
import base64
import json
import os
import sys
import types
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_cli_bridge as cli_bridge  # noqa: E402
import cfkr_crypto as crypto  # noqa: E402
import cfkr_intake as intake  # noqa: E402

SECRET = "s3~~?x"  # pragma: allowlist secret  (6 characters: its base64 fragments fall under the floor)
CLIENT = json.dumps({"installed": {"client_id": "s14e-fake-client.apps.example.test",
                                   "client_secret": "s14e-fake-client-value"}})  # pragma: allowlist secret
REFRESH = "s14e-fake-refresh-value"  # pragma: allowlist secret


def _reveals(text: str, secret: str) -> bool:
    """Does any base64 run in ``text``, at any offset and in either alphabet, decode to the secret?"""
    for run in cli_bridge._BASE64_RUN.findall(text):
        standard = run.replace("-", "+").replace("_", "/").rstrip("=")
        for start in range(4):
            body = standard[start:]
            try:
                decoded = base64.b64decode(body + "=" * (-len(body) % 4))
            except ValueError:
                continue
            if secret.encode() in decoded or secret.encode("utf-16-le") in decoded:
                return True
    return False


def _run_cli(monkeypatch, tmp_path, printed: str) -> str:
    for name, stand_in in (("_check_command_allowed", lambda *a, **k: None),
                           ("_launch_argv", lambda command, cfg, wd: (command, None, None)),
                           ("_build_env", lambda cfg, s: {}), ("_windows_env_pins", lambda env: env),
                           ("_companion_env", lambda *a, **k: {}),
                           ("_run_bounded", lambda argv, env, wd, timeout, stdin: (0, printed.encode(), b"", False))):
        monkeypatch.setattr(cli_bridge, name, stand_in)
    out = cli_bridge.run_cli({}, SECRET, ["acme", "status"], working_dir=str(tmp_path))["stdout"]
    assert not any(n in printed for n in cli_bridge._route_needles(SECRET)), "only the decode pass can cut it"
    return out


@pytest.mark.parametrize("prefix", ["/abc/", "/path/", "/p/"], ids=["offset-1", "offset-2", "offset-3"])
def test_a_run_that_starts_after_a_path_prefix_is_still_read(prefix, monkeypatch, tmp_path):
    printed = "GET " + prefix + base64.b64encode(b"Bearer " + SECRET.encode()).decode() + " 200"
    assert _reveals(printed, SECRET), "the stand-in output carries the fake secret"
    assert not _reveals(_run_cli(monkeypatch, tmp_path, printed), SECRET)


def test_a_url_safe_run_holding_dash_or_underscore_is_read(monkeypatch, tmp_path):
    wrapped = base64.urlsafe_b64encode(b"Bearer " + SECRET.encode()).decode()
    assert "-" in wrapped or "_" in wrapped, "the stand-in run holds URL-safe characters"
    assert not _reveals(_run_cli(monkeypatch, tmp_path, "token=" + wrapped), SECRET)


def test_a_powershell_encoded_command_carrying_the_secret_is_cut(monkeypatch, tmp_path):
    encoded = base64.b64encode(("Write-Output '" + SECRET + "'").encode("utf-16-le")).decode()
    printed = "powershell -EncodedCommand " + encoded
    assert _reveals(printed, SECRET)
    assert not _reveals(_run_cli(monkeypatch, tmp_path, printed), SECRET)


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    for var in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        monkeypatch.setenv(var, str(h))
    monkeypatch.setenv("COREFORGED_KEYSTORE_DIR", str(tmp_path / "ks"))
    monkeypatch.setattr(crypto, "_LOCK_POLL", 0.01)
    assert Path(crypto.records_lock_path()).resolve().is_relative_to(tmp_path.resolve())
    return h


class _StandIn:
    """A declaration or a scanned slot: the fields the test names, and a short label for any other one."""

    def __init__(self, **fields):
        self.__dict__.update(fields)

    def __getattr__(self, name):
        return "s14e"


def _held() -> bool:
    try:
        with crypto.records_lock(wait=0):
            return False
    except crypto.StoreWriteRefused:
        return True


def test_oauth_writes_the_records_under_their_lock(home, monkeypatch):
    ring = home / ".coreforged" / "keyring"
    ring.mkdir(parents=True)
    (ring / "secret_manifest.json").write_text(json.dumps({"secrets": {}}), encoding="utf-8")
    (ring / "permissions.json").write_text(json.dumps({"solo": []}), encoding="utf-8")
    decl = _StandIn(validate=lambda value: value, service="google-ads", host="oauth2.example.test", typed=False)
    gads = types.SimpleNamespace(REFRESH_TOKEN="s14e-refresh", OAUTH_CLIENT="s14e-client", AUTH_ENDPOINT="",
                                 TOKEN_ENDPOINT="", ADS_SCOPE="", EXTRA_AUTH_PARAMS={}, declared=lambda name: decl)
    grant = types.SimpleNamespace(refresh_token=REFRESH, refresh_token_expires_in=None)
    seen = []

    def commit(store_target, changes, writes, entry, seed=None):
        assert all(Path(path).resolve().is_relative_to(home.resolve()) for path, _ in writes)
        seen.append(_held())

    monkeypatch.setattr(intake, "_google_ads", lambda: gads)
    monkeypatch.setattr(intake, "_intake_open", lambda name: None)
    monkeypatch.setattr(intake, "_require_terminal", lambda what: None)
    monkeypatch.setattr(intake, "_load_store", lambda path: {"s14e-client": CLIENT})
    monkeypatch.setattr(intake, "_present_consent", lambda no_browser: None)
    monkeypatch.setattr(intake, "oauth_loopback", types.SimpleNamespace(
        Provider=lambda **kwargs: None, run=lambda *a, **k: grant, FlowError=RuntimeError))
    monkeypatch.setattr(intake, "_commit", commit)
    args = types.SimpleNamespace(provider=intake._OAUTH_PROVIDERS[0], grant="solo", testing=False, no_browser=True,
                                 timeout=300)

    intake.cmd_oauth(args)

    assert seen == [True], "oauth wrote the records without their lock"


def test_consolidate_writes_the_manifest_under_the_records_lock(home, tmp_path, monkeypatch):
    from coreforged_mcp import cfmcp_consolidate as cc
    ring = home / ".coreforged" / "keyring"
    for name, value in (("KEYRING_DIR", ring), ("SECRETS_PATH", ring / ".secrets.json"),
                        ("MANIFEST_PATH", ring / "secret_manifest.json"),
                        ("PERMISSIONS_PATH", ring / "permissions.json")):
        monkeypatch.setattr(cc, name, str(value))
        assert Path(getattr(cc, name)).resolve().is_relative_to(tmp_path.resolve())
    scan = tmp_path / "scan"
    scan.mkdir()

    class Stop(Exception):
        pass

    seen = []

    def write_manifest(path, doc):
        seen.append(_held())
        raise Stop

    for name, stand_in in (("_intake_refusal", lambda: None), ("scan_directory", lambda d, verbose=False: [object()]),
                           ("consolidate", lambda creds: [_StandIn(has_conflict=False, service="s14e", sources=[])]),
                           ("_checked_before_writing", lambda slots: ({}, None)), ("gen_secrets", lambda slots: {}),
                           ("_write_encrypted_secrets", lambda path, secrets: None),
                           ("_read_manifest", lambda path: {"secrets": {}}), ("_manifest_with", lambda m, slots: m),
                           ("_write_manifest", write_manifest)):
        monkeypatch.setattr(cc, name, stand_in)

    with pytest.raises(Stop):
        cc.cmd_consolidate(types.SimpleNamespace(dir=[str(scan)], dry_run=False, verbose=False, force=False))

    assert seen == [True], "consolidate wrote the manifest without the records' lock"
