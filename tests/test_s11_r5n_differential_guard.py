"""R5n's differential guard: R5l's corpus grown with every scheme word in "Authorization: <scheme> <key>" and every
ending, and with chain links of plain letters under each credential name. R5j's cut count is pinned exactly, so a
corpus that shrinks fails; the frozen copy's git blob is pinned, so a swapped copy fails; and the copy must keep
some key today's scrub cuts, so a self-compare fails (PRODUCTHARDEN-285 S-11, round 5n).
"""
from __future__ import annotations

import hashlib
import itertools
import json

from test_s11_r5l_differential_guard import AFTER, CURRENT, FAKE, FROZEN, NAMES, WRAPPERS, _load
from test_s11_r5l_differential_guard import corpus as r5l_corpus

R5J_BLOB = "23b1ce19d6bf796007ad9ebcac45f458712bdf6b"  # the git blob of src/coreforged_mcp/cfmcp_errors.py at 33f3f00
R5J_CUTS = 1453  # how many lines of this corpus R5j's scrub cuts, exactly
PLAIN = "quill" + "feather"  # a fake password of plain letters. pragma: allowlist secret
DASHED = "AbCd-" + "EfGh-IjKl-MnOp"  # a fake key of letters in dashed groups. pragma: allowlist secret
SCHEMES = ["Bearer", "Token", "Basic", "Digest", "Negotiate", "NTLM", "ApiKey", "Api-Key", "Key", "JWT", "Bot", "SSWS",
           "Splunk", "Client-ID", "DeepL-Auth-Key"]
REASONS = ["too weak", "expired"]
CHAIN_WRAPPERS = [lambda line: line, lambda line: "Error: " + line, lambda line: json.dumps({"detail": line})]


def corpus() -> list[tuple[str, str]]:
    """Each line with the fake it holds."""
    lines = [(line, FAKE) for line in r5l_corpus()]
    lines += [(wrap(f"Authorization: {scheme} {FAKE}{after}"), FAKE)
              for scheme, after, wrap in itertools.product(SCHEMES, AFTER, WRAPPERS)]
    lines += [(wrap(f"{name}: {value}: reason: {reason}"), value)
              for name, value, reason, wrap in itertools.product(NAMES, (PLAIN, DASHED), REASONS, CHAIN_WRAPPERS)]
    return lines


def _masked(line: str) -> str:
    return line.replace(FAKE, "<FAKE>").replace(PLAIN, "<PLAIN>").replace(DASHED, "<DASHED>")


def test_today_cuts_every_key_r5j_cut_in_the_grown_corpus():
    frozen, current = _load(FROZEN, "frozen_scrub_r5j_for_r5n"), _load(CURRENT, "current_scrub_for_r5n")
    lines = corpus()
    cut_by_r5j = [(line, fake) for line, fake in lines if fake not in frozen.scrub(line)]
    kept_now = [line for line, fake in cut_by_r5j if fake in current.scrub(line)]
    cut_only_now = [line for line, fake in lines if fake in frozen.scrub(line) and fake not in current.scrub(line)]
    print(f"GUARD5N corpus={len(lines)} r5j_cuts={len(cut_by_r5j)} kept_now={len(kept_now)} cut_only_now={len(cut_only_now)}")
    assert len(cut_by_r5j) == R5J_CUTS, f"R5j cuts {len(cut_by_r5j)} lines of the corpus, not {R5J_CUTS}"
    assert cut_only_now, "the frozen copy cuts every key today's scrub cuts, so it can't be R5j's"
    shown = "; ".join(_masked(line) for line in kept_now[:15])
    assert not kept_now, f"{len(kept_now)} lines R5j cut keep the key now: {shown}"


def test_the_frozen_copy_is_r5js_errors_module():
    data = FROZEN.read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() == R5J_BLOB
