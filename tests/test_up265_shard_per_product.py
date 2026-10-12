"""Each guide is decoded with its own product's shard, on every door (LAUNCHTRAIN-266 S-08, the product owner's "Full",
2026-10-11: "We need the shard to be product specific. We send a Shard per product.").

A buyer who owns two products holds two shards. claim writes one record per product (identity.json's products and the
KeyRing store's identity-shard-<product> names) and, for gateways up to 1.3.0, a pair naming the product claimed last.
Decode used to start from that pair. Now every door gives each guide the claimed record whose key opens it, and the pair
picks nothing. What decode says when no record opens a folder, and what an unclaimed --product does, keep their old words
until the product owner approves new ones.

Two products are claimed here, in both orders: the KeyRing and DAM, each with its own made-up shard. A third shard
belongs to a product never claimed. Every case runs main() under the test's scratch HOME with only the online shard check
replaced (guide_cli_fixtures.py).
"""
import json

import pytest

from guide_cli_fixtures import load_gateway, put, run, whole_file

KEYRING, DAM, NEVER = "coreforgedmcp-keyring", "digital-analytics-manager", "coreforgedmcp-paid-media"
K_SHARD, D_SHARD, N_SHARD = "4b" * 32, "da" * 32, "c0" * 32  # made up; N_SHARD's product is never claimed here
PRODUCT_OF = {K_SHARD: KEYRING, D_SHARD: DAM}
TEXT = {KEYRING: b"# Made-up KeyRing guide\n\nStep one.\n", DAM: b"# Made-up DAM guide\n\nStep one.\n",
        NEVER: b"# Made-up guide for a product not claimed\n"}
SHARD_OF = {KEYRING: K_SHARD, DAM: D_SHARD, NEVER: N_SHARD}
ORDERS = {"KeyRing then DAM": (K_SHARD, D_SHARD), "DAM then KeyRing": (D_SHARD, K_SHARD)}


@pytest.fixture
def gateway(monkeypatch):
    gw = load_gateway(monkeypatch)

    def verify_shard(shard, timeout=15.0):
        if shard not in PRODUCT_OF:
            raise ValueError("This shard is not recognized (made-up check).")
        return {"product": PRODUCT_OF[shard], "email_masked": "b***@example.com",
                "activated_at": "2026-10-11T00:00:00Z", "capabilities": []}

    monkeypatch.setattr(gw.identity, "verify_shard", verify_shard)
    return gw


def claim(gateway, monkeypatch, capsys, tmp_path, *shards):
    """claim each shard in turn, from an empty folder, as a buyer who bought both products would."""
    empty = tmp_path / "empty"
    empty.mkdir(exist_ok=True)
    for shard in shards:
        code, out, err = run(gateway, monkeypatch, capsys, "claim", shard, cwd=empty)
        assert code == 0 and out.startswith("Claimed!"), out + err


def guide(gateway, path, product):
    """``product``'s guide locked for its own shard, as the download writes GUIDE.md, at ``path``."""
    put(path, whole_file(gateway.decode, TEXT[product], shard=SHARD_OF[product], product=product))
    return path


def decoder(gateway, monkeypatch, capsys, *args):
    """The decoder run by itself, `python -m coreforged_mcp.cfmcp_guidebook_decode <args>`: (exit status, stdout, stderr)."""
    monkeypatch.setattr("sys.argv", ["cfmcp_guidebook_decode", *args])
    capsys.readouterr()
    try:
        gateway.decode.main()
        code = 0
    except SystemExit as e:
        code = 0 if e.code is None else e.code if isinstance(e.code, int) else 1
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def no_identity_json(gateway):
    (gateway.home / ".coreforged" / "identity.json").unlink()


# --- claimed_records and the decode doors ------------------------------------------------------------------------------

@pytest.mark.parametrize("order", ORDERS, ids=list(ORDERS))
def test_with_identity_json_gone_decode_opens_each_guide_with_its_own_products_record(
        gateway, monkeypatch, capsys, tmp_path, order):
    """The store's per-product names are records too: the last-claimed pair used to be all decode had without identity.json."""
    claim(gateway, monkeypatch, capsys, tmp_path, *ORDERS[order])
    no_identity_json(gateway)
    for product in (KEYRING, DAM):
        path = guide(gateway, tmp_path / f"{product}.gbk", product)
        code, out, err = run(gateway, monkeypatch, capsys, "decode", str(path))
        assert (code, out) == (0, TEXT[product].decode()), (product, err)
        assert "WARNING" not in err


@pytest.mark.parametrize("order", ORDERS, ids=list(ORDERS))
def test_with_identity_json_gone_the_decoder_by_itself_opens_each_guide_with_its_own_products_record(
        gateway, monkeypatch, capsys, tmp_path, order):
    claim(gateway, monkeypatch, capsys, tmp_path, *ORDERS[order])
    no_identity_json(gateway)
    for product in (KEYRING, DAM):
        path = guide(gateway, tmp_path / f"{product}.gbk", product)
        code, out, err = decoder(gateway, monkeypatch, capsys, str(path), "--auto")
        assert (code, out) == (0, TEXT[product].decode()), (product, err)


@pytest.mark.parametrize("order", ORDERS, ids=list(ORDERS))
def test_with_identity_json_gone_a_named_product_uses_its_own_record(gateway, monkeypatch, capsys, tmp_path, order):
    claim(gateway, monkeypatch, capsys, tmp_path, *ORDERS[order])
    no_identity_json(gateway)
    for product in (KEYRING, DAM):
        path = guide(gateway, tmp_path / f"{product}.gbk", product)
        code, out, err = run(gateway, monkeypatch, capsys, "decode", str(path), "--product", product)
        assert (code, out) == (0, TEXT[product].decode()), (product, err)


@pytest.mark.parametrize("order,last", [("KeyRing then DAM", DAM), ("DAM then KeyRing", KEYRING)])
def test_a_folder_no_record_opens_keeps_the_hint_naming_the_product_claimed_last(
        gateway, monkeypatch, capsys, tmp_path, order, last):
    """The hint's words wait for approval, so it says what it said before: the product claimed last."""
    claim(gateway, monkeypatch, capsys, tmp_path, *ORDERS[order])
    folder = tmp_path / "unclaimed"
    before = guide(gateway, folder / "GUIDE.md", NEVER).read_bytes()
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(folder))
    assert code == 1 and (folder / "GUIDE.md").read_bytes() == before
    assert f"This machine's stored identity is for '{last}'; pass --product <slug> or run claim" in err
    other = KEYRING if last == DAM else DAM
    assert f"Other registered products on this machine: {other}" in err


@pytest.mark.parametrize("order", ORDERS, ids=list(ORDERS))
def test_an_unclaimed_named_product_fails_as_before(gateway, monkeypatch, capsys, tmp_path, order):
    """--product naming a product not claimed keeps its old behaviour until its own refusal is approved: it borrows the
    shard of the product claimed last, the decode fails, and the exit status is 1."""
    claim(gateway, monkeypatch, capsys, tmp_path, *ORDERS[order])
    path = guide(gateway, tmp_path / "never.gbk", NEVER)
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(path), "--product", NEVER)
    assert code == 1 and "[DECRYPTION FAILED" in out and "whole-file decryption failed" in err
    assert json.loads((gateway.home / ".coreforged" / "identity.json").read_text(encoding="utf-8"))["products"].keys() \
        == {KEYRING, DAM}
