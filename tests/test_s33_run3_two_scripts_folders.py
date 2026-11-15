# INTENT: code does pin this Python's default and user scripts folders to two different folders that hold no launcher; check expects nothing to tell the two apart, so an _own_scripts_folders that drops the pip install --user folder passed the checks of the scripts-folders test and of the stand-in pin tests (CipherWard's probe V1); spec says CipherWard's note 1 on E-1732 (UNBOXING-228 S-33, run 3)
"""The stand-in pins this Python's two scripts folders to two different folders, so a lost one shows (UNBOXING-228 S-33,
run 3: CipherWard's note 1 on E-1732).

With one folder for both the default scheme and the user scheme, an `_own_scripts_folders` that dropped the `pip install
--user` folder still passed the checks of test_this_pythons_scripts_folders_are_the_default_schemes_then_the_user_schemes: the
folder it kept was the one both schemes answered with. With two, the same checks fail on that function. This file is staged
with tests/proposed_154_s33/desktop_launcher_fixtures.py.proposed, which it tests, and sits with it. The fixtures are
imported here, so the tests hold with or without the staged conftest.py.
"""
import os
import sysconfig

import pytest

import desktop_launcher_fixtures as fixtures
from coreforged_mcp import cfmcp_cli as cli
from desktop_launcher_fixtures import _stand_in_launcher, _the_launcher_every_test_sees_is_a_stand_in  # noqa: F401

pytestmark = pytest.mark.skipif(sysconfig.get_default_scheme() == sysconfig.get_preferred_scheme("user"),
                                reason="this Python has one scheme for both, so there is no second folder to lose")


def _the_checks_of_the_scripts_folders_test(folders):
    """The three checks of test_s33_rc_launcher_and_args.py's test_this_pythons_scripts_folders_are_the_default_schemes_then_
    the_user_schemes."""
    assert folders[0] == sysconfig.get_path("scripts")
    assert sysconfig.get_path("scripts", sysconfig.get_preferred_scheme("user")) in folders
    assert len(folders) == len(set(folders))


def test_the_pin_gives_the_two_schemes_two_different_folders_and_neither_holds_a_launcher():
    default = sysconfig.get_path("scripts", sysconfig.get_default_scheme())
    user = sysconfig.get_path("scripts", sysconfig.get_preferred_scheme("user"))
    assert default != user
    assert not any(os.path.isfile(os.path.join(folder, cli._LAUNCHER_FILE)) for folder in (default, user))


def test_the_real_function_passes_the_checks_under_the_pin():
    _the_checks_of_the_scripts_folders_test(cli._own_scripts_folders())


def test_a_function_that_drops_the_user_folder_fails_the_checks_under_the_pin(monkeypatch):
    monkeypatch.setattr(cli, "_own_scripts_folders",
                        lambda: [sysconfig.get_path("scripts", sysconfig.get_default_scheme())])
    with pytest.raises(AssertionError):
        _the_checks_of_the_scripts_folders_test(cli._own_scripts_folders())


def test_a_function_that_drops_the_default_folder_fails_them_too(monkeypatch):
    monkeypatch.setattr(cli, "_own_scripts_folders",
                        lambda: [sysconfig.get_path("scripts", sysconfig.get_preferred_scheme("user"))])
    with pytest.raises(AssertionError):
        _the_checks_of_the_scripts_folders_test(cli._own_scripts_folders())


def test_a_pin_given_one_folder_still_gives_two_different_ones(tmp_path, monkeypatch):
    fixtures.pin_scripts_folders(monkeypatch, str(tmp_path / "pinned"))
    assert sysconfig.get_path("scripts") == str(tmp_path / "pinned")
    assert sysconfig.get_path("scripts", sysconfig.get_preferred_scheme("user")) != str(tmp_path / "pinned")
    assert len(cli._own_scripts_folders()) == 2
