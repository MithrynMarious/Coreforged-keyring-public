"""PRODUCTHARDEN-285 S-02 round 2: the strict env list, and adoption on the docked path (DEC-005).

New file; no existing test is touched. Only the base names for this OS and the inherited names an
adapter declares in "inherit_env" reach a CLI the KeyRing runs. The declaration is signed with the
adapter, so a name added by an edit on disk is refused with it. When the gateway docks the KeyRing
(`coreforged-mcp run`), the first run signs the control files already there and says what it signed.

The signing key goes to the file fallback (COREFORGED_MASTER_KEY_BACKEND=file) under the per-test
scratch home (conftest), never a real OS keystore. The docked runs are child processes with a home of
their own, so the gateway they dock is never this process's.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
PLUGIN = SRC / "coreforged_mcp" / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_cli_bridge as cli_bridge  # noqa: E402
import cfkr_control_signing as control_signing  # noqa: E402
import cli_adapters  # noqa: E402

DECLARED = "FORGEMIND_CLOUDSQL_IAM_USER"
STEERS = ("GH_HOST", "OPENSSL_CONF", "KUBECONFIG")  # the finding's leaked names
PROBE = ("import os\n"
         f"for name in {(DECLARED,) + STEERS!r}:\n"
         "    print(name, name in os.environ)\n")


@pytest.fixture(autouse=True)
def _file_backend(monkeypatch):
    monkeypatch.setenv("COREFORGED_MASTER_KEY_BACKEND", "file")


def _cfg(probe=None, **extra):
    cfg = {"service": "probe", "secret_name": "probe-token", "env_mapping": {"PROBE_TOKEN": "{secret}"},
           "allowed_commands": ["python"], "argv_prefixes": [["python", str(probe or "C:/x/probe.py")]]}
    cfg.update(extra)
    return cfg


def _inherit(monkeypatch):
    monkeypatch.setenv(DECLARED, "sa@example.iam")
    for name in STEERS:
        monkeypatch.setenv(name, "steered")


# --- the strict list -------------------------------------------------------------------------

def test_the_same_inherited_name_is_kept_once_an_adapter_declares_it(monkeypatch):
    _inherit(monkeypatch)
    cfg = _cfg(inherit_env=[DECLARED])
    assert cli_adapters.validate(cfg) == []
    env = cli_bridge._build_env(cfg, "  s3cr3t-value  ")
    assert env[DECLARED] == "sa@example.iam"
    assert env["PROBE_TOKEN"] == "s3cr3t-value"
    assert not set(STEERS) & set(env), "an undeclared inherited name never reaches the CLI"
    assert any(k.upper() == "PATH" for k in env)


def test_only_the_base_names_pass_when_nothing_is_declared(monkeypatch):
    _inherit(monkeypatch)
    env = cli_bridge._build_env(_cfg(), "s")
    base = {cli_bridge._env_key(n) for n in cli_bridge.base_env_names()}
    assert {cli_bridge._env_key(k) for k in env} - base == {cli_bridge._env_key("PROBE_TOKEN")}


@pytest.mark.parametrize("name", ["PYTHONPATH", "NODE_OPTIONS", "LD_PRELOAD", "GIT_ASKPASS",
                                  "OTHER_API_TOKEN", "DB_PASSWORD", "KEYRING_SECRET_STORE", "COREFORGED_CALLER"])
def test_a_credential_or_a_name_that_steers_code_cannot_be_declared(monkeypatch, name):
    errs = cli_adapters.validate(_cfg(inherit_env=[name]))
    assert errs and any(name in e for e in errs)
    # Nor does it pass when a config reaches the bridge without validate.
    monkeypatch.setenv(name, "x" * 20)
    assert name not in cli_bridge._build_env(_cfg(inherit_env=[name]), "s")


@pytest.mark.parametrize("bad", ["GH_HOST", ["bad-name"], [7]])
def test_inherit_env_must_list_variable_names(bad):
    assert any("inherit_env" in e for e in cli_adapters.validate(_cfg(inherit_env=bad)))


def test_declaring_a_base_name_is_allowed_and_changes_nothing(monkeypatch):
    assert cli_adapters.validate(_cfg(inherit_env=["PATH"])) == []
    assert cli_bridge._build_env(_cfg(inherit_env=["PATH"]), "s") == cli_bridge._build_env(_cfg(), "s")


def test_a_declared_name_reaches_a_real_child_and_an_undeclared_one_does_not(monkeypatch, tmp_path):
    _inherit(monkeypatch)
    monkeypatch.setenv("PATH", os.path.dirname(sys.executable) + os.pathsep + os.environ.get("PATH", ""))
    probe = tmp_path / "probe.py"
    probe.write_text(PROBE, encoding="utf-8")
    cfg = _cfg(probe, inherit_env=[DECLARED])
    assert cli_adapters.validate(cfg) == []
    r = cli_bridge.run_cli(cfg, "s3cr3t-value-123", ["python", str(probe)], working_dir=str(tmp_path))
    assert r["exit_code"] == 0, r
    assert f"{DECLARED} True" in r["stdout"]
    for name in STEERS:
        assert f"{name} False" in r["stdout"], r["stdout"]


# --- the declaration is signed with the adapter --------------------------------------------------

def test_a_name_added_by_editing_an_adopted_adapter_is_refused_until_re_signed(monkeypatch):
    _inherit(monkeypatch)
    folder = Path(cli_adapters.user_adapter_dir())
    folder.mkdir(parents=True)
    adapter = folder / "probe.json"
    adapter.write_text(json.dumps(_cfg()), encoding="utf-8")
    targets = [("cli_adapters/probe.json", str(adapter))]
    assert control_signing.adopt_if_fresh(targets) == ["cli_adapters/probe.json"]
    assert "probe" in cli_adapters.load().adapters

    adapter.write_text(json.dumps(_cfg(inherit_env=[DECLARED])), encoding="utf-8")  # an edit on disk
    registry = cli_adapters.load()
    assert "probe" not in registry.adapters
    assert "has changed since it was signed" in registry.problems["probe.json"]

    with pytest.raises(control_signing.ControlFileRefused):  # an agent's shell can't bless it
        control_signing.resign(targets, is_terminal=lambda: False)
    control_signing.resign(targets, is_terminal=lambda: True)  # a person at a terminal can
    cfg = cli_adapters.load().adapters["probe"]
    assert cli_bridge._build_env(cfg, "s")[DECLARED] == "sa@example.iam"


# --- adoption on the docked path -------------------------------------------------------------------

_DOCK = r"""
import json, os, sys
src, route = sys.argv[1], sys.argv[2]
sys.path.insert(0, src)
import coreforged_mcp
coreforged_mcp._route = route
from coreforged_mcp import cfmcp_gateway as gw  # booting the gateway docks the KeyRing, as `run` does
mod = sys.modules["_coreforged_plugin_keyring"]
out = {"signed": mod.FIRST_RUN_SIGNED, "tools": len(gw._docked_tools.get("keyring", []))}
if len(sys.argv) > 3:  # edit the adapter after the dock, then load the registry as a call would
    with open(sys.argv[3], "w", encoding="utf-8") as f:
        f.write(sys.argv[4])
    import cli_adapters
    out["problems"] = cli_adapters.load().problems
print(json.dumps(out))
"""


def _ring(home: Path) -> Path:
    ring = home / ".coreforged" / "keyring"
    (ring / "cli_adapters").mkdir(parents=True)
    (ring / "permissions.json").write_text(json.dumps({"tester": ["probe-token"], "_default": []}), encoding="utf-8")
    (ring / "secret_manifest.json").write_text(json.dumps({"secrets": {"probe-token": {"service": "probe"}}}),
                                               encoding="utf-8")
    (ring / "cli_adapters" / "probe.json").write_text(json.dumps(_cfg()), encoding="utf-8")
    return ring


def _dock(home: Path, route: str, *edit) -> tuple[dict, str]:
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), COREFORGED_MASTER_KEY_BACKEND="file",
               COREFORGED_NO_BROWSER="1")
    for var in ("COREFORGED_PLUGINS", "COREFORGED_LOADOUT", "KEYRING_SECRET_STORE", "PYTHONPATH"):
        env.pop(var, None)
    p = subprocess.run([sys.executable, "-c", _DOCK, str(SRC), route, *edit], env=env, cwd=str(home),
                       capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr[-3000:]
    return json.loads(p.stdout.strip().splitlines()[-1]), p.stderr


def test_the_first_docked_run_signs_the_existing_files_and_says_so(tmp_path):
    home = tmp_path / "buyer"
    ring = _ring(home)
    out, err = _dock(home, "mcp")
    want = {"cli_adapters/probe.json", "permissions.json", "secret_manifest.json"}
    assert want <= set(out["signed"]) and out["tools"] > 0
    assert "KeyRing: first run -- signed" in err and all(name in err for name in want)
    assert (ring / "control_sigs.json").exists()

    # The next run signs nothing again, and an edit made after the first run is refused.
    edited = json.dumps(_cfg(inherit_env=[DECLARED]))
    out, err = _dock(home, "mcp", str(ring / "cli_adapters" / "probe.json"), edited)
    assert out["signed"] is None and "first run" not in err
    assert "has changed since it was signed" in out["problems"]["probe.json"]


def test_the_terminal_route_signs_on_its_first_run_and_reports_at_exit(tmp_path):
    home = tmp_path / "buyer"
    ring = _ring(home)
    out, err = _dock(home, "cli")
    assert set(out["signed"]) == {"cli_adapters/probe.json", "permissions.json", "secret_manifest.json"}
    assert "KeyRing: first run -- signed 3 control file(s)" in err
    assert (ring / "control_sigs.json").exists()
