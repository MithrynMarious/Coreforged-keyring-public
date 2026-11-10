"""Test support for HUMANGATE-279 S-06 round 3: a buyer's discovery answers, recorded as their own channel records
them (the buyer store's discovery document, source "tty"), in the test's own home."""
import json
import os

from coreforged_mcp import cfmcp_buyer

WHO = ("set_up_by", "phone_holder", "admin")


def record_as_found(document, key, value, source, product="digital-analytics"):
    """cfmcp_buyer.record, except that a source it refuses is left in the document as an older version, or a hand edit,
    would leave it. record() takes only the buyer's channels and a product's scan, so the fact is recorded with one of
    them and the file's source is then put back to the one the test wants."""
    kept = source if source is None or source in cfmcp_buyer.RECORD_SOURCES else "scan"
    cfmcp_buyer.record(document, key, value, source=kept, product=product)
    if kept != source:
        path = os.path.join(os.path.expanduser("~"), ".coreforged", "buyer", f"{document}.json")
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        data["facts"][key]["source"] = source
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)


def buyer_said(key, value, source="tty"):
    record_as_found("discovery", key, value, source)


def cloud(answer):
    """The buyer's Cloud answer as discover(gcp_available=...) took it before round 3: "yes" or "y" is yes, any other
    answer is no, and a blank records nothing."""
    typed = (answer or "").strip().lower()
    if typed:
        buyer_said("gcp_available", "yes" if typed in ("yes", "y") else "no")


def google_setup(measurement_id="G-SEED0001"):
    """Steps 6 and 9's answers (S-07 round 3b): the buyer's Google-access yes and a GA4 measurement ID, recorded as
    their own channel records them."""
    buyer_said("google_access", "yes")
    buyer_said("measurement_id", measurement_id)


def consent():
    """Step 13's answers (S-07 round 4): the buyer's clear yes to both consent questions, as their own channel records
    them, so the gate passes on either way."""
    buyer_said("consent_works", "yes")
    buyer_said("no_consent_tool", "yes")


def conversions(count="1"):
    """Step 17's answer (S-07 round 4b): the buyer's own count of key events after one test conversion, as their own
    channel records it."""
    buyer_said("key_events", count)


def site_kind(value="leads"):
    """The commerce question's answer (S-07 round 6b): the buyer's own "sells" or "leads", from their own channel."""
    buyer_said("site_kind", value)


def who(value="me"):
    """The three "who" answers, each the same role."""
    for key in WHO:
        buyer_said(key, value)


def forget(key):
    """Take the fact under ``key`` out of the buyer store, for a test of a question nobody has answered yet."""
    path = os.path.join(os.path.expanduser("~"), ".coreforged", "buyer", "discovery.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return
    data.get("facts", {}).pop(key, None)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)


def unanswered():
    """Take every seeded discovery answer out, for a test of a buyer who has answered nothing."""
    for key in ("gcp_available",) + WHO:
        forget(key)


def stored(key):
    """The discovery fact under ``key`` in the buyer store, or None."""
    path = os.path.join(os.path.expanduser("~"), ".coreforged", "buyer", "discovery.json")
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f).get("facts", {}).get(key)
    except (OSError, ValueError):
        return None
