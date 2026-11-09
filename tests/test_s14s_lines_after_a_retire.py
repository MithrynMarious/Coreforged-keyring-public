"""Every line after a retire says the standing yes's signature was retired and that each product needs a new yes: the
menu switch's log line and the words its answer shows, and dock-clear's line when the file changed under its lock.
Where nothing was retired, the old words stay.

Safety: test_s14i_standing_hold's stand-ins (its fresh fixture), through test_s14n's signed_yes: a temp home, a test
key made in the test and never shown, and no keystore read or written.
"""
import argparse
import builtins
import errno
import logging
from pathlib import Path

from coreforged_mcp import cfmcp_cli as cli
from coreforged_mcp import cfmcp_docked as docked
from coreforged_mcp import cfmcp_gateway as gateway
from coreforged_mcp import cfmcp_welcome_page as page
from test_s14n_only_what_was_last_written_verifies import PRODUCT, fresh, signed_yes  # noqa: F401
from test_s14q_unreadable_file_retires import _once_held
from test_s14r_newer_file_and_failed_write import NEWER, _held, _write_fails

RETIRED = "so the standing yes's signature was retired: each product needs a new yes"
APP_JS = Path(page.__file__).parent / "templates" / "welcome_page" / "app.js"


# --- the menu switch: its log line and its answer -----------------------------------------------------------------

def test_the_switch_after_a_failed_write_says_the_signature_was_retired(signed_yes, monkeypatch, caplog):
    path, old = signed_yes
    _write_fails(monkeypatch, path, swap=False)
    with caplog.at_level(logging.WARNING):
        answer = gateway._switch_from_the_menu(PRODUCT, False)
    assert answer["code"] == "retired", answer
    assert f"{PRODUCT}: the file couldn't be written (OSError), {RETIRED}" in caplog.text
    assert "wasn't changed" not in caplog.text


def test_the_switch_after_a_newer_file_raced_in_says_the_signature_was_retired(signed_yes, monkeypatch, caplog):
    path, old = signed_yes
    _once_held(monkeypatch, path, lambda: path.write_bytes(NEWER))
    with caplog.at_level(logging.WARNING):
        answer = gateway._switch_from_the_menu(PRODUCT, False)
    assert answer["code"] == "newer_retired", answer
    assert f"{PRODUCT}: a newer gateway wrote the file, {RETIRED}" in caplog.text


def test_the_switch_keeps_its_old_words_when_nothing_was_retired(signed_yes, monkeypatch, caplog):
    def locked(*args, **kwargs):  # the lock can't be made, so the file is never read and nothing is retired
        raise OSError(errno.EIO, "an I/O error")

    monkeypatch.setattr(docked, "_locked", locked)
    with caplog.at_level(logging.WARNING):
        answer = gateway._switch_from_the_menu(PRODUCT, False)
    assert answer["code"] == "write_failed", answer
    assert f"{PRODUCT}: the standing yes wasn't changed (OSError)" in caplog.text


def test_the_menu_shows_its_own_words_for_a_retire():
    assert page.WORDS["standing_retired"] == f"CoreForged couldn't change the file, {RETIRED}."
    assert 'if (answer.code === "retired") return [WORDS.standing_retired, true];' in APP_JS.read_text(encoding="utf-8")


# --- dock-clear when the file changed under its lock ---------------------------------------------------------------

def _clear(monkeypatch, capsys) -> str:
    monkeypatch.setattr(docked, "held_standing", lambda: {PRODUCT: {"since": "2026-11-08T00:00:00Z", "by": "terminal"}})
    monkeypatch.setattr(builtins, "input", lambda prompt="": "y")
    cli.cmd_dock_held(argparse.Namespace(command="dock-clear"))
    return capsys.readouterr().out


def test_dock_clear_says_the_signature_was_retired_when_a_newer_file_raced_in(signed_yes, monkeypatch, capsys):
    path, old = signed_yes
    path.write_bytes(_held(old))
    _once_held(monkeypatch, path, lambda: path.write_bytes(NEWER))
    out = _clear(monkeypatch, capsys)
    assert f"The file changed while it was being cleared, {RETIRED}." in out.splitlines(), out
    assert "Nothing was changed" not in out


def test_dock_clear_keeps_its_old_words_when_nothing_was_retired(signed_yes, monkeypatch, capsys):
    out = _clear(monkeypatch, capsys)  # the file verifies, so nothing is held and nothing is retired
    assert cli.HELD_NONE in out.splitlines(), out
