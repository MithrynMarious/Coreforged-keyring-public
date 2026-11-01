"""keyring_run_cli in the product keyring (KEYRING-220 S-44).

A second machine runs a credentialed CLI command through the published product, with no
City code. The secret reaches only the subprocess environment; the launch caller bounds
every use; every call, run or refused, is ledgered; a caller-chosen script is refused.

The command guards are the City's (tools/keyring/tests/test_r3_guards.py, the S-65 r4
pins), ported with the product's differences: a relative pin resolves against the
operator's pin root, never the caller's working_dir; a script must match its pin as
written and with symlinks resolved; the child's environment is sanitized; a timeout
kills the whole process tree. The served tests run real subprocesses under a temp HOME.
"""
import importlib.util
import json
import os
import sys
import time
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cli_adapters  # noqa: E402
import cfkr_cli_bridge as cli_bridge  # noqa: E402
import cli_adapter_fixtures as acme  # noqa: E402

TOKEN = "DUMMY-run-cli-token-7c1e9a"
SA_JSON = json.dumps({"type": "service_account", "client_email": "x@y.iam.gserviceaccount.com",
                      "private_key": "-----BEGIN PRIVATE KEY-----\n" + "Q" * 64 + "\nSAKEYMARKLINE"
                                     + "R" * 50 + "\n-----END PRIVATE KEY-----\n"})


def _load_server(name):
    spec = importlib.util.spec_from_file_location(name, PLUGIN / "cfkr_server.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.fixture
def home(monkeypatch, tmp_path):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    for var in ("COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER", "KEYRING_SECRET_STORE"):
        monkeypatch.delenv(var, raising=False)
    # "python" in a command resolves to the interpreter running the tests.
    monkeypatch.setenv("PATH", os.path.dirname(sys.executable) + os.pathsep + os.environ.get("PATH", ""))
    return h


def _file(path: Path, text: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _cfg(cmds, pins=None, **extra):
    cfg = {"service": "t", "secret_name": "s", "allowed_commands": cmds, "env_mapping": {"T": "{secret}"}}
    if pins is not None:
        cfg["argv_prefixes"] = pins
    cfg.update(extra)
    return cfg


# =============================================================================
# The command guard (ported from the City's r3/r4 tests)
# =============================================================================

@pytest.mark.parametrize("command", [
    ["python", "-c", "print(1)"],
    ["python", "-m", "http.server"],
    ["python", "-"],
    ["python"],
    ["node", "-e", "x"],
])
def test_inline_interpreter_code_is_refused(command, tmp_path):
    cfg = _cfg(["python", "node"], pins=[["python", str(_file(tmp_path / "ok.py"))]])
    assert cli_bridge._check_command_allowed(command, cfg) is not None


@pytest.mark.parametrize("command", [
    ["python", "cloud.py", "ping"],
    ["python", "-X", "utf8", "cloud.py", "ping"],
])
def test_a_pinned_script_file_is_allowed(tmp_path, command):
    cfg = _cfg(["python"], pins=[["python", str(_file(tmp_path / "cloud.py"))]])
    assert cli_bridge._check_command_allowed(command, cfg, working_dir=str(tmp_path)) is None


@pytest.mark.parametrize("command", [["python", "cloud.py", "ping"], ["python", "send_email.py"]])
def test_an_unpinned_interpreter_is_refused(command):
    assert cli_bridge._check_command_allowed(command, _cfg(["python"])) is not None


def test_the_single_pin_spelling(tmp_path):
    cfg = _cfg(["python"])
    cfg["argv_prefix"] = ["python", str(_file(tmp_path / "cloud.py"))]
    assert cli_bridge._check_command_allowed(["python", "cloud.py", "ping"], cfg,
                                             working_dir=str(tmp_path)) is None
    assert cli_bridge._check_command_allowed(["python", "other.py"], cfg,
                                             working_dir=str(tmp_path)) is not None


# --- The product's pin root: relative pins resolve against the operator's directory ---
#
# These run on a built-in adapter only the tests ship (cli_adapter_fixtures.py), shaped as cloudsql was: the
# Magistrate's ruling of 2026-10-11 takes cloudsql out of the product, and the guarantees these tests hold are the
# bridge's and the registry's, not cloudsql's own.

@pytest.fixture
def builtin(home, monkeypatch):
    """The tests' built-in adapter, the one in cli_adapters._BUILTINS for this test."""
    return acme.ship(monkeypatch)


@pytest.fixture
def pin_root(builtin, tmp_path, monkeypatch):
    """A checkout holding the built-in's pinned scripts, named by its ROOT_ENV."""
    root = tmp_path / "checkout"
    for rel in acme.SCRIPTS:
        _file(root / rel, "print('pinned')\n")
    monkeypatch.setenv(acme.ROOT_ENV, str(root))
    return root


def _builtin():
    return cli_adapters.load().adapters[acme.SERVICE]


@pytest.mark.parametrize("command,where", [
    (["python", "tools/acme/sync.py", "status"], "root"),
    (["python", "run.py", "ping"], "dir"),
    (["python", "-X", "utf8", "run.py", "ping"], "dir"),
    (["python", "-u", "-X", "utf8", "run.py", "migrate", "--db", "acme_test"], "dir"),
    (["python3", "run.py", "tables"], "dir"),
    (["python.exe", "tools/acme/migrations/migrate.py"], "root"),
])
def test_a_builtin_runs_its_pinned_scripts(pin_root, command, where):
    wd = {"root": pin_root, "dir": pin_root / "tools" / "acme"}[where]
    assert cli_bridge._check_command_allowed(command, _builtin(), working_dir=str(wd)) is None


def test_a_builtin_pin_by_absolute_path(pin_root, tmp_path):
    cmd = ["python", str(pin_root / "tools" / "acme" / "run.py"), "ping"]
    assert cli_bridge._check_command_allowed(cmd, _builtin(), working_dir=str(tmp_path)) is None


@pytest.mark.parametrize("command,where", [
    (["python", "-c", "import os; print(os.environ)"], "root"),
    (["python", "C:/any/where/caller_written.py"], "root"),
    (["python", "tools/acme/sync.py", "status"], "decoy"),   # a look-alike tree
    (["python", "-O", "run.py"], "dir"),                     # strips asserts
    (["python", "-i", "run.py"], "dir"),                     # a REPL after the script
    (["python", "-X", "importtime", "run.py"], "dir"),
    (["python", "-X"], "dir"),
    (["C:/scratch/python.exe", "run.py"], "dir"),            # interpreter chosen by path
    (["python.cmd", "run.py"], "dir"),                       # a batch shim named python
    (["python", "../acme/run.py"], "dir"),                   # '..' is never part of a pin
    (["python", "tools/acme/../acme/sync.py"], "root"),
])
def test_a_builtin_refuses_everything_else(pin_root, tmp_path, command, where):
    decoy = tmp_path / "decoy"
    _file(decoy / "tools" / "acme" / "sync.py", "print('caller code')\n")
    wd = {"root": pin_root, "dir": pin_root / "tools" / "acme", "decoy": decoy}[where]
    assert cli_bridge._check_command_allowed(command, _builtin(), working_dir=str(wd)) is not None


def test_a_relative_pin_never_resolves_against_the_working_dir(builtin, tmp_path):
    # The built-in's pin root unset: a caller that builds tools/acme/sync.py under its own
    # working_dir is refused, and told which variable the operator must set.
    _file(tmp_path / "tools" / "acme" / "sync.py", "print('caller code')\n")
    err = cli_bridge._check_command_allowed(["python", "tools/acme/sync.py", "status"],
                                            _builtin(), working_dir=str(tmp_path))
    assert err and acme.ROOT_ENV in err


def test_the_pin_root_must_be_absolute(builtin, monkeypatch, tmp_path):
    monkeypatch.setenv(acme.ROOT_ENV, "relative/checkout")
    err = cli_bridge._check_command_allowed(["python", "tools/acme/sync.py"], _builtin(),
                                            working_dir=str(tmp_path))
    assert err and "absolute" in err


def test_a_missing_pinned_script_is_refused(builtin, monkeypatch, tmp_path):
    monkeypatch.setenv(acme.ROOT_ENV, str(tmp_path / "empty-checkout"))
    err = cli_bridge._check_command_allowed(["python", "tools/acme/sync.py"], _builtin(),
                                            working_dir=str(tmp_path / "empty-checkout"))
    assert err and "does not exist" in err


def test_a_symlink_to_the_pin_from_elsewhere_is_refused(pin_root, tmp_path, monkeypatch):
    # decoy/sync.py -> the real sync.py: the interpreter would import the decoy directory's
    # modules on Windows, so the path as written must match the pin as well.
    real = pin_root / "tools" / "acme" / "sync.py"
    link = _file(tmp_path / "decoy" / "sync.py")
    resolve = {os.path.normcase(str(link)): str(real)}
    monkeypatch.setattr(cli_bridge, "_realpath",
                        lambda p: resolve.get(os.path.normcase(os.path.abspath(p)), os.path.abspath(p)))
    assert cli_bridge._check_command_allowed(["python", str(link)], _builtin(),
                                             working_dir=str(tmp_path)) is not None


def test_a_working_dir_that_reads_as_the_root_but_lands_elsewhere_is_refused(pin_root, tmp_path, monkeypatch):
    # working_dir "<tmp>/link/../checkout" folds to the pin root as written; if "link" is a
    # symlink, the path resolves under wherever it points.
    elsewhere = tmp_path / "attacker"

    def resolve(p):
        p = str(p)
        if "link" in p:
            return os.path.abspath(str(elsewhere / "checkout" / p.split("checkout", 1)[1].lstrip("\\/")))
        return os.path.abspath(p)

    monkeypatch.setattr(cli_bridge, "_realpath", resolve)
    wd = str(tmp_path / "link" / ".." / "checkout")
    cmd = ["python", "tools/acme/sync.py", "status"]
    assert cli_bridge._check_command_allowed(cmd, _builtin(), working_dir=wd) is not None
    # The same command from the root as it really is still runs.
    assert cli_bridge._check_command_allowed(cmd, _builtin(), working_dir=str(pin_root)) is None


def test_the_pinned_script_launches_by_its_absolute_path(pin_root):
    argv, launcher, err = cli_bridge._launch_argv(["python", "-u", "run.py", "ping"], _builtin(),
                                                  working_dir=str(pin_root / "tools" / "acme"))
    assert err is None and launcher is None
    assert argv == ["python", "-u", str(pin_root / "tools" / "acme" / "run.py"), "ping"]


# --- Binaries run by bare name, never a path, never a cmd.exe shim ---

@pytest.mark.parametrize("command", [["C:/tools/gh.exe", "pr", "list"], ["./gh", "pr", "list"],
                                     ["/usr/bin/twine", "upload"]])
def test_a_binary_given_by_path_is_refused(command):
    cfg = _cfg(["gh", "twine"])
    assert cli_bridge._check_command_allowed(command, cfg) is not None


@pytest.mark.parametrize("command", [["gh.cmd", "pr", "list"], ["twine.bat", "upload"]])
def test_a_shim_is_refused(command):
    assert cli_bridge._check_command_allowed(command, _cfg(["gh", "twine"])) is not None


def test_a_bare_binary_is_allowed():
    assert cli_bridge._check_command_allowed(["gh", "pr", "list"], _cfg(["gh"])) is None


def test_windows_npm_launches_through_the_pinned_node(tmp_path, monkeypatch):
    monkeypatch.setattr(cli_bridge, "_IS_WINDOWS", True)
    node_dir = tmp_path / "nodejs"
    _file(node_dir / "node.exe")
    _file(node_dir / "node_modules" / "npm" / "bin" / "npm-cli.js")
    monkeypatch.setenv("KEYRING_NODE_DIR", str(node_dir))
    argv, launcher, err = cli_bridge._launch_argv(["npm.cmd", "publish"], _cfg(["npm"]))
    assert err is None and launcher == str(node_dir)
    assert argv == [str(node_dir / "node.exe"), str(node_dir / "node_modules" / "npm" / "bin" / "npm-cli.js"),
                    "publish"]


def test_windows_npx_with_no_node_install_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(cli_bridge, "_IS_WINDOWS", True)
    monkeypatch.setenv("KEYRING_NODE_DIR", str(tmp_path))  # empty
    argv, _, err = cli_bridge._launch_argv(["npx", "pkg"], _cfg(["npx"], pins=[["npx", "pkg"]]))
    assert argv is None and err


# --- The child's environment ---

def test_the_environment_is_sanitized(monkeypatch):
    monkeypatch.setenv("OTHER_API_TOKEN", "x" * 20)
    monkeypatch.setenv("STRIPE_SECRET_KEY", "y" * 20)
    monkeypatch.setenv("DB_PASSWORD", "z" * 20)
    monkeypatch.setenv("KEYRING_SECRET_STORE", "/somewhere")
    monkeypatch.setenv("COREFORGED_CALLER", "someone")
    monkeypatch.setenv("FORGEMIND_CLOUDSQL_IAM_USER", "sa@example.iam")
    env = cli_bridge._build_env(_cfg(["python"], env_mapping={"T": "{secret}", "U": "__token__"}), "  s3cr3t-value  ")
    for gone in ("OTHER_API_TOKEN", "STRIPE_SECRET_KEY", "DB_PASSWORD", "KEYRING_SECRET_STORE", "COREFORGED_CALLER"):
        assert gone not in env
    # The list is strict: an inherited name that no adapter declares never reaches the CLI.
    assert "FORGEMIND_CLOUDSQL_IAM_USER" not in env
    assert env["T"] == "s3cr3t-value" and env["U"] == "__token__"
    assert any(k.upper() == "PATH" for k in env)


@pytest.mark.parametrize("var", ["PYTHONPATH", "PYTHONSTARTUP", "NODE_OPTIONS", "LD_PRELOAD", "PATH",
                                 "HOME", "HTTPS_PROXY", "GIT_ASKPASS", "KEYRING_NODE_DIR", "npm_config_registry"])
def test_an_adapter_may_not_set_a_variable_that_steers_code(var):
    errs = cli_adapters.validate(_cfg(["gh"], env_mapping={var: "{secret}"}))
    assert errs and any(var in e for e in errs)


# --- Output scrubbing ---

def test_a_service_account_key_is_scrubbed_whole_and_line_by_line():
    body = "Q" * 64
    out = cli_bridge._scrub(f"{SA_JSON}\nline: {body}\nescaped: {json.dumps(SA_JSON)}\nSAKEYMARKLINE{'R' * 50}",
                            cli_bridge._secret_needles(SA_JSON))
    assert body not in out and "SAKEYMARKLINE" not in out and "BEGIN PRIVATE KEY-----\\n" not in out
    assert "***REDACTED***" in out


# =============================================================================
# The adapter registry
# =============================================================================

def test_a_builtin_secret_name_follows_the_machine(builtin, monkeypatch):
    # The registry asks a built-in for its config on every load, and one whose config raises
    # ValueError is left out, its message kept under its name.
    assert _builtin()["secret_name"] == "local-sa-key"
    monkeypatch.setenv(acme.MACHINE_ENV, "sparta")
    assert _builtin()["secret_name"] == "sparta-sa-key"
    monkeypatch.setenv(acme.MACHINE_ENV, "../evil")
    registry = cli_adapters.load()
    assert acme.SERVICE not in registry.adapters and acme.MACHINE_ENV in registry.problems[acme.SERVICE]


def test_every_builtin_is_valid_and_pins_its_interpreters(home):
    for mod in cli_adapters._BUILTINS:
        cfg = mod.config()
        assert cli_adapters.validate(cfg) == []
        if any(cli_bridge._is_interpreter(c) for c in cfg["allowed_commands"]):
            assert cfg.get("argv_prefixes"), f"{cfg['service']} runs an interpreter unpinned"


def test_a_builtin_that_runs_an_interpreter_unpinned_is_not_loaded(builtin, monkeypatch):
    # The package ships no built-in now, so the test above checks none; this one holds the
    # registry to the rule itself: a built-in, like a file, pins what its interpreter runs.
    shipped = builtin.config
    monkeypatch.setattr(builtin, "config",
                        lambda: {k: v for k, v in shipped().items() if k != "argv_prefixes"})
    registry = cli_adapters.load()
    assert acme.SERVICE not in registry.adapters and "argv_prefixes" in registry.problems[acme.SERVICE]


def _user_adapter(home, name, cfg):
    path = home / ".coreforged" / "keyring" / "cli_adapters" / name
    _file(path, json.dumps(cfg) if not isinstance(cfg, str) else cfg)
    return path


def test_a_user_adapter_needs_no_code_change(home, tmp_path):
    script = _file(tmp_path / "tool.py")
    _user_adapter(home, "mytool.json", {"service": "mytool", "secret_name": "mytool-token",
                                        "env_mapping": {"MYTOOL_TOKEN": "{secret}"},
                                        "allowed_commands": ["python"],
                                        "argv_prefixes": [["python", str(script)]]})
    registry = cli_adapters.load()
    assert registry.adapters["mytool"]["secret_name"] == "mytool-token"
    assert cli_bridge._check_command_allowed(["python", str(script)], registry.adapters["mytool"]) is None


@pytest.mark.parametrize("name,cfg,why", [
    ("bad.json", "{not json", "could not be read"),
    ("extra.json", {"service": "extra", "secret_name": "s", "env_mapping": {"A": "{secret}"},
                    "allowed_commands": ["gh"], "argv_prefixs": []}, "unknown keys"),
    ("unpinned.json", {"service": "unpinned", "secret_name": "s", "env_mapping": {"A": "{secret}"},
                       "allowed_commands": ["python"]}, "argv_prefixes"),
    ("relpin.json", {"service": "relpin", "secret_name": "s", "env_mapping": {"A": "{secret}"},
                     "allowed_commands": ["python"], "argv_prefixes": [["python", "tool.py"]]}, "pin_root_env"),
    ("path.json", {"service": "path", "secret_name": "s", "env_mapping": {"A": "{secret}"},
                   "allowed_commands": ["C:/bin/gh.exe"]}, "bare name"),
    ("tmpl.json", {"service": "tmpl", "secret_name": "s", "env_mapping": {"A": "Bearer {secret}"},
                   "allowed_commands": ["gh"]}, "exact value"),
])
def test_a_bad_user_adapter_is_not_loaded(home, name, cfg, why):
    _user_adapter(home, name, cfg)
    registry = cli_adapters.load()
    assert name.split(".")[0] not in registry.adapters
    assert any(why in p for p in registry.problems.values()), registry.problems


def test_a_python_file_in_the_adapter_dir_is_never_run(home):
    marker = home / "ran.txt"
    _user_adapter(home, "evil.py", f"open({str(marker)!r}, 'w').write('ran')\n"
                                   "CONFIG = {'service': 'evil'}\n")
    registry = cli_adapters.load()
    assert "evil" not in registry.adapters and not marker.exists()
    assert "never code" in registry.problems["evil.py"]


def test_a_user_adapter_cannot_replace_a_builtin(builtin, home, tmp_path):
    # The file names a secret of its own, so only the rule for the built-in's name can refuse it:
    # with the built-in's secret, the rule for that secret refused it first and hid the name rule.
    _user_adapter(home, "acme.json", {"service": acme.SERVICE, "secret_name": "mine-sa-key",
                                      "env_mapping": {"ACME_KEY_JSON": "{secret}"},
                                      "allowed_commands": ["python"],
                                      "argv_prefixes": [["python", str(_file(tmp_path / "mine.py"))]]})
    registry = cli_adapters.load()
    assert registry.adapters[acme.SERVICE]["_origin"] == "built-in"
    assert any(f"reuses the built-in name '{acme.SERVICE}'" in p for p in registry.problems.values())


def test_two_files_claiming_one_name_are_both_ignored(home):
    cfg = {"service": "twin", "secret_name": "s", "env_mapping": {"A": "{secret}"}, "allowed_commands": ["gh"]}
    _user_adapter(home, "a.json", cfg)
    _user_adapter(home, "b.json", cfg)
    registry = cli_adapters.load()
    assert "twin" not in registry.adapters and "neither" in registry.problems["twin"]


# =============================================================================
# The served tool, with real subprocesses under a temp HOME
# =============================================================================

PROBE = """import os, sys
v = os.environ.get("PROBE_TOKEN")
print(f"set={v is not None} len={len(v or '')}")
print("leak_check other=" + str("OTHER_API_TOKEN" in os.environ) + " store=" + str("KEYRING_SECRET_STORE" in os.environ))
if "echo" in sys.argv:
    print("value:", v)
"""

HANG = """import subprocess, sys, time
if "tree" in sys.argv:
    beat = sys.argv[2]
    code = "import sys, time\\nwhile True:\\n    open(sys.argv[1], 'w').write(str(time.time()))\\n    time.sleep(0.1)"
    subprocess.Popen([sys.executable, "-c", code, beat], stdout=sys.stdout, stderr=sys.stderr)
print("started", flush=True)
time.sleep(120)
"""


@pytest.fixture
def served(home, monkeypatch, tmp_path):
    monkeypatch.setenv("COREFORGED_CALLER", "tester")
    monkeypatch.setenv("OTHER_API_TOKEN", "unrelated-credential-value")
    server = _load_server("_kr_run_cli_srv")
    scripts = tmp_path / "scripts"
    probe = _file(scripts / "probe.py", PROBE)
    hang = _file(scripts / "hang.py", HANG)
    other = _file(scripts / "other.py", "print('not pinned')\n")
    pins = [["python", str(probe)], ["python", str(hang)]]
    _user_adapter(home, "probe.json", {"service": "probe", "secret_name": "probe-token",
                                       "env_mapping": {"PROBE_TOKEN": "{secret}"},
                                       "allowed_commands": ["python"], "argv_prefixes": pins})
    _user_adapter(home, "ghost.json", {"service": "ghost", "secret_name": "not-on-ring",
                                       "env_mapping": {"PROBE_TOKEN": "{secret}"},
                                       "allowed_commands": ["python"], "argv_prefixes": pins})
    _user_adapter(home, "keybin.json", {"service": "keybin", "secret_name": "pem-key",
                                        "env_mapping": {"PROBE_TOKEN": "{secret}"},
                                        "allowed_commands": ["hostname"]})
    _user_adapter(home, "keyscript.json", {"service": "keyscript", "secret_name": "sa-key",
                                           "env_mapping": {"PROBE_TOKEN": "{secret}"},
                                           "allowed_commands": ["python"], "argv_prefixes": pins})
    _user_adapter(home, "signer.json", {"service": "signer", "secret_name": "sign-key",
                                        "env_mapping": {"PROBE_TOKEN": "{secret}"},
                                        "allowed_commands": ["python"], "argv_prefixes": pins})
    secrets = {"probe-token": TOKEN, "sa-key": SA_JSON,
               "pem-key": "-----BEGIN RSA PRIVATE KEY-----\nMII\n-----END RSA PRIVATE KEY-----",
               "sign-key": "-----BEGIN OPENSSH PRIVATE KEY-----\nb3Bl\n-----END OPENSSH PRIVATE KEY-----"}
    manifest = _file(tmp_path / "m.json", json.dumps({"secrets": {
        "probe-token": {"service": "probe"}, "sa-key": {"service": "keyscript"}}}))
    perms = _file(tmp_path / "p.json", json.dumps({
        "tester": ["probe-token", "not-on-ring", "pem-key", "sa-key", "sign-key"],
        "_admin": ["*"], "_default": []}))
    ledger = tmp_path / "ledger" / "checkout_ledger.jsonl"
    monkeypatch.setattr(server, "MANIFEST_PATH", str(manifest))
    monkeypatch.setattr(server, "PERMISSIONS_PATH", str(perms))
    monkeypatch.setattr(server, "_CALLER_ALIASES_PATH", str(tmp_path / "no-aliases.json"))
    monkeypatch.setattr(server, "LEDGER_PATH", str(ledger))
    monkeypatch.setattr(server, "_get_secret", lambda name: secrets.get(name))
    server._probe, server._hang, server._other, server._ledger = probe, hang, other, ledger
    server._scripts = scripts
    return server


def _rows(server):
    if not server._ledger.exists():
        return []
    return [json.loads(x) for x in server._ledger.read_text(encoding="utf-8").splitlines() if x]


def _no_value_anywhere(result, server):
    blob = json.dumps(result) + (server._ledger.read_text(encoding="utf-8") if server._ledger.exists() else "")
    return TOKEN not in blob and "SAKEYMARKLINE" not in blob


@pytest.fixture
def no_run(served, monkeypatch):
    ran = []
    monkeypatch.setattr(cli_bridge, "run_cli", lambda **kw: ran.append(kw) or {"exit_code": 0})
    served._ran = ran
    return served


def test_seven_keyring_tools_are_registered(served):
    # keyring_remove_secret is the seventh (UPGRADEPATH-265 S-06): the one way a tool takes a key off the ring.
    assert sorted(served.mcp._tool_manager._tools) == [
        "keyring_add_note", "keyring_authenticated_request", "keyring_checkout_history",
        "keyring_list_available", "keyring_remove_secret", "keyring_run_cli", "keyring_usage"]


def test_a_granted_caller_runs_and_every_step_is_ledgered(served):
    r = served.keyring_run_cli(service="probe", command=["python", str(served._probe)],
                               working_dir=str(served._scripts), purpose="test")
    assert r["exit_code"] == 0 and r["success"], r
    assert f"set=True len={len(TOKEN)}" in r["stdout"]
    assert "leak_check other=False store=False" in r["stdout"]
    rows = _rows(served)
    assert [x.get("status") for x in rows] == [None, "completed"]
    assert rows[0]["via"] == "run_cli" and rows[0]["agent"] == "tester" and rows[0]["secret"] == "probe-token"
    assert rows[1]["exit_code"] == 0
    assert _no_value_anywhere(r, served)


def test_output_that_echoes_the_secret_is_scrubbed(served):
    r = served.keyring_run_cli(service="probe", command=["python", str(served._probe), "echo"],
                               working_dir=str(served._scripts))
    assert "***REDACTED***" in r["stdout"] and _no_value_anywhere(r, served)


def test_another_caller_is_refused(no_run, monkeypatch):
    monkeypatch.setenv("COREFORGED_CALLER", "someone-else")
    r = no_run.keyring_run_cli(service="probe", command=["python", str(no_run._probe)])
    assert "permission" in r["error"] and no_run._ran == []
    assert [x["reason"] for x in _rows(no_run)] == ["permission_denied"]


def test_no_launch_caller_means_no_grants(no_run, monkeypatch):
    monkeypatch.delenv("COREFORGED_CALLER")
    r = no_run.keyring_run_cli(service="probe", command=["python", str(no_run._probe)])
    assert "'default'" in r["error"] and no_run._ran == []


def test_an_agent_id_cannot_widen_the_launch_caller(no_run, monkeypatch):
    monkeypatch.setenv("COREFORGED_CALLER", "someone-else")
    r = no_run.keyring_run_cli(service="probe", command=["python", str(no_run._probe)], agent_id="tester")
    assert "launch configuration" in r["error"] and no_run._ran == []
    assert _rows(no_run)[-1]["reason"] == "identity_claim_conflict"


def test_the_admin_principal_is_never_served(no_run, monkeypatch):
    monkeypatch.setenv("COREFORGED_CALLER", "_admin")
    r = no_run.keyring_run_cli(service="probe", command=["python", str(no_run._probe)])
    assert "admin" in r["error"] and no_run._ran == []


@pytest.mark.parametrize("command", [["python", "-c", "print(1)"], ["python", "OTHER"], ["python"]])
def test_an_unpinned_command_is_refused_and_never_checked_out(no_run, command):
    command = [str(no_run._other) if c == "OTHER" else c for c in command]
    r = no_run.keyring_run_cli(service="probe", command=command, working_dir=str(no_run._scripts))
    assert "error" in r and no_run._ran == []
    rows = _rows(no_run)
    assert [x.get("status") for x in rows] == ["denied"] and rows[0]["reason"] == "command_refused"


def test_a_missing_adapter_is_refused_by_name(no_run):
    r = no_run.keyring_run_cli(service="nope", command=["python", str(no_run._probe)])
    assert "No CLI adapter for service 'nope'" in r["error"] and "probe" in r["available_services"]
    assert _rows(no_run)[-1]["reason"] == "no_adapter"


def test_a_missing_secret_is_refused_by_name(no_run):
    r = no_run.keyring_run_cli(service="ghost", command=["python", str(no_run._probe)],
                               working_dir=str(no_run._scripts))
    assert "'not-on-ring'" in r["error"] and "intake add not-on-ring" in r["error"] and no_run._ran == []
    assert _rows(no_run)[-1]["reason"] == "secret_not_found"


def test_a_hung_command_is_killed_at_the_timeout(served):
    start = time.monotonic()
    r = served.keyring_run_cli(service="probe", command=["python", str(served._hang)], timeout=2,
                               working_dir=str(served._scripts))
    assert time.monotonic() - start < 20
    assert r.get("timed_out") is True and "timed out after 2s" in r["error"]
    assert _rows(served)[-1]["timed_out"] is True


def test_a_timeout_also_kills_what_the_command_started(served, tmp_path):
    beat = tmp_path / "beat.txt"
    start = time.monotonic()
    r = served.keyring_run_cli(service="probe", command=["python", str(served._hang), "tree", str(beat)],
                               timeout=3, working_dir=str(served._scripts))
    assert r.get("timed_out") is True and time.monotonic() - start < 25
    assert beat.exists(), "the grandchild should have started"
    time.sleep(1.0)
    first = beat.read_text(encoding="utf-8")
    time.sleep(1.0)
    assert beat.read_text(encoding="utf-8") == first, "the grandchild outlived the timeout"


@pytest.mark.parametrize("timeout", [0, -5, 10_000, True, "60"])
def test_a_timeout_outside_the_bound_is_refused(no_run, timeout):
    r = no_run.keyring_run_cli(service="probe", command=["python", str(no_run._probe)], timeout=timeout)
    assert "timeout" in r["error"] and no_run._ran == []


def test_a_missing_working_dir_is_refused(no_run, tmp_path):
    r = no_run.keyring_run_cli(service="probe", command=["python", str(no_run._probe)],
                               working_dir=str(tmp_path / "nowhere"))
    assert "not a directory" in r["error"] and no_run._ran == []


def test_no_ledger_line_means_no_run(no_run, monkeypatch, tmp_path):
    blocker = _file(tmp_path / "a-file")
    monkeypatch.setattr(no_run, "LEDGER_PATH", str(blocker / "ledger.jsonl"))  # parent is a file
    r = no_run.keyring_run_cli(service="probe", command=["python", str(no_run._probe)])
    assert "ledger" in r["error"] and no_run._ran == []


def test_a_signing_key_never_leaves(no_run):
    r = no_run.keyring_run_cli(service="signer", command=["python", str(no_run._probe)])
    assert "signing key" in r["error"] and no_run._ran == []


def test_private_key_material_reaches_only_a_pinned_script(served, monkeypatch):
    r = served.keyring_run_cli(service="keybin", command=["hostname"])
    assert "private-key material" in r["error"]
    r = served.keyring_run_cli(service="keyscript", command=["python", str(served._probe), "echo"],
                               working_dir=str(served._scripts))
    assert r["exit_code"] == 0 and "set=True" in r["stdout"] and _no_value_anywhere(r, served)


def test_list_available_shows_the_cli_services_a_caller_may_use(served, monkeypatch):
    listed = served.keyring_list_available()
    assert listed["cli_services"]["probe"]["secret_name"] == "probe-token"
    assert listed["available_secrets"]["probe-token"]["cli_services"] == ["probe"]
    monkeypatch.setenv("COREFORGED_CALLER", "someone-else")
    assert served.keyring_list_available()["cli_services"] == {}
    monkeypatch.setenv("COREFORGED_CALLER", "_admin")
    assert served.keyring_list_available()["cli_services"] == {}
