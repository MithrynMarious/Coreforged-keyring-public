"""The 1.5.3 feed, the gateway's half, round two: while a gateway serves, the buyer file's products are CoreForged kits.

The buyer file lists five names, and all five are kits in the gateway's product table (Digital Analytics, Paid Media,
EOM, Business Plan Builder, Financial Foundation). A kit's dock checks its signature and goes on only with the buyer's
yes or a claim. A name on the list that is no kit in the table would be checked by nothing: a plugin that took it would
dock unsigned. If the buyer file called that plugin owned, it would be served every document, discovery included. So
while a gateway
serves, a product is owned only when it is a docked kit; outside a serving gateway every name on the list is still
served. ``record`` keeps no owner check, because the welcome page, which runs inside the gateway, records the buyer's
answer for a product that is installed but not docked yet.
"""
import json
import os
import sys
import types

import pytest

from coreforged_mcp import cfmcp_buyer as buyer
from coreforged_mcp.cfmcp_kit_signature import is_kit

HOME_UNTOUCHED = True  # the home starts empty: one test checks which files the store makes

PLAN = "business-plan"
KITS = ("digital-analytics", "paid-media", "eom", "business-plan", "financial-foundation")
NOT_KITS = ("new-product",)  # on the list only because the test puts it there, and not in the gateway's table


def store_path(name):
    return os.path.join(os.path.expanduser("~"), ".coreforged", "buyer", f"{name}.json")


def load(name):
    with open(store_path(name), encoding="utf-8") as f:
        return json.load(f)


def serving(monkeypatch, docked, refused=()):
    """A gateway serving in this process, with ``docked`` the products it docked and ``refused`` ones whose check failed."""
    status = {name: {"status": "docked"} for name in docked}
    status.update({name: {"status": "license_failed"} for name in refused})
    monkeypatch.setitem(sys.modules, "coreforged_mcp.cfmcp_gateway", types.SimpleNamespace(_plugin_status=status))
    monkeypatch.setattr(buyer, "GATEWAY_SERVES", True)


def on_file():
    """A plan choice and a discovery fact, recorded before any gateway serves."""
    buyer.record(PLAN, "business_goal", "lead", source="tty", product="digital-analytics")
    buyer.record("discovery", "set_up_by", "me", source="tty", product="digital-analytics")


def test_the_listed_names_that_are_kits_today():
    assert tuple(name for name in buyer.PRODUCTS if is_kit(name)) == KITS  # when another joins the table, this moves


# --- A serving gateway serves a docked kit, and nothing that only has the name ---

@pytest.mark.parametrize("name", NOT_KITS)
def test_a_serving_gateway_does_not_serve_a_docked_name_that_is_not_a_kit(name, monkeypatch):
    monkeypatch.setattr(buyer, "PRODUCTS", (*buyer.PRODUCTS, name))  # on the list, not in the table
    on_file()
    serving(monkeypatch, docked=[name])  # a plugin of that name docked: nothing signed or claimed it
    assert not buyer.owned(name)
    for document in (PLAN, "discovery"):
        assert buyer.facts_for(name, document) is None
        assert buyer.facts_for(name, document, with_source=True, with_time=True) is None
    assert buyer.buyer_answer(name, PLAN, "business_goal") is None
    assert buyer.buyer_answer(name, "discovery", "set_up_by") is None


@pytest.mark.parametrize("name", KITS)
def test_a_serving_gateway_serves_a_docked_kit(name, monkeypatch):
    on_file()
    serving(monkeypatch, docked=[name])
    assert buyer.owned(name)
    assert buyer.facts_for(name, PLAN) == {"business_goal": "lead"}
    assert buyer.facts_for(name, "discovery") == {"set_up_by": "me"}
    assert buyer.buyer_answer(name, PLAN, "business_goal") == "lead"
    assert buyer.buyer_answer(name, "discovery", "set_up_by") == "me"


@pytest.mark.parametrize("name", KITS)
def test_a_serving_gateway_does_not_serve_a_kit_it_did_not_dock(name, monkeypatch):
    on_file()
    others = [other for other in KITS if other != name]
    serving(monkeypatch, docked=others, refused=[name])  # its check failed
    assert not buyer.owned(name) and buyer.facts_for(name, PLAN) is None
    serving(monkeypatch, docked=others)  # not in the gateway's status at all
    assert not buyer.owned(name) and buyer.facts_for(name, PLAN) is None


def test_a_docked_plugin_that_is_not_on_the_list_is_not_served(monkeypatch):
    on_file()
    serving(monkeypatch, docked=["some-plugin", "keyring"])
    for name in ("some-plugin", "keyring"):
        assert not buyer.owned(name) and buyer.facts_for(name, PLAN) is None


# --- Outside a serving gateway nothing else runs, so every name on the list is served ---

@pytest.mark.parametrize("name", buyer.PRODUCTS)
def test_outside_a_serving_gateway_every_name_on_the_list_is_served(name):
    on_file()
    assert buyer.GATEWAY_SERVES is False
    assert buyer.owned(name)
    assert buyer.facts_for(name, PLAN) == {"business_goal": "lead"}
    assert buyer.facts_for(name, "discovery") == {"set_up_by": "me"}
    assert buyer.buyer_answer(name, PLAN, "business_goal") == "lead"


# --- record keeps no owner check ---

def test_record_takes_a_product_on_the_list_that_the_gateway_did_not_dock(monkeypatch):
    """The welcome page runs inside the gateway and records the buyer's answer to a product's question where it finds the
    product: docked, else installed in the buyer's home, else in the source tree. A product that hasn't docked can so be
    recorded for, and an owner check in ``record`` would lose that answer."""
    serving(monkeypatch, docked=[])
    buyer.record("discovery", "set_up_by", "me", source="page", product="digital-analytics")
    fact = load("discovery")["facts"]["set_up_by"]
    assert (fact["value"], fact["source"], fact["product"]) == ("me", "page", "digital-analytics")
    assert not buyer.owned("digital-analytics")  # recorded for, and still not served while it isn't docked
    assert buyer.facts_for("digital-analytics", "discovery") is None
