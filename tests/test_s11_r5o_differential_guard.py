"""R5o's differential guard: R5m's corpus grown with chain links that a credential's name follows, and with scheme
words under every kind of credential name, single quotes included. Today's scrub is held to R5j's and R5n's frozen
scrubs, each count pinned exactly (PRODUCTHARDEN-285 S-11, round 5o).
"""
from __future__ import annotations

import itertools

from test_s11_r5l_differential_guard import CURRENT, FAKE, FROZEN, HERE, _load
from test_s11_r5m_differential_guard import CHAIN_WRAPPERS, CONTAINERS, MIXED, PHRASE
from test_s11_r5m_differential_guard import corpus as r5m_corpus
from test_s11_r5n_differential_guard import DASHED, PLAIN

FROZEN_R5N = HERE / "frozen_scrub_r5n_63da8c6.py"
R5J_CUTS = 2537  # how many lines of this corpus R5j's scrub cuts, exactly
R5N_CUTS = 3205  # how many lines of this corpus R5n's scrub cuts, exactly
CREDENTIAL_ENDINGS = [": token: expired", ": password: " + FAKE, ": secret_key: missing", ": api_key: rotated"]
SCHEME_NAMES = ["X-Api-Key", "api_key", "password", "token", "client_secret"]
SCHEMES = ["Splunk", "Client-ID", "DeepL-Auth-Key", "Token", "Basic"]


def corpus() -> list[tuple[str, str]]:
    """Each line with the fake it holds."""
    lines = r5m_corpus()
    lines += [(wrap(f"{name}: {value}{ending}"), value)
              for name, value, ending, wrap in itertools.product(CONTAINERS + MIXED, (PLAIN, DASHED, PHRASE),
                                                                 CREDENTIAL_ENDINGS, CHAIN_WRAPPERS)]
    lines += [(wrap(f"{name}: {scheme} {FAKE}{ending}"), FAKE)
              for name, scheme, ending, wrap in itertools.product(SCHEME_NAMES, SCHEMES, ("", ": expired"), CHAIN_WRAPPERS)]
    lines += [(wrap(f"Authorization: {scheme} '{FAKE}'{ending}"), FAKE)
              for scheme, ending, wrap in itertools.product(("Token", "Basic", "Splunk"), ("", ": expired"), CHAIN_WRAPPERS)]
    return lines


def _masked(line: str) -> str:
    return line.replace(FAKE, "<FAKE>").replace(PLAIN, "<PLAIN>").replace(DASHED, "<DASHED>").replace(PHRASE, "<PHRASE>")


def _held(frozen_path, name: str, cuts: int) -> None:
    frozen, current = _load(frozen_path, f"frozen_{name}_for_r5o"), _load(CURRENT, f"current_for_r5o_{name}")
    lines = corpus()
    cut_then = [(line, fake) for line, fake in lines if fake not in frozen.scrub(line)]
    kept_now = [line for line, fake in cut_then if fake in current.scrub(line)]
    print(f"GUARD5O {name} corpus={len(lines)} cuts={len(cut_then)} kept_now={len(kept_now)}")
    shown = "; ".join(_masked(line) for line in kept_now[:12])
    assert not kept_now, f"{len(kept_now)} lines {name} cut keep the key now: {shown}"
    assert len(cut_then) == cuts, f"{name} cuts {len(cut_then)} lines of the corpus, not {cuts}"


def test_today_cuts_every_key_r5j_cut():
    _held(FROZEN, "R5j", R5J_CUTS)


def test_today_cuts_every_key_r5n_cut():
    _held(FROZEN_R5N, "R5n", R5N_CUTS)
