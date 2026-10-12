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
import os
import zipfile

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


def guide(gateway, path, product, filename="GUIDE.md"):
    """``product``'s guide locked for its own shard, as the download writes GUIDE.md, at ``path``."""
    put(path, whole_file(gateway.decode, TEXT[product], shard=SHARD_OF[product], product=product, filename=filename))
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


# --- a folder or zip: each file with its own product's record ----------------------------------------------------------

JOURNEY = "journey/01-discovery.md"  # a journey step, beside the KeyRing's GUIDE.md


def two_products_folder(gateway, folder, second=DAM):
    """The KeyRing's GUIDE.md and ``second``'s first journey step in one folder, each locked for its own product."""
    guide(gateway, folder / "GUIDE.md", KEYRING)
    guide(gateway, folder / JOURNEY, second, filename=JOURNEY)
    return folder


def summary(*lines):
    """decode's summary for a folder: (file, status) per line, the journey step's path as the folder walk writes it."""
    ok = sum(status == "decoded" for _, status in lines)
    return f"Decrypted {ok} of {len(lines)} file(s):\n" + "".join(f"  {name}: {status}\n" for name, status in lines)


@pytest.mark.parametrize("order", ORDERS, ids=list(ORDERS))
def test_a_folder_holding_two_products_guides_decodes_each_with_its_own_products_record(
        gateway, monkeypatch, capsys, tmp_path, order):
    """One identity used to be chosen for the whole folder: the first that opened any file in it."""
    claim(gateway, monkeypatch, capsys, tmp_path, *ORDERS[order])
    folder = two_products_folder(gateway, tmp_path / "unzipped")
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(folder))
    assert (code, out) == (0, summary(("GUIDE.md", "decoded"), (os.path.normpath(JOURNEY), "decoded"))), err
    assert (folder / "GUIDE.md").read_bytes() == TEXT[KEYRING] and (folder / JOURNEY).read_bytes() == TEXT[DAM]
    assert "WARNING" not in err


@pytest.mark.parametrize("order", ORDERS, ids=list(ORDERS))
def test_a_zip_holding_two_products_guides_decodes_each_with_its_own_products_record(
        gateway, monkeypatch, capsys, tmp_path, order):
    claim(gateway, monkeypatch, capsys, tmp_path, *ORDERS[order])
    archive = tmp_path / "product.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("GUIDE.md", whole_file(gateway.decode, TEXT[KEYRING], shard=K_SHARD, product=KEYRING))
        zf.writestr(JOURNEY, whole_file(gateway.decode, TEXT[DAM], shard=D_SHARD, product=DAM, filename=JOURNEY))
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(archive))
    assert (code, out) == (0, summary(("GUIDE.md", "decoded"), (JOURNEY, "decoded"))), err
    with zipfile.ZipFile(archive) as zf:
        assert zf.read("GUIDE.md") == TEXT[KEYRING] and zf.read(JOURNEY) == TEXT[DAM]
    assert "WARNING" not in err


@pytest.mark.parametrize("order", ORDERS, ids=list(ORDERS))
def test_in_a_folder_a_guide_no_claimed_product_opens_is_left_as_it_was_with_no_warning(
        gateway, monkeypatch, capsys, tmp_path, order):
    """No claimed record opens it, so no decryption is tried: the summary lists it and the exit status is 1."""
    claim(gateway, monkeypatch, capsys, tmp_path, *ORDERS[order])
    folder = two_products_folder(gateway, tmp_path / "unzipped", second=NEVER)
    before = (folder / JOURNEY).read_bytes()
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(folder))
    assert (code, out) == (1, summary(("GUIDE.md", "decoded"), (os.path.normpath(JOURNEY), "wrong_shard"))), err
    assert (folder / "GUIDE.md").read_bytes() == TEXT[KEYRING] and (folder / JOURNEY).read_bytes() == before
    assert "WARNING" not in err


def test_a_named_product_decodes_its_own_files_in_a_folder_and_leaves_the_others(gateway, monkeypatch, capsys, tmp_path):
    claim(gateway, monkeypatch, capsys, tmp_path, K_SHARD, D_SHARD)
    folder = two_products_folder(gateway, tmp_path / "unzipped")
    before = (folder / "GUIDE.md").read_bytes()
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(folder), "--product", DAM)
    assert (code, out) == (1, summary(("GUIDE.md", "wrong_shard"), (os.path.normpath(JOURNEY), "decoded"))), err
    assert (folder / "GUIDE.md").read_bytes() == before and (folder / JOURNEY).read_bytes() == TEXT[DAM]
    assert "WARNING" not in err


def test_choosing_a_guides_record_decrypts_nothing(gateway, monkeypatch):
    """The record is chosen by the signature alone, so no key decrypts anything while the choice is made."""
    calls = []
    real = gateway.decode.fernet_decrypt
    monkeypatch.setattr(gateway.decode, "fernet_decrypt", lambda token, key: calls.append(key) or real(token, key))
    source = whole_file(gateway.decode, TEXT[DAM], shard=D_SHARD, product=DAM).decode("utf-8")
    records = [(K_SHARD, KEYRING), (N_SHARD, NEVER), (D_SHARD, DAM)]
    assert gateway.decode.pick_identity_for(source, records) == (D_SHARD, DAM)
    assert gateway.decode.pick_identity_for(source, list(reversed(records))) == (D_SHARD, DAM)
    assert gateway.decode.pick_identity_for(source, records[:2]) == (K_SHARD, KEYRING), "none opens it: the first"
    not_a_token = "<!-- CIPHERTEXT:1 -->\nnot a token\n<!-- /CIPHERTEXT:1 -->\n"
    assert gateway.decode.pick_identity_for(not_a_token, records) == (K_SHARD, KEYRING)
    assert calls == []
