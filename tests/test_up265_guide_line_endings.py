"""A decrypted guide keeps its own line endings (LAUNCHTRAIN-266 S-08, bullet S08d item 3).

The kit's GUIDE.md is packed from a Windows checkout, so its lines end in CRLF, and claim's in-place write was a text-mode
write: on Windows it turned each LF into CR LF, so every CRLF came out CR CR LF (S08k measured a 23845-byte guide coming
out at 24439 bytes) and a viewer can show a blank line between every line; an LF guide came out CRLF. The one
writer that translated was _atomic_write_text, which claim's in-place decrypt, decode's folder decrypt and claim's
guidebook pass (~/.coreforged/guides/) all write through. It now writes the text's own newlines (newline=""). A zip
entry and a single file decoded to stdout were written as bytes already; they are checked here too.

The guides are a CRLF and an LF cleartext in the whole-file envelope the download writes, and an LF guide with an
encrypted section. On a platform whose text mode doesn't translate (Linux, macOS) these tests pass with or without the
fix; on Windows the in-place ones fail without it. Each runs main() under the test's scratch HOME (guide_cli_fixtures.py).
"""
import zipfile

import pytest

from guide_cli_fixtures import PRODUCT, SECTIONED, SHARD, load_gateway, per_section, put, run, whole_file

LINES = ["# Made-up guide — step by step", "", "Step one.", "Step two, the last."]
ENDINGS = {"CRLF": b"\r\n", "LF": b"\n"}
NAMED = ("--shard", SHARD, "--product", PRODUCT)


def _cleartext(ending: str) -> bytes:
    return "".join(line + ENDINGS[ending].decode("ascii") for line in LINES).encode("utf-8")


@pytest.fixture
def gateway(monkeypatch):
    return load_gateway(monkeypatch)


@pytest.mark.parametrize("ending", ENDINGS)
def test_claim_writes_the_guide_it_decrypts_in_place_with_its_own_line_endings(
        gateway, monkeypatch, capsys, tmp_path, ending):
    kit = tmp_path / "CF_KeyRing_V_1_4_0"
    put(kit / "GUIDE.md", whole_file(gateway.decode, _cleartext(ending)))
    code, out, err = run(gateway, monkeypatch, capsys, "claim", SHARD, cwd=kit)
    assert code == 0 and "Decrypted 1 file(s)" in out, err
    assert (kit / "GUIDE.md").read_bytes() == _cleartext(ending)


@pytest.mark.parametrize("ending", ENDINGS)
def test_decode_of_a_folder_writes_its_guide_with_its_own_line_endings(gateway, monkeypatch, capsys, tmp_path, ending):
    folder = tmp_path / "unzipped"
    put(folder / "GUIDE.md", whole_file(gateway.decode, _cleartext(ending)))
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(folder), *NAMED)
    assert code == 0 and "GUIDE.md: decoded" in out, err
    assert (folder / "GUIDE.md").read_bytes() == _cleartext(ending)


@pytest.mark.parametrize("ending", ENDINGS)
def test_a_guidebook_claim_decodes_in_the_guides_folder_keeps_its_line_endings(
        gateway, monkeypatch, capsys, tmp_path, ending):
    guides = gateway.home / ".coreforged" / "guides"
    put(guides / "keyring.gbk", whole_file(gateway.decode, _cleartext(ending), filename="keyring.gbk"))
    empty = tmp_path / "somewhere"
    empty.mkdir()
    code, out, err = run(gateway, monkeypatch, capsys, "claim", SHARD, "--path", str(empty))
    assert code == 0 and "keyring.gbk -> keyring.md" in out, err
    assert (guides / "keyring.md").read_bytes() == _cleartext(ending)


@pytest.mark.parametrize("command", ["claim", "decode"])
def test_a_guide_with_an_encrypted_section_comes_out_as_it_went_in_apart_from_the_decryption(
        gateway, monkeypatch, capsys, tmp_path, command):
    folder = tmp_path / "unzipped"
    put(folder / "GUIDE.md", per_section(gateway.decode))
    args = ("claim", SHARD, "--path", str(folder)) if command == "claim" else ("decode", str(folder), *NAMED)
    code, _, err = run(gateway, monkeypatch, capsys, *args)
    assert code == 0, err
    assert (folder / "GUIDE.md").read_bytes() == SECTIONED.encode("utf-8")


# --- the two routes that wrote bytes already ----------------------------------------------------------------------

@pytest.mark.parametrize("ending", ENDINGS)
def test_decode_of_a_zip_keeps_the_entrys_line_endings(gateway, monkeypatch, capsys, tmp_path, ending):
    archive = tmp_path / "product.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("GUIDE.md", whole_file(gateway.decode, _cleartext(ending)))
    code, _, err = run(gateway, monkeypatch, capsys, "decode", str(archive), *NAMED)
    assert code == 0, err
    with zipfile.ZipFile(archive) as z:
        assert z.read("GUIDE.md") == _cleartext(ending)


@pytest.mark.parametrize("ending", ENDINGS)
def test_decode_of_one_file_writes_its_own_line_endings_to_stdout(gateway, monkeypatch, capsys, tmp_path, ending):
    path = tmp_path / "guide.gbk"
    put(path, whole_file(gateway.decode, _cleartext(ending)))
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(path), *NAMED)
    assert code == 0, err
    assert out.encode("utf-8") == _cleartext(ending)
