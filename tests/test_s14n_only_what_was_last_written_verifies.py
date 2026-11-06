"""Only what the buyer last wrote verifies. A revoke with the file hidden, a file taken away after the writer's replace,
and the old signed bytes put back all leave the old standing yes or approval counting for nothing; and a swap of the
same length is refused as any other.

Safety: test_s14i_standing_hold's stand-ins (its fresh fixture): a temp home, a test key made in the test and never
shown, a stand-in terminal and ledger, and no keystore read or written.
"""
import os
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_dock_request as request
from coreforged_mcp import cfmcp_docked as docked
from coreforged_mcp import cfmcp_passthrough as pt
from test_s14i_standing_hold import PRODUCT, fresh  # noqa: F401  (fresh is a fixture)

PROXY = "s14n-proxy"


def _revoke(monkeypatch):
    monkeypatch.setattr(request, "_load_the_ledger", lambda: None)
    monkeypatch.setattr(docked, "_record_standing", lambda name, on, by: True)
    return request.ask_and_write("dock-revoke", PRODUCT, None, at_a_terminal=lambda: True, read=lambda prompt: "y")


def _after_the_replace(monkeypatch, module, target, then):
    """``module``'s replace does its work, then ``then(target)`` runs, as another program could a moment after."""
    real = module._replace if module is docked else os.replace

    def replaced(source, destination, *args, **kwargs):
        real(source, destination, *args, **kwargs)
        if os.path.abspath(destination) == os.path.abspath(str(target)):
            then(Path(destination))

    monkeypatch.setattr(module, "_replace", replaced) if module is docked else monkeypatch.setattr(pt.os, "replace",
                                                                                                  replaced)
    return lambda: (monkeypatch.setattr(module, "_replace", real) if module is docked
                    else monkeypatch.setattr(pt.os, "replace", real))


@pytest.fixture
def signed_yes(fresh):
    fresh.adopt_if_fresh()
    docked.allow_at_a_terminal(PRODUCT, once=False, until=None)
    path = Path(docked._path(docked.STANDING_FILE))
    assert PRODUCT in docked.read_standing()[0]
    return path, path.read_bytes()


@pytest.fixture
def signed_approval(fresh):
    fresh.adopt_if_fresh()
    pt.approve(PROXY, ["S14N_SETTING"])
    path = Path(pt.record_path())
    assert pt.approval(PROXY)[0] == ("S14N_SETTING",)
    return path, path.read_bytes()


# --- the standing yes -------------------------------------------------------------------------------------------------

def test_a_revoke_with_the_standing_yes_hidden_leaves_the_old_one_counting_for_nothing(signed_yes, monkeypatch):
    path, _ = signed_yes
    hidden = path.with_name(path.name + ".hidden")
    path.rename(hidden)
    assert _revoke(monkeypatch) == 0
    hidden.replace(path)  # the old signed file put back
    assert PRODUCT not in docked.read_standing()[0], "the revoked yes counts again"


def test_a_standing_yes_taken_away_after_the_revokes_replace_is_refused_and_the_old_never_counts(signed_yes,
                                                                                                 monkeypatch, capsys):
    path, old = signed_yes
    restore = _after_the_replace(monkeypatch, docked, path, os.remove)
    assert _revoke(monkeypatch) == 1
    assert "wasn't signed and nothing in it counts" in capsys.readouterr().err
    restore()
    path.write_bytes(old)
    assert PRODUCT not in docked.read_standing()[0], "the revoked yes counts again"


def test_the_old_signed_yes_put_back_during_a_revoke_is_refused_and_counts_for_nothing(signed_yes, monkeypatch,
                                                                                       capsys):
    path, old = signed_yes
    restore = _after_the_replace(monkeypatch, docked, path, lambda target: target.write_bytes(old))
    assert _revoke(monkeypatch) == 1
    assert "Its yeses are held now" in capsys.readouterr().err
    restore()
    assert PRODUCT not in docked.read_standing()[0], "the old signature still verifies the old yes"
    assert PRODUCT in docked.held_standing(), "the line says its yeses are held"


def test_a_same_length_swap_after_the_replace_is_refused(fresh, monkeypatch):
    fresh.adopt_if_fresh()
    path = Path(docked._path(docked.STANDING_FILE))

    def same_length(target):
        data = bytearray(target.read_bytes())
        at = data.find(b'"since": "') + len(b'"since": "')
        data[at] = ord("3") if data[at] != ord("3") else ord("4")  # a year one digit off, the length unchanged
        target.write_bytes(bytes(data))

    restore = _after_the_replace(monkeypatch, docked, path, same_length)
    with pytest.raises(docked.StandingYesRefused) as refused:
        docked.allow_at_a_terminal(PRODUCT, once=False, until=None)
    assert refused.value.code == "changed"
    restore()
    assert PRODUCT not in docked.read_standing()[0]


# --- the pass-through approvals ---------------------------------------------------------------------------------------

def test_a_revoke_with_the_approvals_hidden_leaves_the_old_one_counting_for_nothing(signed_approval):
    path, _ = signed_approval
    hidden = path.with_name(path.name + ".hidden")
    path.rename(hidden)
    assert pt.revoke(PROXY) is False
    hidden.replace(path)  # the old signed record put back
    assert pt.approval(PROXY) == ((), ()), "the revoked approval counts again"


def test_an_approvals_record_taken_away_after_the_revokes_replace_is_refused(signed_approval, monkeypatch):
    path, old = signed_approval
    restore = _after_the_replace(monkeypatch, pt, path, os.remove)
    with pytest.raises(pt.NotSigned):
        pt.revoke(PROXY)
    restore()
    path.write_bytes(old)
    assert pt.approval(PROXY) == ((), ()), "the revoked approval counts again"


def test_the_old_signed_approval_put_back_during_a_revoke_is_refused_and_counts_for_nothing(signed_approval,
                                                                                            monkeypatch):
    path, old = signed_approval
    restore = _after_the_replace(monkeypatch, pt, path, lambda target: target.write_bytes(old))
    with pytest.raises(pt.NotSigned) as refused:
        pt.revoke(PROXY)
    assert "no plugin's approval counts until you approve each one again" in str(refused.value)
    restore()
    assert pt.approval(PROXY) == ((), ()), "the old signature still verifies the old approval"
