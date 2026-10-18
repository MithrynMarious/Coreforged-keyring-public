"""UNBOXING-228 S-21, bullet 9: the buyer names the caller their keys are granted to, in Desktop and in Claude Code.

A buyer who owns only the KeyRing grants their keys to a name of their own (`keyring add --grant <name>`). Desktop's
extension had no setting for that name, and its launcher clears any caller it inherits, so Desktop ran the KeyRing's own
tools as `default`, which intake never grants to; and `init` named a caller only through a loadout.

- The manifest offers an optional Agent name (user_config.agent_name: a string, empty by default) and passes it to the
  server as COREFORGED_DESKTOP_CALLER. A manifest built from the template still meets the MCPB v0.4 schema.
- The launcher, after it removes the four inherited variables, reads the setting, stripped. Empty, or the placeholder
  Desktop may hand over unsubstituted for an optional field left empty, sets nothing. A name that passes the CLI's rule
  for a caller becomes COREFORGED_CALLER, a product's principal included: what the KeyRing's own tools run as then is
  the gateway's to answer. Anything else sets nothing, and one line on stderr says so without the value. The setting
  stays in the environment, stripped and with the placeholder made empty, for the gateway's status to read.
- `init --caller <name>` writes COREFORGED_CALLER into the entry for every client, and --print shows it. A name the rule
  refuses, a product's principal, and a name beside a loadout that declares its own caller are refused with a non-zero
  exit and nothing written. The principals come from the product table, and the gateway is never imported.
- The rule is one rule: cfmcp_cli's pattern and the names that are never a caller equal cfkr_intake's, read from the
  intake file's source, which is never imported.

The launcher runs in this process with the CLI's main standing in, so no gateway starts. init runs in this process, in a
scratch project with each client's machine-wide folder under the test's own folder, and as a child where the exit status
or the imports are the point. Every name is made up.
"""
import ast
import importlib.util
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_cli as cli
from coreforged_mcp.cfmcp_product_install import _PRODUCTS

from checkout_fixtures import CHECKOUT, SRC, child_env
from terminal_fixtures import first_run_done, home_of, project_of, run_cli
from test_unboxing_s09_init_client import CLIENTS, PROJECT_FILES

MCPB = CHECKOUT / "packaging" / "mcpb"
TEMPLATE = MCPB / "manifest.template.json"
INTAKE = SRC / "coreforged_mcp" / "plugins" / "keyring" / "cfkr_intake.py"
SETTING = "COREFORGED_DESKTOP_CALLER"
UNSET = "${user_config.agent_name}"
INHERITED = ("COREFORGED_LOADOUT", "COREFORGED_PLUGINS", "COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER")
PRINCIPALS = sorted({product.principal for product in _PRODUCTS.values() if product.principal})
NAME = "s21-agent@example.test"

# Names the rule refuses: the four that are never a caller, in three cases each, and names its pattern doesn't take.
RESERVED = [case(name) for name in ("default", "_default", "admin", "_admin")
            for case in (str.lower, str.upper, str.title)]
NOT_NAMES = ["s21 spaced", "*", "../s21", "s21/agent", "-s21", ".s21", "x" * 129, "s21\nagent", "s21:agent", "ågent"]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_launcher():
    return _load("_s21_b9_coreforged_launch", MCPB / "src" / "coreforged_launch.py")


build = _load("_s21_b9_mcpb_build", MCPB / "build.py")


@pytest.fixture(autouse=True)
def _the_environment_put_back():
    """Every variable put back after each test as it was before it: the launcher sets COREFORGED_CALLER in os.environ
    for the gateway it would start, and a test that runs later would otherwise inherit it."""
    before = dict(os.environ)
    yield
    for name in set(os.environ) - set(before):
        del os.environ[name]
    os.environ.update(before)


def test_the_products_have_principals_for_these_tests_to_use():
    assert PRINCIPALS and all(principal == principal.lower() for principal in PRINCIPALS)


# --- the manifest -----------------------------------------------------------------------------------------------------

def _template() -> dict:
    return json.loads(TEMPLATE.read_text(encoding="utf-8"))


def test_the_manifest_offers_an_optional_agent_name_that_is_empty_by_default():
    setting = _template()["user_config"]["agent_name"]
    assert (setting["type"], setting["required"], setting["default"]) == ("string", False, "")
    assert setting["title"].strip() and setting["description"].strip()
    assert not {"sensitive", "multiple", "min", "max"} & set(setting)


def test_the_manifest_passes_the_setting_to_the_server_beside_the_entry_it_had():
    assert _template()["server"]["mcp_config"]["env"] == {"PYTHONIOENCODING": "utf-8", SETTING: UNSET}


def test_the_launcher_reads_the_variable_and_the_placeholder_the_manifest_passes():
    launcher = load_launcher()
    assert (launcher.AGENT_NAME, launcher.AGENT_NAME_UNSET) == (SETTING, UNSET)


def test_a_manifest_built_from_the_template_meets_the_mcpb_v04_schema_and_the_builds_rules():
    manifest = build.render_manifest("1.4.1", [{"name": "coreforged_status", "description": "Gateway status."}])
    assert manifest["user_config"] == _template()["user_config"]
    assert "MCPB v0.4 schema" in build.check_manifest(manifest, "1.4.1")


@pytest.mark.parametrize("edit", [
    lambda setting: setting.pop("title"),
    lambda setting: setting.update(type="text"),
    lambda setting: setting.update(required="no"),
    lambda setting: setting.update(placeholder="your name"),
], ids=["no title", "a type the schema doesn't know", "required not a boolean", "a key the schema doesn't know"])
def test_the_schema_check_reaches_the_setting(edit):
    manifest = build.render_manifest("1.4.1", [{"name": "coreforged_status"}])
    edit(manifest["user_config"]["agent_name"])
    with pytest.raises(build.BuildError, match=r"schema at \['user_config', 'agent_name'"):
        build.check_manifest(manifest, "1.4.1")


# --- the launcher -----------------------------------------------------------------------------------------------------

def launched(monkeypatch, capsys, setting=None, **inherited):
    """The launcher's main() with the Agent name setting as Desktop passes it (None: not passed at all) and these
    variables inherited, the CLI's main standing in for the gateway. Returns the environment the CLI starts with and
    the lines the launcher wrote to stderr after its first."""
    for name in (SETTING, *INHERITED):
        monkeypatch.delenv(name, raising=False)
    if setting is not None:
        monkeypatch.setenv(SETTING, setting)
    for name, value in inherited.items():
        monkeypatch.setenv(name, value)
    seen = []
    monkeypatch.setattr(cli, "main", lambda: seen.append(dict(os.environ)))
    monkeypatch.setattr(sys, "argv", ["coreforged_launch.py"])
    load_launcher().main()
    [environ] = seen
    out, err = capsys.readouterr()
    assert out == "", "stdout is the MCP channel"
    first, *rest = err.splitlines()
    assert first.startswith("[coreforged-launch] Python started at")
    return environ, rest


def _refusal() -> str:
    return f"[coreforged-launch] {load_launcher().AGENT_NAME_REFUSED}"


@pytest.mark.parametrize("setting, caller", [
    ("s21-agent", "s21-agent"),
    (NAME, NAME),
    ("Desk.Agent_7+b", "Desk.Agent_7+b"),
    ("  s21-agent \t", "s21-agent"),
    ("a" * 128, "a" * 128),
    ("7", "7"),
], ids=["plain", "an email", "every kind of character the rule takes", "stripped", "the longest it takes", "one digit"])
def test_an_agent_name_the_rule_takes_becomes_the_caller(monkeypatch, capsys, setting, caller):
    environ, said = launched(monkeypatch, capsys, setting)
    assert environ["COREFORGED_CALLER"] == caller and said == []
    assert environ[SETTING] == caller, "the setting stays, stripped"


def test_the_agent_name_wins_over_an_inherited_caller_which_is_still_removed(monkeypatch, capsys):
    environ, said = launched(monkeypatch, capsys, "s21-agent", COREFORGED_CALLER="s21-inherited",
                             KEYRING_DEFAULT_CALLER="s21-inherited-default")
    assert environ["COREFORGED_CALLER"] == "s21-agent" and "KEYRING_DEFAULT_CALLER" not in environ
    assert _refusal() not in said and not [line for line in said if "s21-inherited" in line]


@pytest.mark.parametrize("setting", [None, "", "   ", UNSET, f"  {UNSET} "],
                         ids=["not passed", "empty", "blank", "the placeholder", "the placeholder, padded"])
def test_an_empty_setting_or_the_unsubstituted_placeholder_sets_no_caller_and_says_nothing(monkeypatch, capsys,
                                                                                           setting):
    environ, said = launched(monkeypatch, capsys, setting)
    assert "COREFORGED_CALLER" not in environ and said == []
    assert environ.get(SETTING) == (None if setting is None else ""), "left in place, and read as empty"


@pytest.mark.parametrize("setting", [None, "", UNSET], ids=["not passed", "empty", "the placeholder"])
def test_an_inherited_caller_is_still_removed_when_the_setting_is_empty(monkeypatch, capsys, setting):
    environ, said = launched(monkeypatch, capsys, setting, COREFORGED_CALLER="s21-inherited",
                             KEYRING_DEFAULT_CALLER="s21-inherited-default")
    assert not {"COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER"} & set(environ)
    assert _refusal() not in said and not [line for line in said if "s21-inherited" in line]


@pytest.mark.parametrize("setting", [*RESERVED, *NOT_NAMES])
def test_a_name_the_rule_refuses_sets_no_caller_and_one_line_says_so_without_the_value(monkeypatch, capsys, setting):
    environ, said = launched(monkeypatch, capsys, setting, COREFORGED_CALLER="s21-inherited")
    assert "COREFORGED_CALLER" not in environ, "the inherited caller is removed and the setting isn't used"
    assert [line for line in said if "Agent name" in line] == [_refusal()]
    assert not [line for line in said if setting.strip() in line], "the value is never written out"
    assert environ[SETTING] == setting.strip(), "the setting stays, for status to say it wasn't used"


@pytest.mark.parametrize("principal", [*PRINCIPALS, *(principal.upper() for principal in PRINCIPALS)])
def test_a_products_principal_passes_through_for_the_gateway_to_answer(monkeypatch, capsys, principal):
    environ, said = launched(monkeypatch, capsys, principal)
    assert environ["COREFORGED_CALLER"] == principal and environ[SETTING] == principal and said == []


def test_the_launcher_asks_the_clis_rule_and_keeps_no_copy_of_its_own(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_NOT_A_CALLER", cli._NOT_A_CALLER | {"s21-reserved"})
    environ, said = launched(monkeypatch, capsys, "S21-Reserved")
    assert "COREFORGED_CALLER" not in environ and said == [_refusal()]
    monkeypatch.setattr(cli, "_CALLER_NAME", re.compile(r"^s21-[a-z]+$"))
    environ, said = launched(monkeypatch, capsys, "ops")
    assert "COREFORGED_CALLER" not in environ and said == [_refusal()]


# --- init --caller ----------------------------------------------------------------------------------------------------

@pytest.fixture
def project(tmp_path, monkeypatch):
    """A scratch project as the current folder, with each client's machine-wide folder under tmp_path."""
    folder = tmp_path / "proj"
    folder.mkdir()
    machine = tmp_path / "machine"
    monkeypatch.setenv("APPDATA", str(machine / "AppData" / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(machine / "AppData" / "Local"))
    monkeypatch.setenv("CODEX_HOME", str(machine / ".codex"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(machine / ".config"))
    monkeypatch.chdir(folder)
    return folder


def init(monkeypatch, *argv) -> int:
    """`coreforged-mcp init <argv>` in this process, with the first-run welcome left out. Returns the exit status."""
    import coreforged_mcp.cfmcp_welcome as welcome
    monkeypatch.setattr(welcome, "show_welcome", lambda **_: None)
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "init", *argv])
    try:
        cli.main()
    except SystemExit as e:
        return e.code
    return 0


def _snapshot(tmp_path) -> dict:
    """Every folder and file under the test's own folder and its home, with each file's bytes."""
    return {str(path): path.read_bytes() if path.is_file() else None
            for root in (tmp_path, Path.home()) for path in root.rglob("*")}


def _client_args(client) -> list:
    return ["--client", client] if client else []


def _config(client, project) -> Path:
    if client in PROJECT_FILES:
        return project / PROJECT_FILES[client][0]
    if client == "codex":
        return Path(os.environ["CODEX_HOME"]) / "config.toml"
    if client == "claude-desktop":
        return Path(cli._claude_desktop_config())
    return project / ".mcp.json"


def _env_of(client, text: str) -> dict:
    """The coreforged entry's env in a client's file, or in what --print shows for it."""
    if client == "codex":
        return tomllib.loads(text)["mcp_servers"]["coreforged"].get("env", {})
    key = PROJECT_FILES[client][1] if client in PROJECT_FILES else "mcpServers"
    return json.loads(text)[key]["coreforged"].get("env", {})


def _buyers_loadouts(loadouts: dict) -> None:
    path = Path.home() / ".coreforged" / "loadouts.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"loadouts": loadouts}), encoding="utf-8")


@pytest.mark.parametrize("client", [None, *CLIENTS])
def test_init_caller_writes_the_caller_into_each_clients_entry(project, monkeypatch, capsys, client):
    assert init(monkeypatch, *_client_args(client), "--caller", NAME) == 0
    assert _env_of(client, _config(client, project).read_text(encoding="utf-8")) == {"COREFORGED_CALLER": NAME}
    out = capsys.readouterr().out
    assert cli.INIT_CALLER_SET.format(caller=NAME) in out and "loadout declares" not in out


@pytest.mark.parametrize("client", CLIENTS)
def test_init_print_shows_the_caller_in_each_clients_entry_and_writes_nothing(project, tmp_path, monkeypatch, capsys,
                                                                             client):
    before = _snapshot(tmp_path)
    assert init(monkeypatch, "--client", client, "--print", "--caller", NAME) == 0
    assert _snapshot(tmp_path) == before
    first, shown = capsys.readouterr().out.split("\n", 1)
    assert first == cli.INIT_PRINT.format(path=_config(client, project))
    assert _env_of(client, shown) == {"COREFORGED_CALLER": NAME}


def test_init_caller_is_stripped_as_the_launcher_strips_the_setting(project, monkeypatch):
    assert init(monkeypatch, f"--caller=  {NAME} \t") == 0
    assert _env_of(None, (project / ".mcp.json").read_text(encoding="utf-8")) == {"COREFORGED_CALLER": NAME}


@pytest.mark.parametrize("client", [None, "cursor", "codex"])
@pytest.mark.parametrize("loadout", ["default", "s21-mine", "s21-blank-caller", "s21-number-caller", "s21-no-such"])
def test_a_loadout_that_declares_no_caller_takes_init_caller(project, monkeypatch, capsys, client, loadout):
    _buyers_loadouts({"s21-mine": {"plugins": ["keyring"]},
                      "s21-blank-caller": {"plugins": ["keyring"], "caller": " "},
                      "s21-number-caller": {"plugins": ["keyring"], "caller": 7}})
    assert init(monkeypatch, *_client_args(client), "--loadout", loadout, "--caller", NAME) == 0
    written = _env_of(client, _config(client, project).read_text(encoding="utf-8"))
    assert written == {"COREFORGED_LOADOUT": loadout, "COREFORGED_CALLER": NAME}
    out, err = capsys.readouterr()
    assert cli.INIT_CALLER_SET.format(caller=NAME) in out and "loadout declares" not in out
    assert err == "", "no warning that a caller wasn't set: --caller set it"


HOWS = {"plain": [], "cursor": ["--client", "cursor"], "codex": ["--client", "codex"], "print": ["--print"]}


@pytest.mark.parametrize("how", HOWS)
@pytest.mark.parametrize("name", [*RESERVED, *NOT_NAMES, "", "   "])
def test_init_refuses_a_caller_the_rule_refuses_and_writes_nothing(project, tmp_path, monkeypatch, capsys, how,
                                                                  name):
    before = _snapshot(tmp_path)
    assert init(monkeypatch, *HOWS[how], f"--caller={name}") == 1
    assert _snapshot(tmp_path) == before
    out, err = capsys.readouterr()
    assert out == "" and err == cli.INIT_CALLER_NOT_A_NAME + "\n"
    if name in NOT_NAMES:
        assert name not in err


@pytest.mark.parametrize("how", HOWS)
@pytest.mark.parametrize("principal", [*PRINCIPALS, *(principal.upper() for principal in PRINCIPALS),
                                       *(f" {principal} " for principal in PRINCIPALS)])
def test_init_refuses_a_products_principal_and_writes_nothing(project, tmp_path, monkeypatch, capsys, how, principal):
    before = _snapshot(tmp_path)
    assert init(monkeypatch, *HOWS[how], f"--caller={principal}") == 1
    assert _snapshot(tmp_path) == before
    out, err = capsys.readouterr()
    assert out == "" and err == cli.INIT_CALLER_A_PRODUCTS + "\n" and principal.strip() not in err


@pytest.mark.parametrize("how", HOWS)
@pytest.mark.parametrize("loadout", ["analytics", "paid-media", "s21-declares", "s21-declares-a-reserved-name"])
def test_init_refuses_a_caller_beside_a_loadout_that_declares_its_own(project, tmp_path, monkeypatch, capsys, how,
                                                                      loadout):
    _buyers_loadouts({"s21-declares": {"plugins": ["keyring"], "caller": "s21-loadouts-own"},
                      "s21-declares-a-reserved-name": {"plugins": ["keyring"], "caller": "admin"}})
    assert cli._load_all_loadouts()[loadout]["caller"], "the loadout declares a caller"
    before = _snapshot(tmp_path)
    assert init(monkeypatch, *HOWS[how], "--loadout", loadout, f"--caller={NAME}") == 1
    assert _snapshot(tmp_path) == before
    out, err = capsys.readouterr()
    assert out == "" and err == cli.INIT_CALLER_LOADOUT_HAS_ONE.format(loadout=loadout) + "\n" and NAME not in err


def test_inits_help_names_caller(monkeypatch, capsys):
    assert init(monkeypatch, "--help") == 0
    assert "--caller" in capsys.readouterr().out


def test_a_refused_caller_is_the_processs_exit_status_and_a_taken_one_is_written(tmp_path):
    home, project = home_of(tmp_path), project_of(tmp_path)
    first_run_done(home)
    refused = run_cli(home, project, "init", "--caller=admin")
    assert refused.returncode == 1 and refused.stdout == "" and not (project / ".mcp.json").exists()
    assert cli.INIT_CALLER_NOT_A_NAME in refused.stderr
    taken = run_cli(home, project, "init", f"--caller={NAME}")
    assert taken.returncode == 0, taken.stderr
    assert _env_of(None, (project / ".mcp.json").read_text(encoding="utf-8")) == {"COREFORGED_CALLER": NAME}


CHILD = """
import json, sys
from coreforged_mcp import cfmcp_cli
sys.argv = ["coreforged-mcp", "--quiet", "init", "--print", "--caller=" + sys.argv[1]]
try:
    cfmcp_cli.main()
    status = 0
except SystemExit as e:
    status = e.code
print(json.dumps({"status": status, "gateway": "coreforged_mcp.cfmcp_gateway" in sys.modules}))
"""


@pytest.mark.parametrize("name, status", [(NAME, 0), (PRINCIPALS[0], 1), ("admin", 1)])
def test_init_caller_reads_the_principals_without_importing_the_gateway(tmp_path, name, status):
    """cfmcp_gateway.py docks every plugin when it is imported. A fresh process shows what init imports."""
    home = home_of(tmp_path)
    ran = subprocess.run([sys.executable, "-c", CHILD, name], cwd=str(tmp_path), capture_output=True, text=True,
                         encoding="utf-8", errors="replace", timeout=240, env=child_env(home),
                         stdin=subprocess.DEVNULL)
    assert ran.returncode == 0, ran.stderr
    assert json.loads(ran.stdout.strip().splitlines()[-1]) == {"status": status, "gateway": False}


# --- one rule ---------------------------------------------------------------------------------------------------------

def _intake_assignments() -> dict:
    """Each module-level assignment to _CALLER and _NOT_A_CALLER in cfkr_intake.py, read from its source: importing it
    puts the KeyRing's folder on sys.path and loads its modules."""
    found = {}
    for node in ast.parse(INTAKE.read_text(encoding="utf-8")).body:
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                if isinstance(target, ast.Name) and target.id in ("_CALLER", "_NOT_A_CALLER"):
                    found.setdefault(target.id, []).append(node.value)
    return found


def test_the_clis_rule_for_a_caller_is_intakes():
    found = _intake_assignments()
    assert sorted(found) == ["_CALLER", "_NOT_A_CALLER"] and all(len(values) == 1 for values in found.values()), (
        "each is set once, at the module's top level")
    [compiled], [reserved] = found["_CALLER"], found["_NOT_A_CALLER"]
    assert isinstance(compiled, ast.Call) and ast.unparse(compiled.func) == "re.compile"
    assert len(compiled.args) == 1 and not compiled.keywords, "a pattern, and no flags"
    assert cli._CALLER_NAME.pattern == ast.literal_eval(compiled.args[0])
    assert cli._CALLER_NAME.flags == re.compile("").flags
    assert cli._NOT_A_CALLER == ast.literal_eval(reserved)
