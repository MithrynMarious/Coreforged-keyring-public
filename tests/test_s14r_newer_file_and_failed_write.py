"""A newer gateway's file swapped in under the lock, or a write that fails after the read, has the standing yes's
signature retired before a revoke or the one-dock spend reports, as a clear already did, so the old signed copy, put
back, never counts again. Any OSError, not only PermissionError, retires it in a revoke and in a clear. A line the
buyer sees after such a retire says the signature was retired and what to do next, never that nothing was changed.

Safety: test_s14i_standing_hold's stand-ins (its fresh fixture), through test_s14n's signed_yes: a temp home, a test
key made in the test and never shown, and no keystore read or written.
"""
import argparse
import builtins
import contextlib
import errno
import json
import os

import pytest

from coreforged_mcp import cfmcp_cli as cli
from coreforged_mcp import cfmcp_dock_request as request
from coreforged_mcp import cfmcp_docked as docked
from test_s14n_only_what_was_last_written_verifies import PRODUCT, fresh, signed_yes  # noqa: F401
from test_s14q_unreadable_file_retires import REVOKES, _counts, _once_held, _same

NEWER = json.dumps({"version": docked.STANDING_VERSION + 1, "products": {}}).encode("utf-8")
RETIRED = "so the standing yes's signature was retired: each product needs a new yes."


def _held(old: bytes) -> bytes:
    """The same record, written as no writer writes it, so a clear holds it: not the bytes signed."""
    return (json.dumps(json.loads(old.decode("utf-8")), indent=4) + "\n\n").encode("utf-8")


def _refuse_read(monkeypatch, path, error) -> list:
    """The first read of the file once its lock is held raises ``error``."""
    real, refused = docked._load_file, []

    def load(where, *args, **kwargs):
        if done and not refused and _same(where, path):
            refused.append(True)
            raise error
        return real(where, *args, **kwargs)

    done = _once_held(monkeypatch, path, lambda: None)
    monkeypatch.setattr(docked, "_load", load)
    monkeypatch.setattr(docked, "_load_file", load)
    return refused


def _write_fails(monkeypatch, path, swap=True) -> list:
    """The revoke's write fails after its read: the file is swapped for a folder just before it (swap), or the system
    refuses the write with an I/O error on every try, so the failure lasts past the revoke's one retry."""
    real, failed = docked._write, []

    def write(where, *args, **kwargs):
        if not swap and _same(where, path):  # every try, so the retry fails too
            failed.append(True)
            raise OSError(errno.EIO, "an I/O error", str(where))
        if not failed and _same(where, path):
            failed.append(True)
            path.unlink()
            path.mkdir()
        return real(where, *args, **kwargs)

    monkeypatch.setattr(docked, "_write", write)
    return failed


# --- item 1: a newer file, or a failed write, under the lock ----------------------------------------------------------

@pytest.mark.parametrize("revoke", sorted(REVOKES))
def test_a_newer_gateways_file_swapped_in_under_the_lock_has_the_signature_retired(revoke, signed_yes, monkeypatch):
    path, old = signed_yes
    done = _once_held(monkeypatch, path, lambda: path.write_bytes(NEWER))
    with contextlib.suppress(docked.StandingYesRefused):  # a revoke refuses it ("newer"), once the signature is retired
        REVOKES[revoke][0]()
    assert done, "the newer file wasn't swapped in under the lock"
    path.write_bytes(old)
    assert not _counts(), f"the old signed copy counts again after {revoke}"


@pytest.mark.parametrize("revoke", ["disallow", "the spend"])
def test_a_write_that_fails_after_the_read_has_the_signature_retired(revoke, signed_yes, monkeypatch):
    path, old = signed_yes
    failed = _write_fails(monkeypatch, path)
    with contextlib.suppress(OSError):  # a revoke raises it, once the signature is retired; the spend logs it
        REVOKES[revoke][0]()
    assert failed and path.is_dir(), "the write didn't fail after the read"
    path.rmdir()
    path.write_bytes(old)
    assert not _counts(), f"the old signed copy counts again after {revoke}"


def test_a_clear_whose_removal_fails_after_the_read_has_already_retired_the_signature(signed_yes, monkeypatch):
    path, old = signed_yes
    path.write_bytes(_held(old))
    real, failed = docked._replace, []

    def replace(source, target):  # S-34: the clear writes the file again with every product off, so its swap fails where the removal did
        if not failed and _same(target, path):
            failed.append(True)
            raise OSError(errno.EIO, "an I/O error", str(target))
        return real(source, target)

    monkeypatch.setattr(docked, "_replace", replace)
    with pytest.raises(OSError):
        docked.clear_held()
    assert failed
    path.write_bytes(old)
    assert not _counts(), "the old signed copy counts again after clear_held"


# --- item 2: pins, green by design, each red with its mutant placed ---------------------------------------------------

@pytest.mark.parametrize("revoke", ["disallow", "clear_held"])
def test_an_io_error_reading_the_file_under_the_lock_retires_the_signature_first(revoke, signed_yes, monkeypatch):
    path, old = signed_yes
    refused = _refuse_read(monkeypatch, path, OSError(errno.EIO, "an I/O error", str(path)))
    with pytest.raises(OSError) as raised:
        REVOKES[revoke][0]()
    assert raised.value.errno == errno.EIO and not isinstance(raised.value, PermissionError)
    assert refused
    assert not _counts(), f"the signed copy still counts after {revoke}"


# --- item 3: the words after a retire ---------------------------------------------------------------------------------

@pytest.mark.parametrize("stage", ["read", "newer", "write"])
def test_a_revokes_error_after_its_retire_says_where_it_stopped(stage, signed_yes, monkeypatch):
    path, old = signed_yes
    if stage == "read":
        _refuse_read(monkeypatch, path, PermissionError(13, "refused", str(path)))
    elif stage == "newer":
        _once_held(monkeypatch, path, lambda: path.write_bytes(NEWER))
    else:
        _write_fails(monkeypatch, path, swap=False)
    with pytest.raises((OSError, docked.StandingYesRefused)) as raised:
        docked.disallow(PRODUCT, by="terminal")
    assert getattr(raised.value, "retired", None) == stage


def test_a_clears_error_after_its_retire_says_where_it_stopped(signed_yes, monkeypatch):
    path, old = signed_yes
    _refuse_read(monkeypatch, path, PermissionError(13, "refused", str(path)))
    with pytest.raises(PermissionError) as raised:
        docked.clear_held()
    assert getattr(raised.value, "retired", None) == "read"


def _marked(error, stage):
    error.retired = stage
    return error


LINES = {  # the error a revoke raised after its retire, and the line dock-revoke says
    "read": (lambda: _marked(PermissionError(13, "refused"), "read"),
             f"error: the file couldn't be read (PermissionError), {RETIRED}"),
    "newer": (lambda: _marked(docked.StandingYesRefused("newer"), "newer"),
              f"error: a newer gateway wrote the file, {RETIRED}"),
    "write": (lambda: _marked(OSError(errno.EIO, "an I/O error"), "write"),
              f"error: the file couldn't be written (OSError), {RETIRED}"),
}


@pytest.mark.parametrize("stage", sorted(LINES))
def test_dock_revoke_says_the_signature_was_retired_and_what_to_do(stage, signed_yes, monkeypatch, capsys):
    error, line = LINES[stage]

    def turn_off(name, by, **_):  # S-34: dock-revoke writes an off through turn_off, whatever the claims say
        raise error()

    monkeypatch.setattr(docked, "turn_off", turn_off)
    monkeypatch.setattr(request, "_load_the_ledger", lambda: None)
    assert request.ask_and_write("dock-revoke", PRODUCT, None, at_a_terminal=lambda: True, read=lambda prompt: "y") == 1
    said = capsys.readouterr()
    assert line in said.err.splitlines(), said.err
    assert "Nothing was changed" not in said.err and "Done." not in said.out


def test_dock_clear_says_the_signature_was_retired_and_what_to_do(signed_yes, monkeypatch, capsys):
    def clear_held():
        raise _marked(PermissionError(13, "refused"), "read")

    monkeypatch.setattr(docked, "held_standing", lambda: {PRODUCT: {"since": "2026-11-08T00:00:00Z", "by": "terminal"}})
    monkeypatch.setattr(docked, "clear_held", clear_held)
    monkeypatch.setattr(builtins, "input", lambda prompt="": "y")
    with pytest.raises(SystemExit):
        cli.cmd_dock_held(argparse.Namespace(command="dock-clear"))
    err = capsys.readouterr().err
    assert f"Error: the file couldn't be read (PermissionError), {RETIRED}" in err.splitlines(), err
    assert "nothing was changed" not in err
