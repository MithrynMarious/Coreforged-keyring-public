"""A stand-in coreforged-mcp launcher that every test sees first, so what a test of init for Claude Desktop finds does not
depend on what this machine has installed (EPIC-UNBOXING-228 S-33).

Desktop's entry needs an absolute command, and cfmcp_cli._client_launch looks for one on the machine: the launcher that
is running, the one PATH finds, then this Python with -m where the package is installed. A test that ran init for
Desktop and said nothing of this passed on a machine with coreforged-mcp installed and failed on one without: 41 tests in
four files, found by a pytest plugin that hides the launcher and the install. With the stand-in:

- in this process, shutil.which("coreforged-mcp") answers with the stand-in, whatever else was patched before it;
- in a child Python, PATH starts with the stand-in's folder, since child_env copies the environment.

A test of "no launcher" patches shutil.which itself, or sets PATH for its child, after this has run. The stand-in is an
empty file: nothing starts it. This module imports nothing of the package, so it can load before conftest.py puts this
checkout's src/ first.
"""
import os
import shutil
import sys
import sysconfig

import pytest

_NAMES = ("coreforged-mcp", "coreforged-mcp.exe")


def pin_scripts_folders(monkeypatch, folder: str) -> None:
    """Make this Python's scripts folders, which init looks in before PATH (cfmcp_cli._own_scripts_folders reads them from
    sysconfig), the one ``folder``, which holds no launcher: a machine that has coreforged-mcp installed then behaves as one
    that has not, and init finds the stand-in on PATH. Every copy of the module sees it, and sysconfig answers as it did for
    anything else."""
    real = sysconfig.get_path
    ours = {sysconfig.get_default_scheme(), sysconfig.get_preferred_scheme("user")}

    def get_path(name, scheme=None, vars=None, expand=True):
        if name == "scripts" and vars is None and expand and (scheme is None or scheme in ours):
            return folder
        return real(name, vars=vars, expand=expand) if scheme is None else real(name, scheme, vars, expand)

    monkeypatch.setattr(sysconfig, "get_path", get_path)


@pytest.fixture(scope="session")
def _stand_in_launcher(tmp_path_factory) -> str:
    """The stand-in's path: an empty coreforged-mcp file in a folder of its own."""
    folder = tmp_path_factory.mktemp("stand-in-launcher")
    launcher = folder / ("coreforged-mcp.exe" if sys.platform == "win32" else "coreforged-mcp")
    launcher.write_text("", encoding="utf-8")
    launcher.chmod(0o755)
    return str(launcher)


# The name sorts after the autouse fixtures in conftest.py, which pytest sets up in name order: this one shares their
# monkeypatch, so it must be set up after the guard that checks the package's modules at teardown, or a test that
# patches os.path would still have it patched when the guard runs.
@pytest.fixture(autouse=True)
def _the_launcher_every_test_sees_is_a_stand_in(_stand_in_launcher, monkeypatch):
    real_which = shutil.which

    def which(cmd, *args, **kwargs):
        if str(cmd).lower() in _NAMES:
            return _stand_in_launcher
        return real_which(cmd, *args, **kwargs)

    monkeypatch.setattr(shutil, "which", which)
    monkeypatch.setenv("PATH", os.path.dirname(_stand_in_launcher) + os.pathsep + os.environ.get("PATH", ""))
    pin_scripts_folders(monkeypatch, os.path.join(os.path.dirname(_stand_in_launcher), "no-scripts-folder-here"))
