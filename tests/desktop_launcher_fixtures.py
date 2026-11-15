# INTENT: code does pin this Python's default and user scripts folders to two different folders that hold no launcher, so init finds the stand-in on a machine that has the package installed and an _own_scripts_folders that drops the pip install --user folder is caught; check expects one folder for both schemes (the file as d2c2890 committed it, with a docstring that predates the hardening), which hides that loss; spec says CipherWard's note 1 on E-1732 (UNBOXING-228 S-33, run 3)
"""A stand-in coreforged-mcp launcher that every test sees first, so what a test of init for Claude Desktop finds does not
depend on what this machine has installed (EPIC-UNBOXING-228 S-33).

Desktop's entry needs an absolute command, and cfmcp_cli._client_launch looks for one on the machine, in this order: the
launcher that is running; one in this Python's own scripts folders (_own_scripts_folders: the default scheme's, then the user
scheme's, where `pip install --user` puts it); one in each absolute PATH entry that isn't the working directory, looked for by
the launcher's file name, since init asks no shutil.which; then this Python with -m where the package is installed. A test
that ran init for Desktop and said nothing of this passed on a machine with coreforged-mcp installed and failed on one
without: 41 tests in four files, found by a pytest plugin that hides the launcher and the install. With the stand-in, in the
pytest process:

- PATH starts with the stand-in's folder, so init finds the stand-in there;
- this Python's two scripts folders, the default scheme's and the user scheme's, are pinned to two different folders that
  hold no launcher (pin_scripts_folders), so a machine that has the package installed finds the stand-in too, and an
  _own_scripts_folders that drops either folder shows in a test of it;
- shutil.which("coreforged-mcp") answers with the stand-in, whatever else was patched before it. Init does not ask it, so
  this matters to a test that does.

A child Python that a test starts is not pinned. child_env copies the environment, so its PATH starts with the stand-in's
folder, but it reads its own sysconfig: where the package is installed it finds that launcher first. A test that starts a
child for init stubs `_own_scripts_folders` in it (the S-09 test does).

A test of "no launcher" patches `_own_scripts_folders` and sets PATH itself, after this has run. The stand-in is an empty
file: nothing starts it. This module imports nothing of the package, so it can load before conftest.py puts this checkout's
src/ first.
"""
import os
import shutil
import sys
import sysconfig

import pytest

_NAMES = ("coreforged-mcp", "coreforged-mcp.exe")


def pin_scripts_folders(monkeypatch, folder: str, user_folder: str | None = None) -> None:
    """Make this Python's scripts folders, which init looks in before PATH (cfmcp_cli._own_scripts_folders reads them from
    sysconfig), two different folders that hold no launcher: the default scheme's is ``folder``, and the user scheme's is
    ``user_folder`` (``folder`` with -user after it when none is given). A machine that has coreforged-mcp installed then
    behaves as one that has not, and init finds the stand-in on PATH. There are two folders and not one so that an
    _own_scripts_folders that drops the user scheme's folder shows. Every copy of the module sees the pin, and sysconfig
    answers as it did for anything else."""
    real = sysconfig.get_path
    default, user = sysconfig.get_default_scheme(), sysconfig.get_preferred_scheme("user")
    answers = {user: user_folder or folder + "-user", default: folder}  # one scheme under both names answers with ``folder``

    def get_path(name, scheme=None, vars=None, expand=True):
        if name == "scripts" and vars is None and expand and (scheme is None or scheme in answers):
            return answers[default if scheme is None else scheme]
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
    stand_in_folder = os.path.dirname(_stand_in_launcher)
    pin_scripts_folders(monkeypatch, os.path.join(stand_in_folder, "no-scripts-folder-here"),
                        os.path.join(stand_in_folder, "no-user-scripts-folder-here"))
