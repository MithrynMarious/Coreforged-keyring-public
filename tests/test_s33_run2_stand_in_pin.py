"""The stand-in launcher pins this Python's scripts folders, so every machine gets the same launcher
(UNBOXING-228 S-33, run 2: CipherWard's finding 4 on E-1725).

init looks in this Python's own scripts folders before PATH (cfmcp_cli._own_scripts_folders, which reads sysconfig), so a
machine that has coreforged-mcp installed would hand init its own launcher and not the stand-in on PATH. The stand-in pins
those folders to one that holds none; `pin_scripts_folders` is how. The fixtures are imported here, so these tests hold
with or without the staged conftest.py.
"""
import os
import sysconfig

import pytest

import desktop_launcher_fixtures as fixtures
from coreforged_mcp import cfmcp_cli as cli
from desktop_launcher_fixtures import _stand_in_launcher, _the_launcher_every_test_sees_is_a_stand_in  # noqa: F401


def test_init_finds_the_stand_in_launcher_in_this_process(_stand_in_launcher):
    found = cli._client_launch("claude-desktop")[0]
    assert os.path.normcase(found) == os.path.normcase(_stand_in_launcher), (found, cli._own_scripts_folders())


def test_a_machine_that_has_the_package_installed_gets_the_stand_in_too(tmp_path, monkeypatch, _stand_in_launcher):
    installed = tmp_path / "this-pythons-scripts"
    installed.mkdir()
    decoy = installed / cli._LAUNCHER_FILE
    decoy.write_text("", encoding="utf-8")
    decoy.chmod(0o755)
    before = sysconfig.get_path

    def on_a_machine_with_the_install(name, scheme=None, vars=None, expand=True):
        if name == "scripts":
            return str(installed)
        return before(name, vars=vars, expand=expand) if scheme is None else before(name, scheme, vars, expand)

    monkeypatch.setattr(sysconfig, "get_path", on_a_machine_with_the_install)
    assert cli._client_launch("claude-desktop")[0] == str(decoy), "without the pin, init takes the installed launcher"
    fixtures.pin_scripts_folders(monkeypatch, str(tmp_path / "no-scripts-folder-here"))
    assert not any(os.path.isfile(os.path.join(folder, cli._LAUNCHER_FILE)) for folder in cli._own_scripts_folders())
    found = cli._client_launch("claude-desktop")[0]
    assert os.path.normcase(found) == os.path.normcase(_stand_in_launcher), "with it, init takes the stand-in"


def test_the_pin_answers_only_for_the_scripts_folders(tmp_path, monkeypatch):
    real = {name: sysconfig.get_path(name) for name in ("stdlib", "purelib", "include")}
    fixtures.pin_scripts_folders(monkeypatch, str(tmp_path / "pinned"))
    assert {name: sysconfig.get_path(name) for name in real} == real
    assert sysconfig.get_path("scripts") == str(tmp_path / "pinned")
    other = sysconfig.get_path("scripts", vars={"base": str(tmp_path / "elsewhere")}, scheme="posix_prefix")
    assert other != str(tmp_path / "pinned"), "a call that names its own variables is not ours to answer"


def test_this_pythons_scripts_folders_still_read_as_the_default_scheme_then_the_user_scheme(tmp_path, monkeypatch):
    fixtures.pin_scripts_folders(monkeypatch, str(tmp_path / "pinned"))
    folders = cli._own_scripts_folders()
    assert folders[0] == sysconfig.get_path("scripts")
    assert sysconfig.get_path("scripts", sysconfig.get_preferred_scheme("user")) in folders
    assert len(folders) == len(set(folders))
