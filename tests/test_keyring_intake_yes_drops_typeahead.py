"""The KeyRing intake's yes, "Remove ...? [y/N]", drops what was typed before it asks, as the gateway's yes prompts do.

A y typed ahead, for something else, mustn't take the key's line out of the lab's .env file. The intake's _yes drops the
terminal's typed-ahead input first (cfmcp_terminal._dropped_before_asking), and when that can't be done it asks nothing
and takes no yes. Every test runs under a scratch home.
"""
import builtins
import importlib
import sys
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_terminal

_KEYRING_DIR = str(Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring")
if _KEYRING_DIR not in sys.path:
    sys.path.insert(0, _KEYRING_DIR)
anthropic = importlib.import_module("cfkr_anthropic_intake")

QUESTION = "Remove line 2 of .env, which sets ANTHROPIC_API_KEY to the key? [y/N] "


@pytest.fixture
def steps(monkeypatch):
    """What happens at the terminal, in order: "drop" for the typed-ahead input dropped, "ask" for the question."""
    done = []
    monkeypatch.setattr(cfmcp_terminal, "_drop_typeahead", lambda: done.append("drop"))

    def answer(question=""):
        done.append("ask")
        return "y"

    monkeypatch.setattr(builtins, "input", answer)
    return done


def test_the_intakes_yes_drops_what_was_typed_before_it_asks(steps):
    assert anthropic._yes(QUESTION) is True
    assert steps == ["drop", "ask"]


def test_when_the_drop_fails_the_intake_asks_nothing_and_takes_no_yes(monkeypatch, capsys):
    def fails():
        raise OSError("the console's input wasn't dropped")

    monkeypatch.setattr(cfmcp_terminal, "_drop_typeahead", fails)
    monkeypatch.setattr(builtins, "input", lambda *a: pytest.fail("the question was asked though the drop failed"))
    assert anthropic._yes(QUESTION) is False
    assert cfmcp_terminal.NOT_DROPPED.format(kind="OSError") in capsys.readouterr().err


def test_an_answer_typed_for_the_question_still_counts_after_the_drop(steps, monkeypatch):
    monkeypatch.setattr(builtins, "input", lambda question="": steps.append("ask") or "n")
    assert anthropic._yes(QUESTION) is False
    assert steps == ["drop", "ask"]
