"""S19-R2c, CipherWard's J1 (LOW, S19-R1e): once the business a pending move names is settled another way, the card for the new place goes. Written before the code.

INTENT: code does keep the menu's card for a move to a place with no mark for as long as its note lives (24 hours) after the business it names is fine again (renewed, or moved elsewhere), so that card's yes only says no question was open; check expects (the merged tests stand: R1e's pending-move card still shows while the business's own folder is gone or unmarked, and R2b's another card for a folder that holds a recorded mark still offers moved); spec says (CipherWard's J1): the card for the new place shows only while the business is not fine, and an another card kept from that move offers no moved choice once there is no move to answer. Every folder is made up.
"""
import os
import shutil

import pytest

from coreforged_mcp import cfmcp_business_folder as bf

REAL_EXPANDUSER = os.path.expanduser  # before any fixture changes it
KIT = "eom"


def world(tmp_path, monkeypatch):
    root = tmp_path / "w"
    home, biz = root / "home", root / "biz"
    home.mkdir(parents=True)
    biz.mkdir(parents=True)
    monkeypatch.setattr(os.path, "expanduser", lambda p: str(home) + p[1:] if p == "~" or p.startswith(("~/", "~\\")) else REAL_EXPANDUSER(p))
    return home, biz


def record_first(biz, name):
    place = biz / name
    assert bf.business_folder("financial-foundation", str(place))["kind"] == "first"
    done = bf.settle("financial-foundation", "first", "yes", str(place))
    assert "error" not in done, done
    return place, done["id"]


def kinds():
    return sorted(card["kind"] for card in bf.open_questions())


@pytest.mark.parametrize("how", ["renew", "moved elsewhere"])
def test_once_the_pending_moves_business_is_settled_another_way_its_card_for_the_new_place_is_gone(how, tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    old, bid = record_first(biz, "one")
    shutil.rmtree(old)
    new = biz / "moved_here"
    new.mkdir()
    assert bf.business_folder(KIT, str(old))["kind"] == "moved"  # the business's own question
    assert bf.business_folder(KIT, str(new))["kind"] == "another"  # the kit reads the place the owner named
    assert bf.settle(KIT, "moved", "yes", str(new), bid)["kind"] == "moved"  # the first yes: the question that names both places
    assert bf.business_folder(KIT, str(new))["kind"] == "another"  # the kit's own read keeps it
    assert kinds() == ["moved", "moved_unmarked"]  # both cards while the move is pending
    if how == "renew":
        done = bf.settle(KIT, "renew", "yes", business=bid)
    else:
        elsewhere = biz / "elsewhere"
        (elsewhere / "coreforged").mkdir(parents=True)
        (elsewhere / "coreforged" / bf.MARK).write_text('{"id": "%s", "at": "2026-12-04T00:00:00+00:00"}' % bid, encoding="utf-8")
        done = bf.settle(KIT, "moved", "yes", str(elsewhere), bid)
    assert "error" not in done and done["id"] == bid, done
    cards = bf.open_questions()
    assert not [card for card in cards if card["kind"] == "moved_unmarked"], cards  # the business is fine: no move left to answer
    assert not [card for card in cards if card["kind"] == "another" and "moved" in card["choices"]], cards  # and no moved choice on the kit's own another card
