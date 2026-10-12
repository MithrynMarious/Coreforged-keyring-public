"""The production v3 encoder takes no nonce, and the tests have an entry point of their own (1.4.1, S-100 B-1).

encode_whole_file_v3 took an optional nonce "for tests and tools". One key seals all of a buyer's files, and a nonce repeated
under one key breaks AES-GCM, so a parameter any caller could set is a way to do that by mistake. The download service has
no such parameter: its production encoder draws its own nonce, and a separate encodeWholeFileV3ForTestsOnly takes one for
the cross-language vectors. This is the same shape. encode_whole_file_v3 always draws 12 fresh bytes from os.urandom, and
encode_whole_file_v3_for_tests_only takes the nonce, for the tests that reproduce the vectors. Nothing in the package calls
the second.
"""
import ast
import base64
import inspect
from pathlib import Path

import pytest

from dam_fixtures import load_guidebook_decode

PACKAGE = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp"
S1 = "ab" * 32
KEYRING = "coreforgedmcp-keyring"
TESTS_ONLY = "encode_whole_file_v3_for_tests_only"


@pytest.fixture
def gmod():
    return load_guidebook_decode("_s100_encoder_nonce")


def _nonce_of(envelope: str) -> bytes:
    return base64.urlsafe_b64decode(envelope.split("\n")[5])[:12]


def test_the_production_encoder_has_no_nonce_parameter(gmod):
    assert "nonce" not in inspect.signature(gmod.encode_whole_file_v3).parameters
    assert list(inspect.signature(gmod.encode_whole_file_v3).parameters) == ["data", "shard", "product_slug", "source"]


@pytest.mark.parametrize("how", ["by name", "by position"])
def test_the_production_encoder_refuses_a_nonce_however_it_is_passed(gmod, how):
    with pytest.raises(TypeError):
        if how == "by name":
            gmod.encode_whole_file_v3(b"x", S1, KEYRING, "KeyRing_Guide.md", nonce=bytes(12))
        else:
            gmod.encode_whole_file_v3(b"x", S1, KEYRING, "KeyRing_Guide.md", bytes(12))


def test_the_production_encoder_draws_its_own_nonce_from_urandom_each_time(gmod, monkeypatch):
    drawn = []

    def watched(count):
        drawn.append(count)
        return bytes([len(drawn)]) * count

    monkeypatch.setattr(gmod.os, "urandom", watched)
    first = gmod.encode_whole_file_v3(b"same", S1, KEYRING, "KeyRing_Guide.md")
    second = gmod.encode_whole_file_v3(b"same", S1, KEYRING, "KeyRing_Guide.md")
    assert drawn == [12, 12]
    assert (_nonce_of(first), _nonce_of(second)) == (bytes([1]) * 12, bytes([2]) * 12)


def test_the_tests_only_encoder_takes_the_nonce_and_is_the_production_encoder_otherwise(gmod, monkeypatch):
    nonce = bytes(range(12))
    given = gmod.encode_whole_file_v3_for_tests_only(b"same", S1, KEYRING, "KeyRing_Guide.md", nonce)
    assert _nonce_of(given) == nonce
    monkeypatch.setattr(gmod.os, "urandom", lambda n: bytes(range(n)))
    assert gmod.encode_whole_file_v3(b"same", S1, KEYRING, "KeyRing_Guide.md") == given
    assert gmod.decode_guide(given, S1, KEYRING) == "same"


@pytest.mark.parametrize("nonce", [bytes(11), bytes(13), b"", None, "twelve bytes", 12],
                         ids=["11 bytes", "13 bytes", "empty", "none", "text", "a number"])
def test_the_tests_only_encoder_refuses_a_nonce_that_is_not_12_bytes(gmod, nonce):
    with pytest.raises(ValueError):
        gmod.encode_whole_file_v3_for_tests_only(b"x", S1, KEYRING, "KeyRing_Guide.md", nonce)


@pytest.mark.parametrize("product,source", [
    (KEYRING, "journey/a\nb.md"), (KEYRING, "journey/a\rb.md"), (KEYRING, "journey/a-->b.md"), (KEYRING, ""),
    ("bad\nslug", "KeyRing_Guide.md"), ("bad\rslug", "KeyRing_Guide.md"), ("", "KeyRing_Guide.md")])
def test_the_tests_only_encoder_refuses_what_the_production_encoder_refuses(gmod, product, source):
    with pytest.raises(ValueError):
        gmod.encode_whole_file_v3(b"x", S1, product, source)
    with pytest.raises(ValueError):
        gmod.encode_whole_file_v3_for_tests_only(b"x", S1, product, source, bytes(12))


def test_nothing_in_the_package_calls_the_tests_only_encoder():
    """Its definition is the one place the name appears as a function. A call, a reference or an import of it anywhere
    else under src/ would put a caller-chosen nonce back in reach of the gateway."""
    found = []
    for path in sorted(PACKAGE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        for node in ast.walk(tree):
            named = (isinstance(node, ast.Name) and node.id == TESTS_ONLY) or (
                isinstance(node, ast.Attribute) and node.attr == TESTS_ONLY) or (
                isinstance(node, ast.alias) and node.name.split(".")[-1] == TESTS_ONLY)
            if named:
                found.append(f"{path.relative_to(PACKAGE)}:{node.lineno}")
    assert found == [], "the tests-only encoder is used in the package: " + ", ".join(found)
