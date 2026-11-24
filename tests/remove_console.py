"""The stand-in for the person at the terminal, for a test that takes a key off the ring as a step.

`keyring remove` asks for the key's name at a real terminal (cfkr_intake.cmd_remove). A test that removes a key only to set up what it
tests stands in for that person with the two seams the add and revoke tests use, `intake._stdin_is_terminal` and
`intake._console_answer`, and only for the length of the remove call, so every other command in the same test is asked as it was.
A test that is about the removal's old behaviour is left out (PINNED_TO_THE_OLD_BEHAVIOUR), so it fails as it should until it is
edited. A removal run in a subprocess has no terminal to stand in for, and no fixture reaches it.

A module takes the stand-in by importing the fixture, which is autouse: `from remove_console import a_person_at_the_terminal_for_remove`.
"""
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_intake as intake  # noqa: E402

# Tests whose assertions say a removal asks for no terminal and no answer. They are not given the stand-in.
PINNED_TO_THE_OLD_BEHAVIOUR = {
    "test_removal_itself_stays_ungated_and_records_the_name",  # test_keyring_gates_harden.py: "it asks for no terminal"
}


@pytest.fixture(autouse=True)
def a_person_at_the_terminal_for_remove(request, monkeypatch):
    if request.node.originalname in PINNED_TO_THE_OLD_BEHAVIOUR:
        return
    real = intake.cmd_remove

    def removing(args):
        with monkeypatch.context() as stand_in:
            stand_in.setattr(intake, "_stdin_is_terminal", lambda: True)
            stand_in.setattr(intake, "_console_answer", lambda prompt: args.name)  # the person types the key's name
            return real(args)

    monkeypatch.setattr(intake, "cmd_remove", removing)
