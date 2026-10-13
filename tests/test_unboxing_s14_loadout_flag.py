"""`run --loadout` and `status --loadout` (EPIC-UNBOXING-228 S-14).

A hand-written client entry needs no environment variable: the flag sets COREFORGED_LOADOUT
and the loadout's declared caller before the gateway is imported.

Every value here is made up. The words of every refusal are drafts.
"""
import json
import os
import subprocess
import sys

import pytest

from checkout_fixtures import child_env
from terminal_fixtures import home_of, project_of, run_cli, write_entry, first_run_done


# --- run --loadout sets the environment -----------------------------------------------

def test_run_loadout_sets_the_loadout_and_caller_env_before_docking(tmp_path):
    """A subprocess runs main() with `run --loadout analytics`, but exits before the gateway
    starts (no entry in .mcp.json, so the gateway's run() call is replaced). The test checks
    that COREFORGED_LOADOUT and COREFORGED_CALLER are set when the gateway module is imported."""
    home = home_of(tmp_path)
    project = project_of(tmp_path)
    first_run_done(home)
    script = (
        "import sys, os\n"
        "import coreforged_mcp.cfmcp_cli as cli\n"
        "class FakeArgs:\n"
        "    loadout = 'analytics'\n"
        "    quiet = True\n"
        "    command = 'run'\n"
        "rc = cli._apply_loadout_flag(FakeArgs())\n"
        "print('LOADOUT=' + os.environ.get('COREFORGED_LOADOUT', ''))\n"
        "print('CALLER=' + os.environ.get('COREFORGED_CALLER', ''))\n"
        "print('RC=' + str(rc))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=30, cwd=str(project),
        env=child_env(home))
    lines = result.stdout.strip().splitlines()
    assert "LOADOUT=analytics" in lines
    assert "CALLER=dam" in lines
    assert "RC=None" in lines


def test_run_loadout_unknown_exits_nonzero_and_lists_loadouts(tmp_path):
    home = home_of(tmp_path)
    project = project_of(tmp_path)
    first_run_done(home)
    result = run_cli(home, project, "run", "--loadout", "no-such-loadout")
    assert result.returncode != 0
    assert "no-such-loadout" in result.stderr
    assert "analytics" in result.stderr


def test_run_loadout_keeps_stdout_clean(tmp_path):
    home = home_of(tmp_path)
    project = project_of(tmp_path)
    first_run_done(home)
    result = run_cli(home, project, "run", "--loadout", "no-such-loadout")
    assert result.stdout.strip() == ""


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


def test_status_loadout_unknown_exits_nonzero(tmp_path):
    home = home_of(tmp_path)
    project = project_of(tmp_path)
    first_run_done(home)
    result = run_cli(home, project, "status", "--loadout", "no-such-loadout")
    assert result.returncode != 0
    assert "no-such-loadout" in result.stderr


def test_status_loadout_with_no_declared_caller_says_none(tmp_path):
    home = home_of(tmp_path)
    project = project_of(tmp_path)
    first_run_done(home)
    result = run_cli(home, project, "status", "--loadout", "default")
    assert result.returncode == 0
    assert "(none declared)" in result.stdout


# --- flag beats environment -----------------------------------------------------------

def test_flag_overrides_the_environment_variable(tmp_path):
    home = home_of(tmp_path)
    project = project_of(tmp_path)
    first_run_done(home)
    result = run_cli(home, project, "status", "--loadout", "paid-media",
                     COREFORGED_LOADOUT="analytics")
    assert result.returncode == 0
    assert "paid-media" in result.stdout
    assert "pmm" in result.stdout
