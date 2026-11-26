"""wb32 (S-34 AC-5): the walk's seed entries come in as one batch of DAM's own proposals.

INTENT: code does have no import of the walk's seed entries, and shows only an AI finding or the owner's relayed words on a card; check expects: nothing pinned; spec says (the story's AC-5, the plan's
section 5 and the friction report's Part 4): the seeds import as the first entries, as one batch of proposals the owner confirms one card at a time through his own channels; the batch is DAM's own, so it
spends none of the AI's five a run, it lapses like any proposal, and a second import adds nothing that is already proposed or sealed; no seed holds personal data; a seed whose rule the sources leave
unclear is plain context, and its card says it changes no number. A test named guard passes before the change too.
"""
import json

import pytest

from dam_fixtures import load_journey, load_server
from test_dam_wb30_round2 import PROPERTY, home, led, ledger_module  # noqa: F401
from test_dam_wb30_round3 import _sealed_lines
from test_dam_wb30_round6 import NO_RULE

RULE_EFFECTS = {"test orders through: 2026-11-24": "DAM will count purchases on or before 2026-11-24 as the owner's tests",
                "exclude host: localhost": "DAM will leave out events from host localhost.", "exclude path: /render": "DAM will leave out events on the page path /render."}


def _by_text(led):
    return {item["text"]: item for item in led.waiting()}


# --- the batch ---

def test_the_import_proposes_the_walks_seeds_as_one_batch_said_by_dam(led):
    result = led.import_seeds(PROPERTY)
    assert len(led.WALK_SEEDS) == 17 and len(result["proposed"]) == 17 and result["skipped"] == []
    held = led.waiting()
    assert len(held) == 17 and {item["said_by"] for item in held} == {"dam"} and not led.confirmed(PROPERTY)  # nothing is applied until the owner says yes
    assert [item["id"] for item in held] == [f"L-{number:04d}" for number in range(1, 18)]


def test_the_batch_is_not_capped_and_spends_none_of_the_ais_five(led):
    led.import_seeds(PROPERTY)
    led.propose_many([{"type": "question", "text": f"Question {n}?"} for n in range(5)], property_id=PROPERTY)  # the AI's five a run still fit beside it
    led.propose_many([{"said_by": "owner", "type": "question", "text": f"Owner question {n}?"} for n in range(10)], property_id=PROPERTY)
    assert len(led.waiting()) == 17 + 5 + 10


def test_the_ai_cannot_claim_to_be_dam(led):
    with pytest.raises(led.LedgerRefused):
        led.propose_many([{"said_by": "dam", "type": "question", "text": "Is this DAM's own?"}], property_id=PROPERTY)
    assert not led.waiting()


def test_each_seed_waits_for_the_owners_yes_on_its_own_card_and_only_his_channels_count(led):
    led.import_seeds(PROPERTY)
    held = _by_text(led)[led.WALK_SEEDS[0]["text"]]
    for source in ("ai", "tool", "mcp", "dam", None):
        assert led.answer(held["id"], "yes", source, held["hash"])["applied"] is False
    assert not led.confirmed(PROPERTY)
    assert led.answer(held["id"], "yes", "tty", held["hash"])["applied"] is True
    (confirmed,) = led.confirmed(PROPERTY)
    assert confirmed["said_by"] == "dam" and confirmed["rule"] == {"kind": "cutoff", "date": "2026-11-24"} and confirmed["form"] == led.FILTER_FORM  # sealed as any proposal is
    assert len(led.waiting()) == 16


def test_the_card_says_the_proposal_is_dams_own_and_quotes_its_list(led):
    led.import_seeds(PROPERTY)
    card = load_journey()._ledger_what(_by_text(led)[led.WALK_SEEDS[2]["text"]]).split("\n")
    assert card[0].endswith("(a proposal from DAM's own list, not an AI finding).") and "What DAM's list says is quoted, each line after a >:" in card
    assert "> exclude host: localhost" in card and "What DAM will do if you say yes: DAM will leave out events from host localhost." in card


def test_a_second_import_adds_nothing_that_is_proposed_or_sealed(led):
    led.import_seeds(PROPERTY)
    before = open(led.path(), "rb").read()
    again = led.import_seeds(PROPERTY)
    assert again["proposed"] == [] and len(again["skipped"]) == 17 and {item["why"] for item in again["skipped"]} == {"already proposed"}
    assert open(led.path(), "rb").read() == before
    held = led.waiting()
    assert led.answer(held[0]["id"], "yes", "tty", held[0]["hash"])["applied"] is True and led.answer(held[1]["id"], "no", "page", held[1]["hash"])["applied"] is True
    for _ in range(2):  # an unanswered proposal lapses two runs on, and a lapse is sealed too
        led.begin_run()
    assert led.waiting() == []
    after = open(led.path(), "rb").read()
    third = led.import_seeds(PROPERTY)
    assert third["proposed"] == [] and len(third["skipped"]) == 17 and {item["why"] for item in third["skipped"]} == {"already sealed"}
    assert open(led.path(), "rb").read() == after


def test_the_batch_lapses_like_any_proposal(led):
    led.import_seeds(PROPERTY)
    count = len(_sealed_lines(led))
    for _ in range(2):
        led.begin_run()
    lapsed = _sealed_lines(led)[count:]
    assert len(lapsed) == 17 and {line["confirmed_by"] for line in lapsed} == {"dam"} and all(line["lapsed"] and line["status"] == "dropped" for line in lapsed)
    assert led.waiting() == [] and not led.confirmed(PROPERTY)


def test_a_seed_the_ai_already_proposed_is_not_proposed_again(led):
    led.propose_many([{"type": "context", "text": led.WALK_SEEDS[1]["text"]}], property_id=PROPERTY)
    result = led.import_seeds(PROPERTY)
    assert len(result["proposed"]) == 16 and [item["why"] for item in result["skipped"]] == ["already proposed"]
    assert sum(1 for item in led.waiting() if item["text"] == led.WALK_SEEDS[1]["text"]) == 1


def test_each_property_has_its_own_batch(led):
    led.import_seeds(PROPERTY)
    other = led.import_seeds("555")
    assert len(other["proposed"]) == 17 and other["skipped"] == []


def test_a_seed_that_cannot_be_taken_stops_the_import_with_nothing_written(led):
    good = {"type": "context", "text": "A fact."}
    with pytest.raises(led.LedgerRefused):
        led.import_seeds(PROPERTY, seeds=[good, {"type": "exclusion", "text": "Bad rule.", "note": "exclude host:"}])
    assert led.waiting() == [] and not open(led.path(), "rb").read() if __import__("os").path.exists(led.path()) else True
    with pytest.raises(led.LedgerRefused):
        led.import_seeds("", seeds=[good])


# --- what the seeds say ---

def test_every_seed_passes_the_shape_checks_an_ai_proposal_passes_and_holds_no_personal_data(led):
    checked = load_server()._ledger_checked([dict(seed) for seed in led.WALK_SEEDS])
    assert len(checked) == len(led.WALK_SEEDS) and not any("said_by" in seed for seed in led.WALK_SEEDS)
    blob = json.dumps(led.WALK_SEEDS).lower()
    assert "@" not in blob and "kenneth" not in blob


def test_a_seed_with_a_clear_rule_is_a_rule_and_one_without_is_plain_context_with_the_no_number_line(led):
    led.import_seeds(PROPERTY)
    held = _by_text(led)
    for seed in led.WALK_SEEDS:
        card = held[seed["text"]]
        if seed.get("note"):
            assert card["effect"].startswith(RULE_EFFECTS[seed["note"]]), (seed["text"], card.get("effect"))
        elif seed["type"] in ("context", "exclusion"):
            assert seed["type"] == "context" and card["effect"] == NO_RULE, seed["text"]  # an unclear rule is plain context, whatever the report called it
        else:
            assert "effect" not in card, seed["text"]
    rules = [seed["note"] for seed in led.WALK_SEEDS if seed.get("note")]
    assert rules == ["test orders through: 2026-11-24", "exclude host: localhost", "exclude path: /render"]
    assert {seed["type"] for seed in led.WALK_SEEDS} == {"context", "exclusion", "change", "decision", "recommendation", "question"}
