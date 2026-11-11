"""The 1.5.3 feed, the gateway's half: the buyer file serves three more products and holds the business plan's document.

His decisions (2026-11-10): the business plan feeds the other products through the buyer file by choices alone, and its
words travel by the Brand Card; any product the buyer owns may write the document, so there is no owner check; a reader
counts an answer only when it came through the buyer's own channel. This file checks the gateway's side of that: the
three new names served, the document's one definition, what ``record`` refuses, and the shared reader ``buyer_answer``.
"""
import json
import logging
import os
import sys
import types

import pytest

from buyer_answers import record_as_found
from coreforged_mcp import cfmcp_buyer as buyer

HOME_UNTOUCHED = True  # the home starts empty: several tests check which files the store makes

PLAN = "business-plan"
OLD_PRODUCTS = ("digital-analytics", "paid-media")
NEW_PRODUCTS = ("eom", "business-plan", "financial-foundation")
EVERY_PRODUCT = OLD_PRODUCTS + NEW_PRODUCTS
CHOICES = {
    "business_goal": ("sale", "lead", "install"),
    "business_type": ("lead_gen", "ecommerce", "app"),
    "entity_formed": ("yes", "no"),
    "financial_statements": ("yes", "no"),
    "seeking_funding": ("yes", "no"),
}
FREE_TEXT = "Local bakery that wants more weekday orders"


def store_path(name):
    return os.path.join(os.path.expanduser("~"), ".coreforged", "buyer", f"{name}.json")


def load(name):
    with open(store_path(name), encoding="utf-8") as f:
        return json.load(f)


def put(name, content):
    """A document as it sits on disk, however it got that way: text, or bytes."""
    os.makedirs(buyer.buyer_dir(), exist_ok=True)
    with open(store_path(name), "wb") as f:
        f.write(content if isinstance(content, bytes) else content.encode("utf-8"))


def serving(monkeypatch, docked, refused=()):
    """A gateway serving in this process, with ``docked`` the products it docked and ``refused`` ones whose check failed."""
    status = {name: {"status": "docked"} for name in docked}
    status.update({name: {"status": "license_failed"} for name in refused})
    monkeypatch.setitem(sys.modules, "coreforged_mcp.cfmcp_gateway", types.SimpleNamespace(_plugin_status=status))
    monkeypatch.setattr(buyer, "GATEWAY_SERVES", True)


def said(key, value, *, source="tty", product="digital-analytics"):
    record_as_found(PLAN, key, value, source, product)


# --- The definition every product imports ---

def test_the_plan_has_one_definition_to_import():
    assert buyer.PLAN == PLAN
    assert dict(buyer.PLAN_CHOICES) == CHOICES
    assert all(isinstance(choices, tuple) for choices in buyer.PLAN_CHOICES.values())


# --- Who it serves: the three new names, only when the buyer owns them ---

def test_the_first_two_products_stay_on_the_list():
    assert set(OLD_PRODUCTS) <= set(buyer.PRODUCTS)


@pytest.mark.parametrize("name", NEW_PRODUCTS)
def test_a_new_name_is_on_the_list_and_served_outside_a_serving_gateway(name):
    assert name in buyer.PRODUCTS and buyer.owned(name)
    assert buyer.facts_for(name, PLAN) == {}  # served, and nothing recorded yet
    assert buyer.buyer_answer(name, PLAN, "business_goal") is None


@pytest.mark.parametrize("name", NEW_PRODUCTS)
def test_a_serving_gateway_serves_a_new_name_only_when_it_docked_it(name, monkeypatch):
    said("business_goal", "lead")
    serving(monkeypatch, docked=[name])
    kit = True  # all three are kits in the gateway's table, so a docked plugin of any of the names is served
    assert buyer.facts_for(name, PLAN) == ({"business_goal": "lead"} if kit else None)
    assert buyer.buyer_answer(name, PLAN, "business_goal") == ("lead" if kit else None)
    others = [other for other in NEW_PRODUCTS if other != name]
    serving(monkeypatch, docked=others, refused=[name])  # its licence check failed, so it isn't docked
    assert buyer.facts_for(name, PLAN) is None
    assert buyer.buyer_answer(name, PLAN, "business_goal") is None
    serving(monkeypatch, docked=others)  # not in the gateway's status at all
    assert buyer.facts_for(name, PLAN) is None
    assert buyer.buyer_answer(name, PLAN, "business_goal") is None


def test_no_plugin_but_a_product_is_served_the_plan():
    said("business_goal", "lead")
    assert buyer.facts_for("some-plugin", PLAN) is None
    assert buyer.facts_for("keyring", PLAN) is None
    assert buyer.buyer_answer("some-plugin", PLAN, "business_goal") is None
    assert buyer.buyer_answer("keyring", PLAN, "business_goal") is None


# --- Who writes it: any product the buyer owns, and every one reads it ---

@pytest.mark.parametrize("writer", EVERY_PRODUCT)
def test_any_product_may_write_the_plan_and_every_product_reads_it(writer):
    said("business_goal", "lead", source="page", product=writer)
    said("business_type", "ecommerce", source="elicit", product=writer)
    fact = load(PLAN)["facts"]["business_goal"]
    assert (fact["value"], fact["source"], fact["product"]) == ("lead", "page", writer)
    listed = load("manifest")["documents"][PLAN]
    assert (listed["file"], listed["added_by"]) == ("business-plan.json", writer)
    for reader in EVERY_PRODUCT:
        assert buyer.facts_for(reader, PLAN) == {"business_goal": "lead", "business_type": "ecommerce"}
        assert buyer.facts_for(reader, PLAN, with_source=True)["business_goal"] == {"value": "lead", "source": "page"}
        assert buyer.buyer_answer(reader, PLAN, "business_goal") == "lead"
        assert buyer.buyer_answer(reader, PLAN, "business_type") == "ecommerce"
        assert buyer.buyer_answer(reader, PLAN, "seeking_funding") is None  # not answered, so the reader asks


def test_a_second_product_may_correct_an_answer_and_the_first_stays_the_documents_lister():
    said("business_goal", "lead", product="business-plan")
    said("business_type", "app", product="paid-media")
    said("business_goal", "sale", product="financial-foundation")  # no owner check: the buyer changes it where they are asked
    facts = load(PLAN)["facts"]
    assert (facts["business_goal"]["value"], facts["business_goal"]["product"]) == ("sale", "financial-foundation")
    assert (facts["business_type"]["value"], facts["business_type"]["product"]) == ("app", "paid-media")
    assert load("manifest")["documents"][PLAN]["added_by"] == "business-plan"


@pytest.mark.parametrize("key,choice", [(key, choice) for key, choices in CHOICES.items() for choice in choices])
def test_every_choice_of_every_key_records_and_reads_back(key, choice):
    said(key, choice)
    assert buyer.buyer_answer("paid-media", PLAN, key) == choice


# --- What it refuses: no free text can enter the document ---

@pytest.mark.parametrize("key", ["why", "brand_terms", "competitor_urls", "notes", "Business_Goal", "business_goal "])
def test_a_key_outside_the_plans_choices_is_refused(key):
    with pytest.raises(ValueError):
        said(key, "lead")
    assert not os.path.exists(buyer.buyer_dir())  # a refusal leaves no folder, no document and no manifest entry


@pytest.mark.parametrize("key,value", [
    ("business_goal", "purchase"), ("business_goal", "Lead"), ("business_goal", " lead"), ("business_goal", "lead_gen"),
    ("business_type", "sale"), ("business_type", "ecommerce shop"), ("entity_formed", "maybe"),
    ("entity_formed", "Yes"), ("financial_statements", "true"), ("seeking_funding", FREE_TEXT),
    ("business_goal", None), ("business_goal", ""), ("business_goal", True), ("business_goal", 1),
    ("business_goal", ["lead"]), ("business_goal", {"lead": True}),
])
def test_a_value_outside_a_keys_choices_is_refused(key, value):
    with pytest.raises(ValueError):
        said(key, value)
    assert not os.path.exists(buyer.buyer_dir())


def test_a_refusal_does_not_echo_what_it_refused():
    with pytest.raises(ValueError) as by_value:
        said("business_goal", FREE_TEXT, source="elicit")
    with pytest.raises(ValueError) as by_key:
        said("brand_terms_for_the_bakery", "lead")
    for refused in (by_value, by_key):
        assert "bakery" not in str(refused.value) and "weekday" not in str(refused.value)


def test_a_refused_write_leaves_the_recorded_answers_as_they_were():
    said("business_goal", "lead")
    before = load(PLAN)
    for key, value in (("business_goal", FREE_TEXT), ("why", FREE_TEXT), ("business_type", "sale")):
        with pytest.raises(ValueError):
            said(key, value, source="elicit")
    assert load(PLAN) == before
    assert buyer.buyer_answer("digital-analytics", PLAN, "business_goal") == "lead"


@pytest.mark.parametrize("blank", [None, "", "   ", "\n"])
def test_a_blank_never_records_over_a_fact(blank):
    said("business_goal", "lead")
    with pytest.raises(ValueError):
        said("business_goal", blank)
    assert load(PLAN)["facts"]["business_goal"]["value"] == "lead"
    assert buyer.buyer_answer("digital-analytics", PLAN, "business_goal") == "lead"


def test_the_choice_check_is_the_plans_alone():
    buyer.record("discovery", "site_url", "https://example.test/shop", source="tty", product="digital-analytics")
    buyer.record("patents", "why", FREE_TEXT, source="elicit", product="digital-analytics")  # the store still grows
    assert set(load("manifest")["documents"]) == {"discovery", "patents"}
    assert load("patents")["facts"]["why"]["value"] == FREE_TEXT


# --- buyer_answer: the buyer's own answer, or None, so the reader asks ---

@pytest.mark.parametrize("source", ["elicit", "page", "tty"])
def test_buyer_answer_counts_each_of_the_buyers_own_channels(source):
    said("business_goal", "install", source=source)
    assert buyer.buyer_answer("eom", PLAN, "business_goal") == "install"


@pytest.mark.parametrize("source", ["discover", "read", None, "", "AI", "Elicit", "tty "])
def test_buyer_answer_ignores_a_fact_whose_source_is_not_the_buyers_own_channel(source):
    said("business_goal", "lead", source=source)
    assert buyer.facts_for("paid-media", PLAN) == {"business_goal": "lead"}  # it's on file...
    assert buyer.buyer_answer("paid-media", PLAN, "business_goal") is None  # ...but it isn't the buyer's, so a reader asks


@pytest.mark.parametrize("content", [b"\xff\xfe\x00\x01", "{not json", "", "[]", '"text"', "null", '{"facts": "no"}',
                                     '{"facts": ["business_goal"]}'])
def test_a_document_that_wont_parse_is_unknown_so_the_reader_asks(content):
    put(PLAN, content)
    assert buyer.facts_for("eom", PLAN) == {}
    assert buyer.buyer_answer("eom", PLAN, "business_goal") is None


@pytest.mark.parametrize("facts", [
    {"business_goal": "lead"},  # a bare value is not a fact
    {"business_goal": {"value": "lead"}},  # no source
    {"business_goal": {"value": "buy more", "source": "tty"}},  # not one of the key's choices
    {"business_goal": {"value": "ecommerce", "source": "tty"}},  # another key's choice
    {"why": {"value": FREE_TEXT, "source": "tty"}},  # a key the plan doesn't have
])
def test_a_hand_made_fact_the_plan_would_refuse_is_never_counted(facts):
    put(PLAN, json.dumps({"version": 1, "facts": facts}))
    assert buyer.buyer_answer("eom", PLAN, "business_goal") is None
    assert buyer.buyer_answer("eom", PLAN, "why") is None


def test_buyer_answer_is_none_for_a_document_or_key_nobody_wrote():
    assert buyer.buyer_answer("eom", PLAN, "business_goal") is None
    said("business_goal", "lead")
    assert buyer.buyer_answer("eom", PLAN, "business_type") is None
    assert buyer.buyer_answer("eom", "patents", "business_goal") is None
    assert buyer.buyer_answer("eom", PLAN, ["business_goal"]) is None


def test_buyer_answer_applies_the_same_source_rule_to_the_other_documents():
    buyer.record("discovery", "set_up_by", "me", source="tty", product="digital-analytics")
    record_as_found("discovery", "admin", "someone", "discover")
    assert buyer.buyer_answer("paid-media", "discovery", "set_up_by") == "me"
    assert buyer.buyer_answer("paid-media", "discovery", "admin") is None
    assert buyer.buyer_answer("some-plugin", "discovery", "set_up_by") is None


# --- On their computer only ---

def test_recording_serving_and_refusing_log_and_print_nothing(caplog, capsys):
    with caplog.at_level(logging.DEBUG):
        said("business_goal", "lead")
        buyer.facts_for("eom", PLAN)
        buyer.facts_for("some-plugin", PLAN)
        buyer.buyer_answer("financial-foundation", PLAN, "business_goal")
        with pytest.raises(ValueError):
            said("business_goal", FREE_TEXT, source="elicit")
    assert not [r for r in caplog.records if "buyer" in r.name or "business_goal" in r.getMessage()
                or "lead" in r.getMessage() or "bakery" in r.getMessage()]
    shown = capsys.readouterr()
    assert shown.out == "" and shown.err == ""
