"""WP04 round A8b: on a choice question, a reply that ends in "?" or trails a lone "but" reads as release 1.5.4 read it. X-04's rounds
3 and 4 asked those again; round A8b takes that out, as Sofer's reading of "1) a" (read leniently, as 1.5.4 does). The six listed
answers (round A8) stay as they were, a word the reader doesn't know is still asked again, and a consent choice never reads loosely."""
from __future__ import annotations

import pytest

from coreforged_mcp import cfmcp_gate as g
from coreforged_mcp.cfmcp_gate import Check, ExactOnly, Gate

YES_NO = (("yes", "Yes"), ("no", "No"))
YES_NOT_YET = (("yes", "Yes"), ("no", "No, or not yet"))
BROWSER = (("yes", ExactOnly("You may use my browser")), ("no", "I'll do them myself"))


@pytest.mark.parametrize("choices", [YES_NO, YES_NOT_YET], ids=["yes_no", "not_yet"])
@pytest.mark.parametrize("reply", ["yes?", "Yes?", "YES?", "yes ?", "yes?!", "yes, but", "Yes, but.", "YES, BUT", "yes,but"])
def test_a_yes_with_a_question_mark_or_a_trailing_but_reads_yes(reply, choices):
    assert g.read_choice(reply, choices) == "yes", reply


@pytest.mark.parametrize("reply,key", [("yep, go ahead", "yes"), ("yes please", "yes"), ("sure thanks", "yes"),
                                       ("no thanks", "no"), ("nope", "no"), ("1) yes", "yes")])
def test_the_six_accepted_replies_still_read_as_they_did(reply, key):
    assert g.read_choice(reply, YES_NO) == key
    assert g.read_choice(reply.upper(), YES_NO) == key


@pytest.mark.parametrize("reply", ["ok", "yep", "ok maybe", "sounds good", "yes if", "yes, later", "ok, not yet", "done", "done?",
                                   "yes, without help"])
def test_a_word_the_reader_does_not_know_is_still_asked_again(reply):
    assert g.read_choice(reply, YES_NO) is None, reply


def test_not_yet_still_reads_no_on_a_not_yet_choice():
    assert g.read_choice("not yet", YES_NOT_YET) == "no" and g.read_choice("Not yet.", YES_NOT_YET) == "no"


@pytest.mark.parametrize("reply", ["yes?", "yes, but", "yes", "yes please"])
def test_a_consent_choice_never_reads_from_a_loose_reply(reply):
    assert g.read_choice(reply, BROWSER) is None, reply  # it reads only by its number or its exact label
    assert g.read_choice("1", BROWSER) == "yes" and g.read_choice("You may use my browser", BROWSER) == "yes"


def test_the_question_reads_a_yes_with_a_question_mark_or_a_but_through_read_question_too():
    gate = Gate(step="more_info", question=True, owner="digital-analytics", choices=YES_NO,
                paths={"default": Check(buyer_does="Is there anything more?", sources=("elicit", "page", "tty"),
                                        expects=("choice",), remembered=True)})
    assert g.read_question(gate, "yes?") == ("pass", "yes")
    assert g.read_question(gate, "yes, but") == ("pass", "yes")
    assert g.read_question(gate, "ok") == ("unclear", None)
