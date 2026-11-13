"""A retire whose generation can't be written still retires the standing yes's signature, which alone stops an old
signed copy counting, and then raises, marked "guard", so the buyer's line says the signature was retired.

Safety: test_s14i_standing_hold's stand-ins (its fresh fixture), through test_s14n's signed_yes: a temp home, a test
key made in the test and never shown, and no keystore read or written.
"""
import pytest

from coreforged_mcp import cfmcp_docked as docked
from coreforged_mcp import cfmcp_gateway as gateway
from test_s14n_only_what_was_last_written_verifies import PRODUCT, fresh, signed_yes  # noqa: F401
from test_s14q_unreadable_file_retires import _counts

RETIRED = "so the standing yes's signature was retired: each product needs a new yes"
GUARD = ("the retire's guard file couldn't be written (PermissionError), so the standing yes's signature was retired, "
         "but a program that was writing could sign a yes again: if one still counts, revoke it with "
         "`coreforged-mcp dock-revoke {plugin}`")


def _guard_fails(monkeypatch):
    def bump():
        raise PermissionError(13, "the guard file is held")

    monkeypatch.setattr(docked, "_bump_retire_generation", bump)


def test_a_revoke_whose_retire_cant_write_its_generation_still_retires(signed_yes, monkeypatch):
    path, old = signed_yes
    path.write_bytes(b"not a standing yes")  # there but not verifying, so the revoke retires the signature
    _guard_fails(monkeypatch)
    with pytest.raises(OSError) as raised:
        docked.disallow(PRODUCT, by="terminal")
    assert getattr(raised.value, "retired", None) == "guard"
    assert docked.retired_words(raised.value) == GUARD.format(plugin="<plugin>")
    path.write_bytes(old)
    assert not _counts(), "the old signed copy counts after a retire whose generation couldn't be written"


def test_a_spend_whose_retire_cant_write_its_generation_still_retires_and_says_so(signed_yes, monkeypatch):
    path, old = signed_yes
    path.write_bytes(b"not a standing yes")
    _guard_fails(monkeypatch)
    assert gateway._spend_the_yes_for_one_dock(PRODUCT) == GUARD.format(plugin=PRODUCT) + "."
    path.write_bytes(old)
    assert not _counts()
