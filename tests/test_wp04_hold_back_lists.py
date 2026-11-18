"""WP04 round A6: each reader of a typed reply has its own list of negations. The hold-back reader (a yes that holds a no is asked
again) and the count reader (a number beside a no is no count) share a name no longer, so a clear yes such as "done, nothing else" is
not asked again, a real hold-back still is, and the count reader reads as it did. A guard fails if cfmcp_gate.py ever assigns a
module-level name twice again, which is how one list silently replaced the other."""
from __future__ import annotations

import ast
import pathlib

import pytest

from coreforged_mcp import cfmcp_gate as g

GATE_SOURCE = pathlib.Path(g.__file__)
YES_NO = (("yes", "Yes"), ("no", "No"))

CLEAR_YESES = ["done, nothing else", "yes, nothing else", "yep, nothing broke", "done, nobody else", "done, without issue",
               "yes, did it", "yes, no problem", "done", "yes, without problems", "ok, without errors", "yes, nothing wrong"]
HOLD_BACKS = ["done, but not the checkout page", "yes, except the tag", "done, without the tag", "ok, not yet", "yes, later",
              "ok maybe", "yes if", "done, didn't work", "yes, no", "done?", "yes, nothing else?", "yes, shouldn't matter",
              "done, we weren't ready", "yes, hadn't finished", "done, but nothing else"]
NEVER_A_YES = ["ok, not yet", "OK, not yet", "ok not yet", "okay, not yet", "sure, not yet", "yes, not yet", "done, not yet",
               "OK, NOT YET", "ok,  not yet.", "ok, not yet!"]


@pytest.mark.parametrize("reply", CLEAR_YESES)
def test_a_clear_yes_reads_as_yes_and_is_not_asked_again(reply):
    assert g.read_yes(reply)[0] == "pass", reply


@pytest.mark.parametrize("reply", HOLD_BACKS)
def test_a_real_hold_back_still_reads_unclear(reply):
    assert g.read_yes(reply)[0] == "unclear", reply


@pytest.mark.parametrize("reply", NEVER_A_YES)
def test_not_yet_after_an_ok_never_reads_as_a_yes(reply):
    assert g.read_yes(reply)[0] != "pass", reply  # unclear or not_yet, never a yes


@pytest.mark.parametrize("reply", ["yes, nothing else", "done, without issue", "yep, nothing broke"])
def test_a_yes_no_choice_question_reads_the_same_clear_yeses(reply):
    assert g.read_choice(reply, YES_NO) in ("yes", None) and g.read_yes(reply)[0] == "pass"  # never read as the no choice


def test_each_reader_has_its_own_list_under_its_own_name():
    held, count = g._HELD_BACK_NEGATIONS, g._NEGATIONS
    assert held is not count
    assert {"without", "shouldnt", "werent", "hadnt"} <= held and not {"nothing", "nobody"} & held
    assert {"nothing", "nobody"} <= count and "without" not in count


def test_the_count_reader_keeps_its_list_and_its_behaviour():
    assert g._NEGATIONS == frozenset(
        "no not nope nah never nothing nobody dont didnt doesnt isnt wasnt cant wont havent hasnt arent aint couldnt wouldnt".split())
    assert g.holds_a_negation("I see nothing") and g.holds_a_negation("nobody is here") and g.holds_a_negation("5, I can't")
    assert not g.holds_a_negation("without any") and not g.holds_a_negation("3 users")
    assert g.holds_a_no("5 minutes ago") and g.holds_a_no("step 5") and not g.holds_a_no("5 users")


def module_level_assignments(source: str) -> dict[str, list[int]]:
    seen: dict[str, list[int]] = {}
    for node in ast.parse(source).body:  # only the module's own statements: not a function's or a class's
        targets = []
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets = [node.target]
        for target in targets:
            for sub in ast.walk(target):
                if isinstance(sub, ast.Name):
                    seen.setdefault(sub.id, []).append(node.lineno)
    return seen


def test_the_guard_sees_a_name_assigned_twice():
    twice = {name: at for name, at in module_level_assignments("A = 1\nB = 2\nA = 3\nC: int = 4\nC = 5\n").items() if len(at) > 1}
    assert twice == {"A": [1, 3], "C": [4, 5]}


def test_cfmcp_gate_assigns_no_module_level_name_twice():
    twice = {name: at for name, at in module_level_assignments(GATE_SOURCE.read_text(encoding="utf-8")).items() if len(at) > 1}
    assert twice == {}, twice
