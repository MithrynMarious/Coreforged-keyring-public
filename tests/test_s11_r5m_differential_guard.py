"""R5m's differential guard: R5n's corpus grown with container names (auth, credential, credentials, creds, and names
joined from them) and mixed names, each before a chain link of plain letters, dashed letter groups or a passphrase.
Today's scrub is held to every cut either frozen copy makes: R5j's (tests/frozen_scrub_r5j_33f3f00.py) and R5n's
(tests/frozen_scrub_r5n_63da8c6.py, byte for byte the errors module at 63da8c6, which only this test loads). Each
copy's cut count is pinned exactly, so a corpus that shrinks fails; each copy's git blob is pinned, so a swapped copy
fails; and each copy must keep some key today's scrub cuts, so a self-compare fails (PRODUCTHARDEN-285 S-11, round 5m).
"""
from __future__ import annotations

import hashlib
import itertools
import json
from pathlib import Path

from test_s11_r5l_differential_guard import CURRENT, FAKE, FROZEN, HERE, _load
from test_s11_r5n_differential_guard import DASHED, PLAIN, R5J_BLOB
from test_s11_r5n_differential_guard import corpus as r5n_corpus

FROZEN_R5N = HERE / "frozen_scrub_r5n_63da8c6.py"
R5N_BLOB = "200142cbd647b2f4ab8f607b1f6f22a54f9082ef"  # the git blob of src/coreforged_mcp/cfmcp_errors.py at 63da8c6
R5J_CUTS = 1965  # how many lines of this corpus R5j's scrub cuts, exactly
R5N_CUTS = 2789  # how many lines of this corpus R5n's scrub cuts, exactly
PHRASE = "correct_horse" + "_battery"  # a fake passphrase of plain words. pragma: allowlist secret
# Container names, and names joined from them alone, under which R5n spared a chain link of plain words.
CONTAINERS = ["auth", "credential", "credentials", "creds", "auth_credentials", "creds.auth", "Auth"]
# Mixed names: a container word joined with another word.
MIXED = ["auth_token", "authToken", "db_credentials", "aws_creds", "credential_key", "Auth-Password", "creds_secret"]
ENDINGS = [": reason: expired", ": reason: too weak", ": scope: read", ": expired"]
CHAIN_WRAPPERS = [lambda line: line, lambda line: "Error: " + line, lambda line: json.dumps({"detail": line}),
                  lambda line: json.dumps({"message": line})]


def corpus() -> list[tuple[str, str]]:
    """Each line with the fake it holds: R5n's corpus, then every container and mixed name before each kind of link."""
    lines = list(r5n_corpus())
    lines += [(wrap(f"{name}: {value}{ending}"), value)
              for name, value, ending, wrap in itertools.product(CONTAINERS + MIXED, (PLAIN, DASHED, PHRASE), ENDINGS,
                                                                 CHAIN_WRAPPERS)]
    return lines


def _masked(line: str) -> str:
    return (line.replace(FAKE, "<FAKE>").replace(PLAIN, "<PLAIN>").replace(DASHED, "<DASHED>")
            .replace(PHRASE, "<PHRASE>"))


def _held_to(frozen, current, lines: list[tuple[str, str]], who: str, cuts: int) -> None:
    """Today's scrub cuts every key ``frozen`` cuts, ``frozen`` cuts exactly ``cuts`` lines, and it keeps some key
    today's scrub cuts."""
    cut_before = [(line, fake) for line, fake in lines if fake not in frozen.scrub(line)]
    kept_now = [line for line, fake in cut_before if fake in current.scrub(line)]
    cut_only_now = [line for line, fake in lines if fake in frozen.scrub(line) and fake not in current.scrub(line)]
    print(f"GUARD5M {who}: corpus={len(lines)} cuts={len(cut_before)} kept_now={len(kept_now)} "
          f"cut_only_now={len(cut_only_now)}")
    assert len(cut_before) == cuts, f"{who} cuts {len(cut_before)} lines of the corpus, not {cuts}"
    assert cut_only_now, f"the frozen copy cuts every key today's scrub cuts, so it can't be {who}'s"
    shown = "; ".join(_masked(line) for line in kept_now[:15])
    assert not kept_now, f"{len(kept_now)} lines {who} cut keep the key now: {shown}"


def test_today_cuts_every_key_r5j_cut_in_the_grown_corpus():
    _held_to(_load(FROZEN, "frozen_scrub_r5j_for_r5m"), _load(CURRENT, "current_scrub_for_r5m"), corpus(), "R5j",
             R5J_CUTS)


def test_today_cuts_every_key_r5n_cut_in_the_grown_corpus():
    _held_to(_load(FROZEN_R5N, "frozen_scrub_r5n_for_r5m"), _load(CURRENT, "current_scrub_for_r5m_again"), corpus(),
             "R5n", R5N_CUTS)


def _blob(path: Path) -> str:
    data = path.read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def test_the_frozen_copies_are_r5js_and_r5ns_errors_modules():
    assert _blob(FROZEN) == R5J_BLOB
    assert _blob(FROZEN_R5N) == R5N_BLOB
