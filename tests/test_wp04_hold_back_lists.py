"""WP04 round A8: the typed-reply reader for a yes (the page, the terminal and the app's form) reads as leniently as release 1.5.4 read
it, with one guard: a reply that says "not yet" is never a yes. This file began in round A6 as the pins of two separate negation lists.
The hold-back list and its words are gone, and the count reader keeps its own list. A guard fails if cfmcp_gate.py ever assigns a
module-level name twice again, which is how one list silently replaced the other; it counts plain names only."""
from __future__ import annotations

import ast
import pathlib

import pytest

from coreforged_mcp import cfmcp_gate as g

GATE_SOURCE = pathlib.Path(g.__file__)
YES_NO = (("yes", "Yes"), ("no", "No"))

# The clear yeses of round A6, and the grid Gauge ran against it: 8 yes words, 2 separators and 23 tails. Release 1.5.4 reads every
# one of them as a yes except where the first word is no yes word of its own ("finished").
CLEAR_YESES = ["done, nothing else", "yes, nothing else", "yep, nothing broke", "done, nobody else", "done, without issue",
               "yes, did it", "yes, no problem", "done", "yes, without problems", "ok, without errors", "yes, nothing wrong",
               "yes, without help", "done, without help", "yes, without doubt", "done, weren't hard"]
YES_WORDS = ["yes", "yep", "yeah", "done", "ok", "sure", "confirmed"]
TAILS = ["without help", "without assistance", "without changes", "without doubt", "without question", "without fail",
         "without incident", "without hiccups", "without hassle", "without fuss", "without delay", "without drama",
         "without complaint", "weren't hard", "weren't bad", "weren't difficult", "weren't complicated", "shouldn't matter",
         "shouldn't hurt", "without issue", "without problems", "without errors", "without trouble"]
GRID = [yes + sep + tail for yes in YES_WORDS for sep in (", ", " ") for tail in TAILS]
# Hedges that 1.5.4 read as a yes, and so does this reader: his choice (a) takes them as yes.
REAL_HEDGES = ["done, weren't ready", "yes, hadn't finished", "ok maybe", "yes if", "yes, later", "sure, wait", "ok wait", "done?",
               "yes, no", "done, didn't work", "yes, shouldn't matter", "yes, but"]
# Longer than three words, so 1.5.4 never read them as a yes: they are asked again, as they were.
LONG_ASKED_AGAIN = ["done, but not the checkout page", "yes, except the tag", "done, without the tag", "done, we weren't ready",
                    "yes, shouldn't be a problem", "done, there weren't any errors"]
NEVER_A_YES = ["ok, not yet", "OK, not yet", "ok not yet", "okay, not yet", "sure, not yet", "yes, not yet", "done, not yet",
               "OK, NOT YET", "ok,  not yet.", "ok, not yet!",  # the ten spellings round A6 pinned
               "ok, not_yet", "ok, not-yet", "ok, notyet", "yes, Not Yet.", "1) ok, not yet", "yep, not yet?", "done - not yet"]


@pytest.mark.parametrize("reply", CLEAR_YESES)
def test_a_clear_yes_reads_as_yes_and_is_not_asked_again(reply):
    assert g.read_yes(reply)[0] == "pass", reply


def test_gauges_grid_of_clear_yeses_all_read_as_yes():
    assert len(GRID) == 7 * 2 * 23
    assert [reply for reply in GRID if g.read_yes(reply)[0] != "pass"] == []
    assert g.read_yes("finished, without help")[0] == "unclear"  # "finished" is no yes word of 1.5.4's, so it never was one


@pytest.mark.parametrize("reply", ["yes, without help", "done, without help", "yes, without doubt", "done, weren't hard"])
def test_the_confirm_question_takes_the_clear_yeses_gauge_probed(reply):
    gate = g.Gate(step="confirm", question=True, owner="probe",
                  paths={"default": g.Check(buyer_does="Did you do each one yourself? Type yes or no.",
                                            sources=("elicit", "page", "tty"), stakes="pacing", expects=("yes",))})
    assert g.read_question(gate, reply) == ("pass", "yes"), reply


@pytest.mark.parametrize("reply", REAL_HEDGES)
def test_his_choice_a_real_hedge_reads_as_a_yes_as_release_1_5_4_read_it(reply):
    """INTENT: code does read a hedged yes such as "done, weren't ready" as a yes, as release 1.5.4 did; check expects (round A6) it to
    be asked again, by a hold-back list of negations, hedges and waits; spec says his word of 2026-11-18 on the typed-reply reader,
    "1) a": read them leniently, as 1.5.4 does, with one guard so 'not yet' never counts as yes; a rare hedge like 'done, weren't
    ready' would count as yes."""
    assert g.read_yes(reply)[0] == "pass", reply
    assert g.read_yes(reply)[0] == g._yes_as_released(reply.lower()), reply  # the verdict 1.5.4 gave it


@pytest.mark.parametrize("reply", LONG_ASKED_AGAIN)
def test_a_reply_of_more_than_three_words_is_still_asked_again_as_1_5_4_asked_it(reply):
    assert g.read_yes(reply)[0] == "unclear", reply


@pytest.mark.parametrize("reply", NEVER_A_YES)
def test_not_yet_never_reads_as_a_yes(reply):
    assert g.read_yes(reply)[0] == "unclear", reply  # asked again, never a yes


@pytest.mark.parametrize("reply,verdict", [("not yet", "not_yet"), ("later", "not_yet"), ("wait", "not_yet"), ("no", "refuse"),
                                           ("no, not yet", "refuse"), ("nope", "refuse"), ("sounds good", "unclear"),
                                           ("ok so where is the button?", "unclear"), ("yes.", "pass"), ("1) yes", "pass")])
def test_the_rest_reads_as_1_5_4_read_it(reply, verdict):
    assert g.read_yes(reply)[0] == verdict, reply


@pytest.mark.parametrize("reply", ["yes, nothing else", "done, without issue", "yep, nothing broke"])
def test_a_yes_no_choice_question_reads_the_same_clear_yeses(reply):
    assert g.read_choice(reply, YES_NO) in ("yes", None) and g.read_yes(reply)[0] == "pass"  # never read as the no choice


def test_the_hold_back_list_and_its_words_are_gone_and_one_guard_is_left():
    for gone in ("_held_back", "_HELD_BACK_NEGATIONS", "_HOLD_WORDS", "_HOLD_PHRASES", "_CLEAR_PHRASES", "_without_phrases"):
        assert not hasattr(g, gone), gone
    assert g._says_not_yet("ok, not yet") and g._says_not_yet("NOT-YET") and g._says_not_yet("notyet")
    assert not g._says_not_yet("yes, not now") and not g._says_not_yet("done, yet again")


def test_the_count_reader_keeps_its_list_and_its_behaviour():
    assert g._NEGATIONS == frozenset(
        "no not nope nah never nothing nobody dont didnt doesnt isnt wasnt cant wont havent hasnt arent aint couldnt wouldnt".split())
    assert g.holds_a_negation("I see nothing") and g.holds_a_negation("nobody is here") and g.holds_a_negation("5, I can't")
    assert not g.holds_a_negation("without any") and not g.holds_a_negation("3 users")
    assert g.holds_a_no("5 minutes ago") and g.holds_a_no("step 5") and not g.holds_a_no("5 users")


def plain_names(target):
    """The names an assignment target binds: a plain name, or the plain names of a tuple, list or star. `X[k] = v` and `X.y = v` bind
    none: they change a value that is already there."""
    if isinstance(target, ast.Name):
        yield target.id
    elif isinstance(target, (ast.Tuple, ast.List)):
        for element in target.elts:
            yield from plain_names(element)
    elif isinstance(target, ast.Starred):
        yield from plain_names(target.value)


def module_level_assignments(source: str) -> dict[str, list[int]]:
    seen: dict[str, list[int]] = {}
    for node in ast.parse(source).body:  # only the module's own statements: not a function's or a class's
        targets = []
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets = [node.target]
        for target in targets:
            for name in plain_names(target):
                seen.setdefault(name, []).append(node.lineno)
    return seen


def test_the_guard_sees_a_name_assigned_twice():
    twice = {name: at for name, at in module_level_assignments("A = 1\nB = 2\nA = 3\nC: int = 4\nC = 5\nx, y = 1, 2\nx, z = 3, 4\n").items()
             if len(at) > 1}
    assert twice == {"A": [1, 3], "C": [4, 5], "x": [6, 7]}


def test_the_guard_counts_plain_names_only():
    source = "D = {}\nD['a'] = 1\nD['b'] = 2\nD.y = 3\nE = []\nE[0] = 1\nE.attr = 2\nF.z = 1\nF.z = 2\n"
    assert {name: at for name, at in module_level_assignments(source).items() if len(at) > 1} == {}
    assert module_level_assignments(source) == {"D": [1], "E": [5]}


def test_cfmcp_gate_assigns_no_module_level_name_twice():
    twice = {name: at for name, at in module_level_assignments(GATE_SOURCE.read_text(encoding="utf-8")).items() if len(at) > 1}
    assert twice == {}, twice
