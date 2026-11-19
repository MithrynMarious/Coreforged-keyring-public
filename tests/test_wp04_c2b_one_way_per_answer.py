"""WP04 round C2b, item 4: one way per answer.

already_answered counts a recorded pass only from a source the step's own way lists: the way the journey picks (resolve_gate_path),
never any way of the gate. So a pass the chat gave to a way marked pacing is not an answer to a consequential way of the same gate.
The other choice, validate_gates refusing a gate whose ways mix stakes, would stop a kit already out from loading; this one holds
each way to its own source and leaves such a kit working.
"""
from __future__ import annotations

from coreforged_mcp import cfmcp_buyer
from coreforged_mcp import cfmcp_gate as g


def gate() -> g.Gate:
    return g.Gate(step="s", paths={
        "easy": g.Check(buyer_does="Is this fine?", sources=("elicit", "page"), expects=("yes",), stakes="pacing"),
        "spend": g.Check(buyer_does="Spend it?", sources=("elicit", "page", "tty"), expects=("yes",), stakes="consequential",
                         verb="spends")})


def state(source: str, active: str | None = None) -> dict:
    out = {"gate_verdicts": {"s": {"verdict": "pass", "source": source}}}
    if active:
        out["active_paths"] = [active]
    return out


def test_the_chat_is_on_and_the_old_reading_would_have_counted_it_for_the_spend():
    assert "chat" in cfmcp_buyer.BUYER_SOURCES
    assert any(g.way_lists(check, "chat") for check in gate().paths.values()), "the pacing way takes the chat, so `any` said yes"
    assert g.way_lists(gate().paths["spend"], "chat") is False


def test_a_chat_pass_answers_the_pacing_way_and_not_the_consequential_one():
    assert g.already_answered(gate(), state("chat", "easy"))["source"] == "chat"
    assert g.already_answered(gate(), state("chat", "spend")) is None


def test_a_terminal_pass_answers_the_way_that_lists_the_terminal_and_not_the_one_that_doesnt():
    assert g.already_answered(gate(), state("tty", "spend"))["source"] == "tty"
    assert g.already_answered(gate(), state("tty", "easy")) is None


def test_a_page_pass_answers_either_way():
    for way in ("easy", "spend"):
        assert g.already_answered(gate(), state("page", way))["already_given"] is True, way


def test_with_no_way_picked_a_pass_counts_only_from_a_source_every_way_lists():
    assert g.already_answered(gate(), state("page"))["source"] == "page"
    assert g.already_answered(gate(), state("chat")) is None
    assert g.already_answered(gate(), state("tty")) is None


def test_a_gate_that_mixes_stakes_across_its_ways_still_loads():
    g.validate_gates({"s": gate()})  # it loads, so the kits already out keep working; it raises GateError if refused
    assert {check.stakes for check in gate().paths.values()} == {"pacing", "consequential"}
