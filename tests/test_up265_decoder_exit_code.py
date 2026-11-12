"""The decoder run by itself exits 1 when decryption fails (LAUNCHTRAIN-266 S-08, bullet S08d item 9, the second pass).

`python -m coreforged_mcp.cfmcp_guidebook_decode <file> <shard> <product>` and its --auto form wrote a failed decode to
stdout and exited 0, and the module's docstring tells any AI agent to call it: the shape of CipherWard's F-1, at a door the
product owner's ruling didn't name. The orchestrator includes it under the ruling's principle (decode exits non-zero when
decryption fails), reversibly. It now writes what it always wrote, then exits 1 on the signal `coreforged-mcp decode`
uses: the "[DECRYPTION FAILED" mark decode_guide leaves in the text.

Each case starts the decoder as its own process with child_env and a scratch HOME, and reads its output as bytes. The
shards and guides are made up, built as test_s31_h1_refuse_dont_rewrite.py builds them (guide_cli_fixtures.py).
"""
import json
import subprocess
import sys

import pytest

from checkout_fixtures import child_env
from dam_fixtures import load_guidebook_decode
from guide_cli_fixtures import OTHER_SHARD, PRODUCT, SHARD, per_section, put, whole_file

GUIDE = b"# Made-up guide\n\nThe first step.\nThe second step.\n"
SHAPES = ("whole-file envelope", "sections")
CASES = [(shape, locked_for, code) for shape in SHAPES for locked_for, code in ((SHARD, 0), (OTHER_SHARD, 1))]
IDS = [f"{shape}, {'the right shard' if code == 0 else 'locked for another shard'}" for shape, _, code in CASES]


@pytest.fixture
def gmod():
    return load_guidebook_decode("_up265_decoder_exit_code")


def _decoder(home, *args):
    return subprocess.run([sys.executable, "-m", "coreforged_mcp.cfmcp_guidebook_decode", *args],
                          env=child_env(home), capture_output=True, timeout=120)


def _guide(gmod, shape, locked_for) -> bytes:
    if shape == "whole-file envelope":
        return whole_file(gmod, GUIDE, shard=locked_for)
    return per_section(gmod, shard=locked_for)


@pytest.mark.parametrize("shape,locked_for,expected", CASES, ids=IDS)
def test_the_decoder_exits_1_when_its_text_says_decryption_failed(gmod, tmp_path, shape, locked_for, expected):
    home = tmp_path / "home"
    home.mkdir()
    path = tmp_path / "guide.gbk"
    source = put(path, _guide(gmod, shape, locked_for)).decode("utf-8")
    proc = _decoder(home, str(path), SHARD, PRODUCT)
    assert proc.returncode == expected, proc.stderr
    if expected:
        assert proc.stdout == gmod.decode_guide(source, SHARD, PRODUCT).encode("utf-8"), "what it wrote before"
        assert b"[DECRYPTION FAILED" in proc.stdout and b"Check that the Activation code and product slug are correct." in proc.stderr
    else:
        assert b"[DECRYPTION FAILED" not in proc.stdout and b"CIPHERTEXT" not in proc.stdout and proc.stderr == b""
        assert (proc.stdout == GUIDE) if shape == "whole-file envelope" else (b"The locked step, made up." in proc.stdout)


@pytest.mark.parametrize("locked_for,expected", [(SHARD, 0), (OTHER_SHARD, 1)], ids=["the claimed shard", "another shard"])
def test_the_decoder_with_auto_exits_1_when_the_claimed_shard_doesnt_open_the_guide(gmod, tmp_path, locked_for, expected):
    home = tmp_path / "home"
    put(home / ".coreforged" / "identity.json", json.dumps({"products": {PRODUCT: {"shard": SHARD}}}).encode("utf-8"))
    path = tmp_path / "guide.gbk"
    put(path, per_section(gmod, shard=locked_for))
    proc = _decoder(home, str(path), "--auto")
    assert proc.returncode == expected, proc.stderr
    assert (b"[DECRYPTION FAILED" in proc.stdout) == bool(expected)
