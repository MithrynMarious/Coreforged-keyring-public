"""UPGRADEPATH-265 S-16: the license meter's case keys, its manifest block and its case ids (cfmcp_meter).

A website's key is its host name: the scheme, port, path, query, user info and a trailing dot are dropped, the name is
lowercased and IDNA-encoded, one leading "www." is folded, and a subdomain counts on its own (DEC-013). An ad account's
key is its Google Ads customer id, exactly 10 digits once hyphens and spaces are gone. A product's plugin.json declares
its meter as {"case": <kind>, "included": <n>}; no block means no meter (the KeyRing is free), and a block this gateway
can't read is refused, never taken for no block. A case's id is an HMAC keyed from the product's identity shard with the
product's slug in the derivation (AC4), so it never holds the case, is the same on every machine, and differs under
another shard or another product.
"""
import hashlib
import hmac
import json
import os
import re

import pytest

from coreforged_mcp import cfmcp_identity, cfmcp_meter
from coreforged_mcp.cfmcp_meter import MeterError

SHARD_A = hashlib.sha256(b"test shard a").hexdigest()
SHARD_B = hashlib.sha256(b"test shard b").hexdigest()
DAM = "digital-analytics-manager"
EOM = "engine-optimization-manager"
WEBSITES = cfmcp_meter.Terms("website", 5)


@pytest.fixture
def shards(monkeypatch):
    """Each product's shard as cfmcp_identity's reader gives it; a test changes the dict to claim another or unclaim."""
    claimed = {DAM: SHARD_A, EOM: SHARD_A}
    monkeypatch.setattr(cfmcp_identity, "load_all_identities",
                        lambda write_back=True: {slug: {"shard": shard} for slug, shard in claimed.items()})
    return claimed


def _meter_files():
    """The meter's files in ~/.coreforged: its ledger, the ledger's lock and anything set aside."""
    folder = os.path.join(os.path.expanduser("~"), ".coreforged")
    return [name for name in os.listdir(folder) if name.startswith("cfmcp_meter")] if os.path.isdir(folder) else []


# --- website keys -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("raw, key", [
    ("example.com", "example.com"),
    ("https://www.Example.com/a?b", "example.com"),
    ("EXAMPLE.COM.", "example.com"),
    ("  example.com  ", "example.com"),
    ("http://Shop.Example.com:8443/cart?x=1#top", "shop.example.com"),
    ("example.com:8080/path", "example.com"),
    ("ftp://example.com/", "example.com"),
    ("www.blog.example.com", "blog.example.com"),
    ("https://bücher.de/", "xn--bcher-kva.de"),
    ("BÜCHER.de", "xn--bcher-kva.de"),
    ("www.www.example.com", "www.example.com"),  # one leading www. is folded, not every one
    ("www.com", "www.com"),  # a www. with no domain behind it is the domain itself
    ("http://192.168.0.10:8080/", "192.168.0.10"),
    ("https://[2001:DB8::1]/", "2001:db8::1"),
])
def test_a_website_keys_by_its_host_name(raw, key):
    assert cfmcp_meter.case_key("website", raw) == key


def test_a_subdomain_counts_on_its_own():
    keys = {cfmcp_meter.case_key("website", raw) for raw in ("example.com", "blog.example.com", "shop.example.com")}
    assert keys == {"example.com", "blog.example.com", "shop.example.com"}


@pytest.mark.parametrize("raw", [
    "", "   ", None, 42, b"example.com", "https://", "//", ".", "http://:8080/", "http://exa mple.com",
    "exa\tmple.com", "example.com\x00", "exa_mple.com", "a..b.com", "example.com..", "-bad.com", "bad-.com",
    "*.example.com", "x" * 64 + ".com", "https://example.com:port/", "http://[::1", "https://ex%61mple.com/",
    "http://user:secret@Shop.Example.com:8443/cart",  # user info is refused, never dropped
])
def test_a_website_that_is_empty_or_unparsable_is_refused(raw):
    with pytest.raises(MeterError) as refused:
        cfmcp_meter.case_key("website", raw)
    assert refused.value.code in {"empty_case", "bad_host"}


# --- ad-account keys ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("raw", ["123-456-7890", "1234567890", " 123 456 7890 ", "123 - 456 - 7890"])
def test_an_ad_account_keys_by_its_ten_digit_customer_id(raw):
    assert cfmcp_meter.case_key("ad_account", raw) == "1234567890"


@pytest.mark.parametrize("raw", [
    "", "   ", "123-456-789", "12345678901", "123-456-789a", "123.456.7890", "123_456_7890", "+1234567890",
    "１２３４５６７８９０", "١٢٣٤٥٦٧٨٩٠",
    None, 1234567890,
])
def test_an_ad_account_that_is_not_ten_digits_is_refused(raw):
    with pytest.raises(MeterError) as refused:
        cfmcp_meter.case_key("ad_account", raw)
    assert refused.value.code == "bad_ad_account"


@pytest.mark.parametrize("kind", ["email", "Website", "ad-account", "", None])
def test_an_unknown_kind_of_case_is_refused(kind):
    with pytest.raises(MeterError) as refused:
        cfmcp_meter.case_key(kind, "example.com")
    assert refused.value.code == "unknown_kind"


# --- the manifest block -------------------------------------------------------------------------------------------

def test_a_manifest_declares_its_meter_and_one_without_the_block_is_not_metered():
    assert cfmcp_meter.read_terms({"name": "digital-analytics", "meter": {"case": "website", "included": 5}}) \
        == cfmcp_meter.Terms("website", 5)
    assert cfmcp_meter.read_terms({"name": "paid-media", "meter": {"case": "ad_account", "included": 5}}) \
        == cfmcp_meter.Terms("ad_account", 5)
    assert cfmcp_meter.read_terms({"name": "keyring"}) is None


def test_the_bundled_keyring_is_free_and_its_manifest_has_no_meter():
    path = os.path.join(os.path.dirname(cfmcp_meter.__file__), "plugins", "keyring", "plugin.json")
    with open(path, encoding="utf-8") as f:
        assert cfmcp_meter.read_terms(json.load(f)) is None


@pytest.mark.parametrize("block, code", [
    (None, "bad_meter_block"), ([], "bad_meter_block"), ("website", "bad_meter_block"),
    ({"case": "email", "included": 5}, "unknown_kind"), ({"included": 5}, "unknown_kind"),
    ({"case": "Website", "included": 5}, "unknown_kind"),
    ({"case": "website"}, "bad_included"), ({"case": "website", "included": 0}, "bad_included"),
    ({"case": "website", "included": -1}, "bad_included"), ({"case": "website", "included": 5.0}, "bad_included"),
    ({"case": "website", "included": "5"}, "bad_included"), ({"case": "website", "included": True}, "bad_included"),
    ({"case": "website", "included": None}, "bad_included"),
])
def test_a_meter_block_this_gateway_cant_read_is_refused_never_taken_for_no_meter(block, code):
    with pytest.raises(MeterError) as refused:
        cfmcp_meter.read_terms({"name": "digital-analytics", "meter": block})
    assert refused.value.code == code


@pytest.mark.parametrize("kind, included, code", [("email", 5, "unknown_kind"), ("website", 0, "bad_included"),
                                                  ("ad_account", True, "bad_included"), ("website", 2.5, "bad_included")])
def test_terms_made_in_code_are_held_to_the_same_rules(kind, included, code):
    with pytest.raises(MeterError) as refused:
        cfmcp_meter.Terms(kind, included)
    assert refused.value.code == code


def test_a_manifest_that_isnt_an_object_is_refused():
    with pytest.raises(MeterError) as refused:
        cfmcp_meter.read_terms(["meter"])
    assert refused.value.code == "bad_manifest"


# --- the slug -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("slug", ["", "../evil", "a/b", "a\\b", "DAM", "dam.json", "-dam", "dam-", "x" * 65, None,
                                  "dam\n", "dam\x00", "däm", 7])
def test_an_unsafe_slug_is_refused_before_it_reaches_a_path(slug, shards):
    calls = (lambda: cfmcp_meter.ledger_path(slug), lambda: cfmcp_meter.case_id(slug, "website", "example.com"),
             lambda: cfmcp_meter.check(slug, WEBSITES, "example.com"),
             lambda: cfmcp_meter.record(slug, WEBSITES, "example.com"), lambda: cfmcp_meter.status(slug, WEBSITES),
             lambda: cfmcp_meter.note_coreforged(slug, count=1, allowance=5), lambda: cfmcp_meter.unsynced_cases(slug))
    for call in calls:
        with pytest.raises(MeterError) as refused:
            call()
        assert refused.value.code == "bad_slug"
    assert _meter_files() == []


# --- case ids -----------------------------------------------------------------------------------------------------

def test_a_case_id_is_a_keyed_hash_that_never_holds_the_case(shards):
    case = cfmcp_meter.case_id(DAM, "website", "https://www.Example.com/a?b")
    assert re.fullmatch(r"[0-9a-f]{64}", case)
    assert "example" not in case
    assert case == cfmcp_meter.case_id(DAM, "website", "example.com")  # one site, one id, however it is spelled
    assert case not in {hashlib.sha256(text.encode()).hexdigest() for text in ("example.com", "www.example.com")}


def test_the_derivation_is_pinned_since_coreforged_counts_the_ids_every_machine_sends(shards):
    """Changing the derivation changes every id, so CoreForged would count each known site again (S-17)."""
    message = "\x1f".join(("coreforged meter case id v1", DAM, "website", "example.com")).encode("ascii")
    assert cfmcp_meter.case_id(DAM, "website", "https://www.example.com/") \
        == hmac.new(SHARD_A.encode("utf-8"), message, hashlib.sha256).hexdigest()


def test_one_site_has_another_id_under_another_shard_and_under_another_product(shards):
    dam_a = cfmcp_meter.case_id(DAM, "website", "example.com")
    eom_a = cfmcp_meter.case_id(EOM, "website", "example.com")  # the same shard, another product
    shards[DAM] = SHARD_B
    dam_b = cfmcp_meter.case_id(DAM, "website", "example.com")
    assert len({dam_a, eom_a, dam_b}) == 3


def test_one_site_has_one_id_on_every_machine_the_license_runs_on(shards, tmp_path, monkeypatch):
    here = cfmcp_meter.case_id(DAM, "website", "https://example.com/")
    elsewhere = tmp_path / "another-machine"
    elsewhere.mkdir()
    monkeypatch.setenv("HOME", str(elsewhere))
    monkeypatch.setenv("USERPROFILE", str(elsewhere))
    assert cfmcp_meter.case_id(DAM, "website", "Example.COM") == here


def test_an_ad_accounts_id_is_keyed_the_same_way(shards):
    case = cfmcp_meter.case_id(DAM, "ad_account", "123-456-7890")
    assert re.fullmatch(r"[0-9a-f]{64}", case) and "1234567890" not in case
    assert case == cfmcp_meter.case_id(DAM, "ad_account", "1234567890")
    assert case != cfmcp_meter.case_id(DAM, "website", "1234567890")  # the kind is in the derivation


def test_without_a_shard_there_is_no_case_id(shards):
    shards.clear()
    with pytest.raises(MeterError) as refused:
        cfmcp_meter.case_id(DAM, "website", "example.com")
    assert refused.value.code == "unclaimed"
