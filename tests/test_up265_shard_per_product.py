# INTENT: code does print locked (no Activation code on this computer opened it) in place of wrong_shard in decode's summary (WS1, WS1b; F22), and the claim lines without --shard or <activation-code> (CL3, D1b to D1e); check expects the old status word and lines; spec says his sixth batch (WS1, WS1b, D1b) and his fourth (CL3, D1d, D1e).
"""Each guide is decoded with its own product's shard, on every door (LAUNCHTRAIN-266 S-08, the product owner's "Full",
2026-10-11: "We need the shard to be product specific. We send a Shard per product.").

A buyer who owns two products holds two shards. claim writes one record per product (identity.json's products and the
KeyRing store's identity-shard-<product> names) and, for gateways up to 1.3.0, a pair naming the product claimed last.
Decode used to start from that pair. Now every door gives each guide the claimed record whose key opens it, and the pair
picks nothing. When no record opens a folder, decode says so and lists the products claimed; an unclaimed --product is
refused before anything is decrypted. Both are in the words the product owner approved (2026-10-12).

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
# The products claimed in the order they were claimed, as decode lists them in its refusal and in its hint.
CLAIMED_HERE = {"KeyRing then DAM": f"{KEYRING}, {DAM}", "DAM then KeyRing": f"{DAM}, {KEYRING}"}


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


def refusal(product, claimed):
    """Everything decode writes on stderr for a --product that is not claimed here, word for word."""
    return (f"Error: no Activation code for '{product}' is claimed on this machine (claimed here: {claimed}). "
            "Run 'coreforged-mcp claim' first.\n")


def folder_hint(folder, claimed, plugin=None):
    """Everything decode writes on stderr when no claimed product opens a file in ``folder``, word for word. The
    plugin.json line is there only when the folder has a plugin.json with a name."""
    named = f"  The folder's plugin.json names it '{plugin}'.\n" if plugin else ""
    return (f"\nThe guide files in '{folder}' don't open for any product claimed on this machine. "
            "Run 'coreforged-mcp claim' for the product this folder holds.\n"
            f"{named}  Products claimed on this machine: {claimed}\n")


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


@pytest.mark.parametrize("order", ORDERS, ids=list(ORDERS))
def test_a_folder_no_record_opens_gets_the_hint_listing_the_products_claimed(
        gateway, monkeypatch, capsys, tmp_path, order):
    """The hint says the folder's guide files open for no claimed product and lists every claimed product, in the order
    they were claimed. The product claimed last gets no mention of its own."""
    # INTENT: code does say the guide files in the folder don't open for any product claimed on this machine, and list
    # every claimed product; check expected (this test, named ..._keeps_the_hint_naming_the_product_claimed_last) "This
    # machine's stored identity is for '<the product claimed last>'; pass --product <slug> or run claim ..." and "Other
    # registered products on this machine: <the other>"; spec says the Magistrate's approval of addendum item 10
    # (2026-10-12).
    claim(gateway, monkeypatch, capsys, tmp_path, *ORDERS[order])
    folder = tmp_path / "unclaimed"
    before = guide(gateway, folder / "GUIDE.md", NEVER).read_bytes()
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(folder))
    assert (code, out) == (1, ""), "it stops before the summary"
    assert err == folder_hint(folder, CLAIMED_HERE[order])
    assert (folder / "GUIDE.md").read_bytes() == before


def test_the_folder_hint_names_the_plugin_json_name_when_the_folder_has_one(gateway, monkeypatch, capsys, tmp_path):
    # INTENT: code does print "The folder's plugin.json names it '<name>'." between the two other lines of the hint; check
    # expects (a new test: no test pinned the plugin.json line before) the line word for word, and its absence when the
    # folder has no plugin.json (the test above); spec says the Magistrate's approval of addendum item 10 (2026-10-12).
    claim(gateway, monkeypatch, capsys, tmp_path, K_SHARD, D_SHARD)
    folder = tmp_path / "unclaimed"
    before = guide(gateway, folder / "GUIDE.md", NEVER).read_bytes()
    put(folder / "plugin.json", json.dumps({"name": "paid-media"}).encode("utf-8"))
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(folder))
    assert (code, out) == (1, "")
    assert err == folder_hint(folder, CLAIMED_HERE["KeyRing then DAM"], plugin="paid-media")
    assert (folder / "GUIDE.md").read_bytes() == before


@pytest.mark.parametrize("order", ORDERS, ids=list(ORDERS))
def test_an_unclaimed_named_product_is_refused_before_anything_is_decrypted(
        gateway, monkeypatch, capsys, tmp_path, order):
    """--product naming a product not claimed is refused before anything is decrypted: one line on stderr that names the
    product and the products claimed, exit 1, nothing on stdout, and the guide is left as it was."""
    # INTENT: code does refuse an unclaimed --product in one line on stderr, before anything is decrypted, with exit 1 and
    # nothing on stdout; check expected (this test, named ..._fails_as_before) the shard of the product claimed last
    # borrowed, "[DECRYPTION FAILED" on stdout and "whole-file decryption failed" on stderr; spec says the Magistrate's
    # approval of addendum item 9 (2026-10-12).
    claim(gateway, monkeypatch, capsys, tmp_path, *ORDERS[order])
    path = guide(gateway, tmp_path / "never.gbk", NEVER)
    before = path.read_bytes()
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(path), "--product", NEVER)
    assert (code, out) == (1, "")
    assert err == refusal(NEVER, CLAIMED_HERE[order])
    assert path.read_bytes() == before
    assert json.loads((gateway.home / ".coreforged" / "identity.json").read_text(encoding="utf-8"))["products"].keys() \
        == {KEYRING, DAM}


def test_a_named_product_with_nothing_claimed_still_gets_no_identity_found_first(gateway, monkeypatch, capsys, tmp_path):
    """The refusal lists the products claimed, so it needs one: with none claimed, decode says what it said before it
    had a refusal, on stdout, with exit 1."""
    # INTENT: code does reach the refusal only when a product is claimed; check expects (a new test) "No identity found"
    # first when none is, as the same command printed before; spec says the Magistrate's approval of addendum item 9
    # (2026-10-12): "With none claimed, it still prints 'No identity found' first".
    path = guide(gateway, tmp_path / "never.gbk", NEVER)
    before = path.read_bytes()
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(path), "--product", NEVER)
    assert (code, out, err) == (1, "No identity found. Run 'coreforged-mcp claim' first.\n", "")
    assert path.read_bytes() == before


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
    assert (code, out) == (1, summary(("GUIDE.md", "decoded"), (os.path.normpath(JOURNEY), "locked (no Activation code on this computer opened it)"))), err
    assert (folder / "GUIDE.md").read_bytes() == TEXT[KEYRING] and (folder / JOURNEY).read_bytes() == before
    assert "WARNING" not in err


def test_a_named_product_decodes_its_own_files_in_a_folder_and_leaves_the_others(gateway, monkeypatch, capsys, tmp_path):
    claim(gateway, monkeypatch, capsys, tmp_path, K_SHARD, D_SHARD)
    folder = two_products_folder(gateway, tmp_path / "unzipped")
    before = (folder / "GUIDE.md").read_bytes()
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(folder), "--product", DAM)
    assert (code, out) == (1, summary(("GUIDE.md", "locked (no Activation code on this computer opened it)"), (os.path.normpath(JOURNEY), "decoded"))), err
    assert (folder / "GUIDE.md").read_bytes() == before and (folder / JOURNEY).read_bytes() == TEXT[DAM]
    assert "WARNING" not in err


@pytest.mark.parametrize("order", ORDERS, ids=list(ORDERS))
def test_an_unclaimed_named_product_is_refused_for_a_folder_and_every_file_stays_as_it_was(
        gateway, monkeypatch, capsys, tmp_path, order):
    """The refusal comes before the folder is read, so the guides of the claimed products in it are left locked too."""
    # INTENT: code does refuse an unclaimed --product for a folder as it does for a file, before any file in the folder is
    # read, with exit 1, nothing on stdout (no summary) and every file as it was; check expects (a new test; the old code
    # borrowed the shard of the product claimed last and listed each file as wrong_shard); spec says the Magistrate's
    # approval of addendum item 9 (2026-10-12).
    claim(gateway, monkeypatch, capsys, tmp_path, *ORDERS[order])
    folder = two_products_folder(gateway, tmp_path / "unzipped")
    guide(gateway, folder / "journey" / "02-never.md", NEVER, filename="journey/02-never.md")

    def files():
        return {path.relative_to(folder): path.read_bytes() for path in folder.rglob("*") if path.is_file()}

    before = files()
    assert len(before) == 3, "the KeyRing's guide, DAM's journey step and the unclaimed product's"
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(folder), "--product", NEVER)
    assert (code, out) == (1, "")
    assert err == refusal(NEVER, CLAIMED_HERE[order])
    assert files() == before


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


# --- --shard named alone -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("order", ORDERS, ids=list(ORDERS))
def test_a_shard_named_alone_decodes_its_own_products_guide(gateway, monkeypatch, capsys, tmp_path, order):
    """It used to go with the product claimed last, so the other product's shard named alone failed on its own guide."""
    claim(gateway, monkeypatch, capsys, tmp_path, *ORDERS[order])
    for product in (KEYRING, DAM):
        path = guide(gateway, tmp_path / f"{product}.gbk", product)
        code, out, err = run(gateway, monkeypatch, capsys, "decode", str(path), "--shard", SHARD_OF[product])
        assert (code, out) == (0, TEXT[product].decode()), (product, err)
        assert "WARNING" not in err


@pytest.mark.parametrize("order", ORDERS, ids=list(ORDERS))
def test_a_shard_named_alone_decodes_its_own_products_files_in_a_folder(gateway, monkeypatch, capsys, tmp_path, order):
    claim(gateway, monkeypatch, capsys, tmp_path, *ORDERS[order])
    folder = two_products_folder(gateway, tmp_path / "unzipped")
    before = (folder / "GUIDE.md").read_bytes()
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(folder), "--shard", D_SHARD)
    assert (code, out) == (1, summary(("GUIDE.md", "locked (the Activation code you typed didn't open it)"), (os.path.normpath(JOURNEY), "decoded"))), err
    assert (folder / "GUIDE.md").read_bytes() == before and (folder / JOURNEY).read_bytes() == TEXT[DAM]
    # INTENT: code does print the hint ("... don't open for any product claimed on this machine") only when no file in the
    # folder opened, and one did; check expected "stored identity is for" absent from stderr, words the hint no longer has,
    # so the check would pass for any hint; spec says the Magistrate's approval of addendum item 10 (2026-10-12).
    assert "WARNING" not in err and "don't open for any product claimed on this machine" not in err


def test_a_shard_recorded_for_no_product_fails_on_a_guide_as_any_wrong_shard_does(gateway, monkeypatch, capsys, tmp_path):
    """Tried with each claimed product, it opens nothing, so the guide's ordinary failure follows, with exit 1."""
    claim(gateway, monkeypatch, capsys, tmp_path, K_SHARD, D_SHARD)
    path = guide(gateway, tmp_path / "never.gbk", NEVER)
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(path), "--shard", N_SHARD)
    assert code == 1 and "[DECRYPTION FAILED" in out and "whole-file decryption failed" in err


@pytest.mark.parametrize("order", ORDERS, ids=list(ORDERS))
def test_a_shard_recorded_for_no_product_that_opens_nothing_in_a_folder_gets_the_hint(
        gateway, monkeypatch, capsys, tmp_path, order):
    """Tried with each claimed product, the shard opens nothing, so the hint is the one a folder gets with no flags."""
    # INTENT: code does say the guide files in the folder don't open for any product claimed on this machine, and list every
    # claimed product, for a --shard recorded for no product too; check expected (this test, named ..._keeps_the_hint)
    # "This machine's stored identity is for '<the product claimed last>'; pass --product <slug> or run claim ...";
    # spec says the Magistrate's approval of addendum item 10 (2026-10-12).
    claim(gateway, monkeypatch, capsys, tmp_path, *ORDERS[order])
    folder = tmp_path / "unclaimed"
    before = guide(gateway, folder / "GUIDE.md", NEVER).read_bytes()
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(folder), "--shard", N_SHARD)
    assert (code, out) == (1, ""), "it stops before the summary"
    assert err == folder_hint(folder, CLAIMED_HERE[order])
    assert (folder / "GUIDE.md").read_bytes() == before


# --- stage shards: a stage of a guide, encrypted whole with its own shard and the product's slug ------------------------

STAGE = "5a" * 32  # made up: the shard of a stage of DAM's guide
STAGE_FILE = "RefinedWisdom1.md"
STAGE_TEXT = b"# Made-up DAM guide, stage one\n\nThe stage's own step.\n"


def stage_file(gateway, path):
    """A stage of DAM's guide, encrypted whole with derive_key(the stage's shard, DAM's slug), as the encoder derives."""
    put(path, whole_file(gateway.decode, STAGE_TEXT, shard=STAGE, product=DAM, filename=STAGE_FILE))
    return path


@pytest.mark.parametrize("order", ORDERS, ids=list(ORDERS))
def test_a_stage_shard_named_alone_opens_its_stage_file_when_it_is_recorded_for_no_product(
        gateway, monkeypatch, capsys, tmp_path, order):
    """Recorded for no product, the stage's shard is tried with each claimed product, and DAM's slug opens the stage."""
    claim(gateway, monkeypatch, capsys, tmp_path, *ORDERS[order])
    path = stage_file(gateway, tmp_path / STAGE_FILE)
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(path), "--shard", STAGE)
    assert (code, out) == (0, STAGE_TEXT.decode()), err
    assert "WARNING" not in err


@pytest.mark.parametrize("claims", [(D_SHARD, STAGE, K_SHARD), (K_SHARD, D_SHARD, STAGE)],
                         ids=["DAM, its stage, then KeyRing", "KeyRing, DAM, then its stage"])
def test_a_stage_shard_named_alone_opens_its_stage_file_when_it_is_recorded(gateway, monkeypatch, capsys, tmp_path, claims):
    """Claimed, the stage's shard is recorded as DAM's: one shard per product is the only record there is."""
    monkeypatch.setitem(PRODUCT_OF, STAGE, DAM)  # the made-up check answers DAM for the stage's shard
    claim(gateway, monkeypatch, capsys, tmp_path, *claims)
    assert (STAGE, DAM) in gateway.decode.claimed_records()[0]
    path = stage_file(gateway, tmp_path / STAGE_FILE)
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(path), "--shard", STAGE)
    assert (code, out) == (0, STAGE_TEXT.decode()), err
    assert "WARNING" not in err


# --- the names a guide may have at the folder's root -------------------------------------------------------------------

# Each name a guide may have, one of them in a second casing at least; and names that are not a guide's.
ACCEPTED = ("GUIDE.md", "guide.md", "KeyRing_Guide.md", "KEYRING_GUIDE.MD", "DAM_Guide.md", "dam_guide.md", "PMM_Guide.md",
            "pmm_GUIDE.md", "RefinedWisdom1.md", "refinedwisdom12.md", "RefinedWisdom.md", "KeyRing_RefinedWisdom.md",
            "KeyRing_RefinedWisdom1.md", "KEYRING_REFINEDWISDOM1.MD")
IGNORED = ("RefinedWisdomNotes.md", "Guide1.md", "notes.md", "KeyRing_Guide.txt", "Refined_Wisdom1.md")


@pytest.mark.parametrize("name", ACCEPTED)
def test_claim_decrypts_a_guide_with_each_accepted_name_in_its_folder(gateway, monkeypatch, capsys, tmp_path, name):
    folder = tmp_path / "unzipped"
    guide(gateway, folder / name, KEYRING, filename=name)
    code, out, err = run(gateway, monkeypatch, capsys, "claim", K_SHARD, cwd=folder)
    assert code == 0 and "Decrypted 1 file(s) in " in out and f"\n  {name}\n" in out, out + err
    assert (folder / name).read_bytes() == TEXT[KEYRING]


@pytest.mark.parametrize("name", ACCEPTED)
def test_decode_decrypts_a_guide_with_each_accepted_name_in_a_folder_and_in_a_zip(
        gateway, monkeypatch, capsys, tmp_path, name):
    claim(gateway, monkeypatch, capsys, tmp_path, K_SHARD)
    folder = tmp_path / "unzipped"
    guide(gateway, folder / name, KEYRING, filename=name)
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(folder))
    assert (code, out) == (0, summary((name, "decoded"))), err
    assert (folder / name).read_bytes() == TEXT[KEYRING]
    archive = tmp_path / "product.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr(name, whole_file(gateway.decode, TEXT[KEYRING], shard=K_SHARD, product=KEYRING, filename=name))
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(archive))
    assert (code, out) == (0, summary((name, "decoded"))), err
    with zipfile.ZipFile(archive) as zf:
        assert zf.read(name) == TEXT[KEYRING]


@pytest.mark.parametrize("name", ACCEPTED)
def test_the_decoder_by_itself_decrypts_a_guide_with_each_accepted_name(gateway, monkeypatch, capsys, tmp_path, name):
    """The decoder takes the file it is given, whatever its name."""
    claim(gateway, monkeypatch, capsys, tmp_path, K_SHARD)
    path = guide(gateway, tmp_path / "files" / name, KEYRING, filename=name)
    code, out, err = decoder(gateway, monkeypatch, capsys, str(path), "--auto")
    assert (code, out) == (0, TEXT[KEYRING].decode()), err


@pytest.mark.parametrize("name", IGNORED)
def test_a_guide_under_any_other_name_is_left_alone_by_claim_and_decode(gateway, monkeypatch, capsys, tmp_path, name):
    folder = tmp_path / "unzipped"
    before = guide(gateway, folder / name, KEYRING, filename=name).read_bytes()
    code, out, err = run(gateway, monkeypatch, capsys, "claim", K_SHARD, cwd=folder)
    assert code == 0 and "Decrypted" not in out and (folder / name).read_bytes() == before, out + err
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(folder))
    assert out == f"No encrypted guide files found under {folder}\n" and (folder / name).read_bytes() == before, err
    archive = tmp_path / "product.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr(name, before)
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(archive))
    assert out == f"No encrypted guide files found under {archive}\n", err
    with zipfile.ZipFile(archive) as zf:
        assert zf.read(name) == before


@pytest.mark.parametrize("order", ORDERS, ids=list(ORDERS))
def test_a_stage_shard_named_alone_opens_its_stage_file_in_a_folder(gateway, monkeypatch, capsys, tmp_path, order):
    """The folder holds DAM's guide and a stage of it, RefinedWisdom1.md, locked with the stage's own shard."""
    claim(gateway, monkeypatch, capsys, tmp_path, *ORDERS[order])
    folder = tmp_path / "unzipped"
    before = guide(gateway, folder / "GUIDE.md", DAM).read_bytes()
    stage_file(gateway, folder / STAGE_FILE)
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(folder), "--shard", STAGE)
    assert (code, out) == (1, summary(("GUIDE.md", "locked (the Activation code you typed didn't open it)"), (STAGE_FILE, "decoded"))), err
    assert (folder / "GUIDE.md").read_bytes() == before and (folder / STAGE_FILE).read_bytes() == STAGE_TEXT


# --- an identity.json of the wrong shape -------------------------------------------------------------------------------

MISSHAPEN = {"products null": {"products": None}, "products a list": {"products": ["x"]},
             "products a string": {"products": "abc"},
             "an entry not an object": {"products": {KEYRING: "a hand edit", DAM: {"shard": D_SHARD}}}}


@pytest.mark.parametrize("shape", MISSHAPEN)
def test_a_misshapen_identity_json_leaves_decode_the_stores_records(gateway, monkeypatch, capsys, tmp_path, shape):
    """Every door reads its records through load_all_identities, which raised on these shapes."""
    claim(gateway, monkeypatch, capsys, tmp_path, K_SHARD, D_SHARD)
    (gateway.home / ".coreforged" / "identity.json").write_text(json.dumps(MISSHAPEN[shape]), encoding="utf-8")
    for product in (KEYRING, DAM):
        path = guide(gateway, tmp_path / f"{product}.gbk", product)
        code, out, err = run(gateway, monkeypatch, capsys, "decode", str(path))
        assert (code, out) == (0, TEXT[product].decode()), (product, err)
        code, out, err = decoder(gateway, monkeypatch, capsys, str(path), "--auto")
        assert (code, out) == (0, TEXT[product].decode()), (product, err)


# --- claim's two scans: every claimed record, and no warning for a guide none opens -----------------------------------

@pytest.mark.parametrize("order", ORDERS, ids=list(ORDERS))
def test_claim_unlocks_a_still_locked_guide_of_a_product_claimed_before_in_its_folder(
        gateway, monkeypatch, capsys, tmp_path, order):
    """claim used to try only the shard it was claiming, so the other product's guide stayed locked, with a WARNING."""
    first, second = ORDERS[order]
    claim(gateway, monkeypatch, capsys, tmp_path, first)
    folder = guide(gateway, tmp_path / "kit" / "GUIDE.md", PRODUCT_OF[first]).parent
    code, out, err = run(gateway, monkeypatch, capsys, "claim", second, "--path", str(folder))
    assert code == 0 and "Decrypted 1 file(s) in " in out and "\n  GUIDE.md\n" in out, out + err
    assert (folder / "GUIDE.md").read_bytes() == TEXT[PRODUCT_OF[first]]
    assert "WARNING" not in err and "Skipped" not in out


@pytest.mark.parametrize("order", ORDERS, ids=list(ORDERS))
def test_claim_unlocks_a_still_locked_guidebook_of_a_product_claimed_before_in_the_guides_folder(
        gateway, monkeypatch, capsys, tmp_path, order):
    first, second = ORDERS[order]
    claim(gateway, monkeypatch, capsys, tmp_path, first)
    guides = gateway.home / ".coreforged" / "guides"
    product = PRODUCT_OF[first]
    put(guides / "first.gbk", whole_file(gateway.decode, TEXT[product], shard=first, product=product))
    code, out, err = run(gateway, monkeypatch, capsys, "claim", second, cwd=tmp_path / "empty")
    assert code == 0 and "Decoded 1 guide(s):\n  first.gbk -> first.md\n" in out, out + err
    assert (guides / "first.md").read_bytes() == TEXT[product]
    assert "WARNING" not in err and "Skipped" not in out


def test_claim_skips_a_guide_no_claimed_product_opens_without_a_warning(gateway, monkeypatch, capsys, tmp_path):
    """No record opens it, so claim tries no decryption: each file stays as it was, in the summary line as before."""
    folder = tmp_path / "kit"
    before = guide(gateway, folder / "GUIDE.md", NEVER).read_bytes()
    put(gateway.home / ".coreforged" / "guides" / "never.gbk", before)
    code, out, err = run(gateway, monkeypatch, capsys, "claim", K_SHARD, "--path", str(folder))
    assert code == 0 and "WARNING" not in err, out + err
    assert out.strip().endswith("Skipped 2 file(s) that didn't match this Activation code/product: never.gbk, GUIDE.md")
    assert (folder / "GUIDE.md").read_bytes() == before
    assert (gateway.home / ".coreforged" / "guides" / "never.gbk").read_bytes() == before


@pytest.mark.parametrize("order", ORDERS, ids=list(ORDERS))
def test_claim_decrypts_a_mixed_folder_file_by_file(gateway, monkeypatch, capsys, tmp_path, order):
    first, second = ORDERS[order]
    claim(gateway, monkeypatch, capsys, tmp_path, first)
    folder = two_products_folder(gateway, tmp_path / "unzipped")
    never = guide(gateway, folder / "journey" / "02-never.md", NEVER, filename="journey/02-never.md").read_bytes()
    code, out, err = run(gateway, monkeypatch, capsys, "claim", second, "--path", str(folder))
    assert code == 0 and "WARNING" not in err, out + err
    assert (folder / "GUIDE.md").read_bytes() == TEXT[KEYRING] and (folder / JOURNEY).read_bytes() == TEXT[DAM]
    assert (folder / "journey" / "02-never.md").read_bytes() == never
    assert out.strip().endswith(
        f"Skipped 1 file(s) that didn't match this Activation code/product: {os.path.normpath('journey/02-never.md')}")
