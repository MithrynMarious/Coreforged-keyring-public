"""The decoder's own help gives the product slug that opens a KeyRing guide (1.4.1, S-100).

`python -m coreforged_mcp.cfmcp_guidebook_decode --help` gave `keyring` as the example product slug. No KeyRing guide is
made for that slug: the download service makes them for coreforgedmcp-keyring (the slug of its shared test vectors, and of
the product `claim` registers), so a buyer who typed the example got a guide that would not open.

`coreforged-mcp decode --help` gives no example, and still doesn't.
"""
import json
import re
import sys
from pathlib import Path

import pytest

from dam_fixtures import load_guidebook_decode
from guide_cli_fixtures import load_gateway

VECTORS = json.loads((Path(__file__).resolve().parent / "data" / "envelope_v3_vectors.json").read_bytes().decode("utf-8"))
KEYRING_SLUG = next(v["product"] for v in VECTORS["vectors"] if v["name"] == "keyring-guide-lf")
EXAMPLE = re.compile(r"Product slug \(e\.g\. '([^']+)'\)")


def _help_of(main, monkeypatch, capsys, *argv) -> str:
    monkeypatch.setenv("COLUMNS", "200")  # argparse wraps at the terminal's width
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", *argv])
    capsys.readouterr()
    with pytest.raises(SystemExit) as stop:
        main()
    assert stop.value.code == 0
    return capsys.readouterr().out


def test_the_decoders_help_gives_the_slug_the_download_makes_keyring_guides_for(monkeypatch, capsys):
    decode = load_guidebook_decode("_s100_decoder_help")
    out = _help_of(decode.main, monkeypatch, capsys, "--help")
    assert EXAMPLE.search(out).group(1) == KEYRING_SLUG == "coreforgedmcp-keyring"
    assert "'keyring'" not in out


def test_the_example_is_a_product_the_gateway_knows_by_name(monkeypatch):
    identity = load_gateway(monkeypatch).identity
    assert identity._friendly_product(KEYRING_SLUG) == "CoreforgedMCP KeyRing"


def test_the_gateways_decode_help_gives_no_example_slug_to_get_wrong(monkeypatch, capsys):
    gateway = load_gateway(monkeypatch)
    out = _help_of(gateway.cli.main, monkeypatch, capsys, "decode", "--help")
    assert "--product PRODUCT" in out and "Product slug (default: from identity)" in out
    assert "'keyring'" not in out and "e.g." not in out
