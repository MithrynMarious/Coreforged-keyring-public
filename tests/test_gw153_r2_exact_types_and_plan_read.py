"""The 1.5.3 feed, the gateway's half, round two: the plan's document takes plain text only and serves only its choices.

The check that keeps free text out of the business plan's document compared with ``==`` and ``in``, which an object of
the caller's own making can answer as it likes: a ``str`` subclass whose ``==`` is always true, one that hashes as a plan
key, one that spells the plan's name and equals nothing, or a ``dict`` that equals every choice. The path and the file
take such an object's text, so free text could enter. So ``record`` takes a document, a key and, in the plan, a value
only when each is exactly ``str``, and the readers serve nothing for a document or key that isn't. The plan is also
served filtered: a file written before that check, or by hand, may hold free text and other keys, and none of it is
served or deleted.
"""
import json
import os

import pytest

from coreforged_mcp import cfmcp_buyer as buyer

HOME_UNTOUCHED = True  # the home starts empty: several tests check which files the store makes

PLAN = "business-plan"
FREE_TEXT = "Local bakery that wants more weekday orders"
READERS = ("digital-analytics", "paid-media", "eom", "business-plan", "financial-foundation")


class Always(str):
    """Text that says it equals anything, so it passes every ``==`` and ``in`` test and is not exactly ``str``."""
    __hash__ = str.__hash__

    def __eq__(self, other):
        return True

    def __ne__(self, other):
        return False


class AsKey(str):
    """Free text that hashes and compares as the plan's first key, so a lookup by it finds that key."""

    def __hash__(self):
        return hash("business_goal")

    def __eq__(self, other):
        return other == "business_goal"

    def __ne__(self, other):
        return not self.__eq__(other)


class Spelled(str):
    """Text that spells a name but equals nothing, itself included: ``== PLAN`` is False while the path is built from
    the text."""
    __hash__ = str.__hash__

    def __eq__(self, other):
        return False

    def __ne__(self, other):
        return True


class AlwaysDict(dict):
    """A dict that equals every choice."""
    __hash__ = None

    def __eq__(self, other):
        return True

    def __ne__(self, other):
        return False


def store_path(name):
    return os.path.join(os.path.expanduser("~"), ".coreforged", "buyer", f"{name}.json")


def load(name):
    with open(store_path(name), encoding="utf-8") as f:
        return json.load(f)


def put(name, content):
    """A document as it sits on disk, however it got that way."""
    os.makedirs(buyer.buyer_dir(), exist_ok=True)
    with open(store_path(name), "wb") as f:
        f.write(content.encode("utf-8"))


# --- record: exactly str ---

@pytest.mark.parametrize("document,key,value", [
    pytest.param(PLAN, "business_goal", Always(FREE_TEXT), id="plan value that equals every choice"),
    pytest.param(PLAN, "business_goal", AlwaysDict(note=FREE_TEXT), id="plan value that is a dict equal to every choice"),
    pytest.param(PLAN, AsKey(FREE_TEXT), "lead", id="plan key that hashes and equals a plan key"),
    pytest.param(PLAN, Always("business_goal"), "lead", id="plan key that is a str subclass spelling a plan key"),
    pytest.param(Spelled(PLAN), "why", FREE_TEXT, id="document spelled as the plan that equals nothing"),
    pytest.param("discovery", Always("set_up_by"), "me", id="discovery key that is a str subclass"),
    pytest.param(Spelled("discovery"), "set_up_by", "me", id="discovery document that is a str subclass"),
])
def test_a_document_key_or_plan_value_that_is_not_exactly_str_is_refused(document, key, value):
    with pytest.raises(ValueError) as refused:
        buyer.record(document, key, value, source="tty", product="digital-analytics")
    assert "bakery" not in str(refused.value) and "weekday" not in str(refused.value)
    assert not os.path.exists(buyer.buyer_dir())  # nothing was written: no folder, no document, no manifest entry


def test_plain_text_still_records_and_reads():
    for key, value in (("business_goal", "install"), ("business_type", "app"), ("seeking_funding", "no")):
        buyer.record(PLAN, key, value, source="tty", product="paid-media")
    assert buyer.facts_for("financial-foundation", PLAN) == {
        "business_goal": "install", "business_type": "app", "seeking_funding": "no"}


# --- the readers: a document or key that is not exactly str gets nothing ---

def test_a_document_or_key_that_is_not_exactly_str_is_served_nothing():
    put(PLAN, json.dumps({"version": 1, "facts": {
        "business_goal": {"value": "lead", "source": "tty"}, "why": {"value": FREE_TEXT, "source": "tty"}}}))
    for document in (Spelled(PLAN), Always(PLAN)):
        for reader in READERS:
            assert buyer.facts_for(reader, document) is None
            assert buyer.facts_for(reader, document, with_source=True, with_time=True) is None
            assert buyer.buyer_answer(reader, document, "business_goal") is None
    for key in (Always("business_goal"), AsKey(FREE_TEXT)):
        assert buyer.buyer_answer("eom", PLAN, key) is None
    assert buyer.buyer_answer("eom", PLAN, "business_goal") == "lead"  # the plain spelling still reads


# --- the plan's read is filtered, and the file is left as it is ---

STORED = {
    "business_goal": {"value": "lead", "source": "tty", "product": "digital-analytics", "at": "2026-11-01T00:00:00Z"},
    "entity_formed": {"value": "no", "source": "page", "product": "eom", "at": "2026-11-02T00:00:00Z"},
    "why": {"value": FREE_TEXT, "source": "elicit", "product": "digital-analytics", "at": "2026-11-01T00:00:00Z"},
    "business_type": {"value": FREE_TEXT, "source": "tty", "product": "digital-analytics", "at": "2026-11-01T00:00:00Z"},
    "financial_statements": {"value": "sale", "source": "tty"},  # another key's choice
    "seeking_funding": {"value": ["yes"], "source": "tty"},  # not text
    "brand": {"value": "yes", "source": "tty"},  # a choice's text under a key the plan hasn't
    "business_goal ": {"value": "lead", "source": "tty"},  # a key the plan doesn't have, by a trailing space
}


@pytest.mark.parametrize("reader", READERS)
def test_the_plan_is_served_as_its_choices_alone_and_the_file_keeps_the_rest(reader):
    put(PLAN, json.dumps({"version": 1, "facts": STORED}))
    with open(store_path(PLAN), "rb") as f:
        before = f.read()
    assert buyer.facts_for(reader, PLAN) == {"business_goal": "lead", "entity_formed": "no"}
    assert buyer.facts_for(reader, PLAN, with_source=True) == {
        "business_goal": {"value": "lead", "source": "tty"}, "entity_formed": {"value": "no", "source": "page"}}
    assert buyer.facts_for(reader, PLAN, with_time=True) == {
        "business_goal": {"value": "lead", "at": "2026-11-01T00:00:00Z"},
        "entity_formed": {"value": "no", "at": "2026-11-02T00:00:00Z"}}
    with open(store_path(PLAN), "rb") as f:
        assert f.read() == before  # nothing was deleted
    assert set(load(PLAN)["facts"]) == set(STORED)


def test_a_recorded_choice_leaves_older_free_text_in_the_file_but_not_in_what_is_served():
    put(PLAN, json.dumps({"version": 1, "facts": {"why": {"value": FREE_TEXT, "source": "tty"}}}))
    buyer.record(PLAN, "business_goal", "sale", source="page", product="eom")
    assert set(load(PLAN)["facts"]) == {"why", "business_goal"}
    assert buyer.facts_for("eom", PLAN) == {"business_goal": "sale"}
    assert buyer.buyer_answer("eom", PLAN, "business_goal") == "sale"


def test_the_other_documents_are_served_as_they_are():
    buyer.record("discovery", "site_url", "https://example.test/shop", source="tty", product="digital-analytics")
    buyer.record("patents", "why", FREE_TEXT, source="elicit", product="digital-analytics")
    assert buyer.facts_for("eom", "discovery") == {"site_url": "https://example.test/shop"}
    assert buyer.facts_for("eom", "patents") == {"why": FREE_TEXT}
