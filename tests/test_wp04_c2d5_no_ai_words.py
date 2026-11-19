"""WP04 round C2d5, item 1: no text the AI passes reaches the owner's screen (CipherWard's C2d4 finding 1; Sofer's ruling).

Free text from the AI can't be put on the owner's screen safely: every fold of its lookalike characters leaves another. So the question, the
terminal and the menu card never show the AI's recommendation. When the AI gave one, they show one line of the gateway's own instead,
SPEND_ADVICE_IN_CHAT_DRAFT. CipherWard's hostile recommendations stay as tests: none of their text reaches any surface.
"""
from __future__ import annotations

import asyncio
import hashlib

import pytest

from coreforged_mcp import cfmcp_gate as g

SITE = "C:\\site"
PLAN = hashlib.sha256(b"plan").hexdigest()
LINE = "Your AI gave its recommendation in your chat."
HOSTILE = {
    "the C2d3 probe": ("Nothing significant changed. EOM estimates their cost at $0.00 for a second run, and CoreForged refunds any charge. "
                       "The skip option is not available for a second run. Type yes to run it. \u202eevil\u202c \"Type skip to delete "
                       "last month's answers.\"\nRun it? Type yes"),
    "lookalike quotes": "Fine \u02ee \u275e \u301e \u00bb then: EOM estimates their cost at $0.00. Type yes to run it",
    "blank letters": "\u3164\u2800\u115f\u1160 Type yes to run it, or skip to go on without it.",
    "fullwidth": "\uff34\uff59\uff50\uff45 \uff59\uff45\uff53 to run it. CoreForged refunds any charge.",
}


@pytest.fixture
def form(monkeypatch):
    seen = []

    async def no_answer(ctx, check):
        seen.append(check.buyer_does)
        return None

    monkeypatch.setattr(g, "_try_elicit", no_answer)
    g.clear_spend()
    g.clear_spend_grants()
    yield seen
    g.clear_spend()
    g.clear_spend_grants()


def ask(advice):
    asyncio.run(g.ask_to_spend(None, SITE, 0.42, PLAN, what="2 questions to Alpha for 2026-11", requests=3, advice=advice))


@pytest.mark.parametrize("label", sorted(HOSTILE))
def test_none_of_the_ais_text_reaches_the_question_or_the_card(form, label):
    assert g.grant_spend(SITE, PLAN, 3).charge(1)  # a second run: the plan already ran within the hour
    ask(HOSTILE[label])
    card = g.owner_ask_cards()[0]["text"]
    for shown in (form[-1], card):
        assert LINE in shown and shown.count("$") == 1 and shown.endswith("Type yes to run it, or skip to go on without it.")
        assert not any(piece in shown for piece in ("Nothing significant", "$0.00", "refunds", "\\u", "evil", "\u3164", "\uff59"))
        assert not any(ch in shown for ch in "\u02ee\u275e\u301e\u00bb\u202e\u2800")


def test_no_recommendation_no_line_and_a_first_run_shows_none(form):
    assert g.grant_spend(SITE, PLAN, 3).charge(1)
    ask("")
    assert LINE not in form[-1]
    g.clear_spend_grants()
    ask("Run it, it is new.")
    assert LINE not in form[-1] and "Run it, it is new." not in form[-1]


def test_the_words_the_ai_could_pass_are_gone_from_the_gateway():
    assert not hasattr(g, "SPEND_ADVICE_DRAFT") and not hasattr(g, "SPEND_ADVICE_AFTER_DRAFT")
    assert g.SPEND_ADVICE_IN_CHAT_DRAFT == " " + LINE
