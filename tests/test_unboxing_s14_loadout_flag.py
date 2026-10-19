"""`run --loadout` and `status --loadout` (EPIC-UNBOXING-228 S-14).

A hand-written client entry needs no environment variable: the flag sets COREFORGED_LOADOUT
and the loadout's declared caller before the gateway is imported.

Every value here is made up. The wording of every refusal and notice was approved on 2026-10-13.
"""
import json
import os
import subprocess
import sys

import pytest

from checkout_fixtures import child_env
from terminal_fixtures import home_of, project_of, run_cli, write_entry, first_run_done


# --- run --loadout sets the environment before the gateway import ----------------

def test_run_loadout_sets_the_env_before_the_gateway_import_and_flag_beats_env(tmp_path):
    """A subprocess runs `run --loadout analytics` with COREFORGED_LOADOUT=paid-media and
    COREFORGED_CALLER=pmm already in the environment.  A meta-path finder intercepts the
    gateway import to print what the env holds at that instant and then exit.  The flag's
    values (analytics, dam) must appear, not the environment's (paid-media, pmm)."""
    home = home_of(tmp_path)
    first_run_done(home)
    script = (
        "import importlib, importlib.abc, importlib.machinery, sys, os\n"
        "class GatewayTrap(importlib.abc.MetaPathFinder):\n"
        "    def find_spec(self, fullname, path, target=None):\n"
        "        if fullname == 'coreforged_mcp.cfmcp_gateway':\n"
        "            print('LOADOUT=' + os.environ.get('COREFORGED_LOADOUT', ''), flush=True)\n"
        "            print('CALLER=' + os.environ.get('COREFORGED_CALLER', ''), flush=True)\n"
        "            sys.exit(0)\n"
        "        return None\n"
        "sys.meta_path.insert(0, GatewayTrap())\n"
        "sys.argv = ['coreforged-mcp', '--quiet', 'run', '--loadout', 'analytics']\n"
        "from coreforged_mcp.cfmcp_cli import main\n"
        "main()\n"
    )
    project = project_of(tmp_path)
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=30, cwd=str(project),
        env=child_env(home, COREFORGED_LOADOUT="paid-media", COREFORGED_CALLER="pmm"))
    lines = result.stdout.strip().splitlines()
    assert "LOADOUT=analytics" in lines, f"stdout: {result.stdout!r}\nstderr: {result.stderr!r}"
    assert "CALLER=dam" in lines, f"stdout: {result.stdout!r}\nstderr: {result.stderr!r}"


def test_run_loadout_unknown_exits_nonzero_and_lists_loadouts(tmp_path):
    home = home_of(tmp_path)
    project = project_of(tmp_path)
    first_run_done(home)
    result = run_cli(home, project, "run", "--loadout", "no-such-loadout")
    assert result.returncode != 0
    assert "no-such-loadout" in result.stderr
    assert "analytics" in result.stderr


def test_run_loadout_keeps_stdout_clean_on_a_fresh_home(tmp_path):
    """A fresh HOME where the welcome hasn't been seen: `run --loadout analytics` must
    produce nothing on stdout.  Before S-14 added `run` to _KEEPS_STDOUT_CLEAN, the
    welcome leaked onto stdout during a gateway run (a pre-existing protocol bug)."""
    home = home_of(tmp_path)
    script = (
        "import importlib, importlib.abc, sys, os\n"
        "class GatewayTrap(importlib.abc.MetaPathFinder):\n"
        "    def find_spec(self, fullname, path, target=None):\n"
        "        if fullname == 'coreforged_mcp.cfmcp_gateway':\n"
        "            sys.exit(0)\n"
        "        return None\n"
        "sys.meta_path.insert(0, GatewayTrap())\n"
        "sys.argv = ['coreforged-mcp', 'run', '--loadout', 'analytics']\n"
        "from coreforged_mcp.cfmcp_cli import main\n"
        "main()\n"
    )
    project = project_of(tmp_path)
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=30, cwd=str(project),
        env=child_env(home))
    assert result.stdout.strip() == "", f"stdout should be empty but was: {result.stdout!r}"


# --- status --loadout shows the profile without docking --------------------------------

def test_status_loadout_shows_plugins_and_caller(tmp_path):
    home = home_of(tmp_path)
    project = project_of(tmp_path)
    first_run_done(home)
    result = run_cli(home, project, "status", "--loadout", "analytics")
    assert result.returncode == 0
    out = result.stdout
    assert "analytics" in out
    assert "dam" in out
    assert "digital-analytics" in out


def test_status_loadout_does_not_import_the_gateway(tmp_path):
    home = home_of(tmp_path)
    project = project_of(tmp_path)
    first_run_done(home)
    script = (
        "import sys, os\n"
        "sys.argv = ['coreforged-mcp', '--quiet', 'status', '--loadout', 'analytics']\n"
        "from coreforged_mcp.cfmcp_cli import main\n"
        "main()\n"
        "print('gateway_imported=' + str('coreforged_mcp.cfmcp_gateway' in sys.modules))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=30, cwd=str(project),
        env=child_env(home))
    assert "gateway_imported=False" in result.stdout


def test_status_loadout_unknown_exits_nonzero_and_lists_available(tmp_path):
    home = home_of(tmp_path)
    project = project_of(tmp_path)
    first_run_done(home)
    result = run_cli(home, project, "status", "--loadout", "no-such-loadout")
    assert result.returncode != 0
    assert "no-such-loadout" in result.stderr
    assert "analytics" in result.stderr


def test_status_loadout_with_no_declared_caller_says_none(tmp_path):
    home = home_of(tmp_path)
    project = project_of(tmp_path)
    first_run_done(home)
    result = run_cli(home, project, "status", "--loadout", "default")
    assert result.returncode == 0
    assert "(none declared)" in result.stdout


# --- a buyer's loadout that isn't an object ----------------------------------------

def _broken_user_loadout(home):
    """The buyer's own loadouts.json, with a profile whose value is text instead of an object."""
    (home / ".coreforged" / "loadouts.json").write_text(
        json.dumps({"loadouts": {"broken": "not an object"}}), encoding="utf-8")


@pytest.mark.parametrize("command", ["status", "run"])
def test_a_user_loadout_that_is_not_an_object_reads_as_unknown_with_no_traceback(tmp_path, command):
    home = home_of(tmp_path)
    project = project_of(tmp_path)
    first_run_done(home)
    _broken_user_loadout(home)
    result = run_cli(home, project, command, "--loadout", "broken")
    assert result.returncode == 1 and result.stdout == "" and "Traceback" not in result.stderr, result.stderr
    assert "No loadout named 'broken'." in result.stderr
    assert "analytics" in result.stderr.split("The loadouts installed are: ", 1)[1]
    assert "broken" not in result.stderr.split("The loadouts installed are: ", 1)[1]


def test_the_gateway_skips_a_user_loadout_that_is_not_an_object(tmp_path):
    """The gateway's own loader skips it too. The loadout list still answers, and an entry that names it gets the
    defaults, as for any unknown loadout, where the gateway used to stop with a traceback."""
    home = home_of(tmp_path)
    project = project_of(tmp_path)
    first_run_done(home)
    _broken_user_loadout(home)
    write_entry(project, {"COREFORGED_LOADOUT": "analytics"})
    listed = run_cli(home, project, "call", "coreforged_loadout_list")
    assert listed.returncode == 0, listed.stderr
    loadouts = json.loads(listed.stdout)
    assert "analytics" in loadouts and "broken" not in loadouts
    write_entry(project, {"COREFORGED_LOADOUT": "broken"})
    ran = run_cli(home, project, "call", "keyring_list_available")
    assert ran.returncode == 0 and "Traceback" not in ran.stderr, ran.stderr


# --- an entry's args, read as run reads them -----------------------------------------------------------------------

@pytest.mark.parametrize("args,flag", [
    (["run"], None),
    (["run", "--loadout", "analytics"], "analytics"),
    (["run", "--loadout=analytics"], "analytics"),
    (["run", "--load", "analytics"], "analytics"),
    (["--quiet", "run", "--loadout", "paid-media"], "paid-media"),
    (["run", "coreforged-mcp", "run", "--loadout", "analytics"], "analytics"),
    (["status", "--loadout", "analytics"], None),
    ([], None),
])
def test_an_entrys_loadout_flag_is_read_as_run_reads_it(args, flag):
    """The words after the entry's last "run", read with run's own arguments."""
    from coreforged_mcp import cfmcp_cli
    assert cfmcp_cli.loadout_flag_of(args) == flag


def test_an_entry_whose_flag_has_no_value_is_refused_in_argparses_words():
    from coreforged_mcp import cfmcp_terminal
    with pytest.raises(cfmcp_terminal.Refused) as refusal:
        cfmcp_terminal.launch_values_of({"args": ["run", "--loadout"]})
    assert str(refusal.value) == "argument --loadout: expected one argument"


# --- the flag decides the plugins too ----------------------------------------------

def test_run_loadout_drops_coreforged_plugins_before_the_gateway_import(tmp_path):
    """COREFORGED_PLUGINS=keyring is in the environment, which the gateway would rank above the loadout. The flag's
    loadout decides the plugins, so the variable is gone when the gateway is imported, as `status --loadout` assumes."""
    home = home_of(tmp_path)
    first_run_done(home)
    script = (
        "import importlib.abc, sys, os\n"
        "class GatewayTrap(importlib.abc.MetaPathFinder):\n"
        "    def find_spec(self, fullname, path, target=None):\n"
        "        if fullname == 'coreforged_mcp.cfmcp_gateway':\n"
        "            print('PLUGINS=' + os.environ.get('COREFORGED_PLUGINS', '(unset)'), flush=True)\n"
        "            print('LOADOUT=' + os.environ.get('COREFORGED_LOADOUT', ''), flush=True)\n"
        "            sys.exit(0)\n"
        "        return None\n"
        "sys.meta_path.insert(0, GatewayTrap())\n"
        "sys.argv = ['coreforged-mcp', '--quiet', 'run', '--loadout', 'analytics']\n"
        "from coreforged_mcp.cfmcp_cli import main\n"
        "main()\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=30, cwd=str(project_of(tmp_path)),
        env=child_env(home, COREFORGED_PLUGINS="keyring"))
    lines = result.stdout.strip().splitlines()
    assert "PLUGINS=(unset)" in lines and "LOADOUT=analytics" in lines, (result.stdout, result.stderr)


# --- a skipped profile is named, once -------------------------------------------------------------------------------

def _skipped_lines(stderr, name, home):
    path = str(home / ".coreforged" / "loadouts.json")
    return [line for line in stderr.splitlines() if f"'{name}'" in line and path in line]


def test_a_skipped_profile_is_named_on_stderr_with_its_file(tmp_path):
    home = home_of(tmp_path)
    project = project_of(tmp_path)
    first_run_done(home)
    _broken_user_loadout(home)
    result = run_cli(home, project, "status", "--loadout", "broken")
    assert len(_skipped_lines(result.stderr, "broken", home)) == 1, result.stderr


def test_a_broken_profile_named_like_a_bundled_one_leaves_the_bundled_one_and_says_so(tmp_path):
    """The buyer's "analytics" isn't an object, so the bundled "analytics" stays in force, and the skip is named, not
    silent."""
    home = home_of(tmp_path)
    project = project_of(tmp_path)
    first_run_done(home)
    (home / ".coreforged" / "loadouts.json").write_text(
        json.dumps({"loadouts": {"analytics": "not an object"}}), encoding="utf-8")
    result = run_cli(home, project, "status", "--loadout", "analytics")
    assert result.returncode == 0 and "Caller: dam" in result.stdout, result.stderr
    assert len(_skipped_lines(result.stderr, "analytics", home)) == 1, result.stderr


def test_a_skipped_profile_is_named_once_when_both_loaders_read_it(tmp_path):
    """An entry that names its loadout in args reads the profiles twice in one process: the CLI's loader for the flag,
    then the gateway's as it docks. The skip is still named once."""
    home = home_of(tmp_path)
    project = project_of(tmp_path)
    first_run_done(home)
    _broken_user_loadout(home)
    write_entry(project, None, args=["run", "--loadout", "analytics"])
    result = run_cli(home, project, "call", "keyring_list_available")
    assert result.returncode == 0, result.stderr
    assert len(_skipped_lines(result.stderr, "broken", home)) == 1, result.stderr
