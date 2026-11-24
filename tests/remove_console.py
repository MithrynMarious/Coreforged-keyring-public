"""The stand-in for the person at the terminal, for a test that takes a key off the ring as a step.

`keyring remove` asks for the key's name at a real terminal (cfkr_intake.cmd_remove). A test that removes a key only to set up what it
tests stands in for that person with the two seams the add and revoke tests use, `intake._stdin_is_terminal` and
`intake._console_answer`, and only for the length of the remove call, so every other command in the same test is asked as it was.
A test about the removal's own question brings its own console, or none, so it is left out (BRING_THEIR_OWN_CONSOLE).

A removal run in a child of its own gets the same stand-in from `child_code_with_a_person`, a line of Python the child runs before the
gateway's main(). The module's own door, `python -m coreforged_mcp.plugins.keyring.intake`, runs its file afresh as __main__, so no
stand-in reaches a removal made there: with no person at a real terminal it is refused.

A module takes the stand-in by importing the fixture, which is autouse: `from remove_console import a_person_at_the_terminal_for_remove`.
"""
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_intake as intake  # noqa: E402

# Tests about the removal's own question. They bring their own console (at_a_console), or none, so they get no stand-in.
BRING_THEIR_OWN_CONSOLE = {
    "test_removal_needs_a_person_at_a_real_terminal_and_records_the_name",  # test_keyring_gates_harden.py
}


@pytest.fixture(autouse=True)
def a_person_at_the_terminal_for_remove(request, monkeypatch):
    if request.node.originalname in BRING_THEIR_OWN_CONSOLE:
        return
    real = intake.cmd_remove

    def removing(args):
        with monkeypatch.context() as stand_in:
            stand_in.setattr(intake, "_stdin_is_terminal", lambda: True)
            stand_in.setattr(intake, "_console_answer", lambda prompt: args.name)  # the person types the key's name
            return real(args)

    monkeypatch.setattr(intake, "cmd_remove", removing)


def child_code_with_a_person(name: str) -> str:
    """Python for a child's `-c`, to run before the gateway's main(): in that child, a terminal, and a person who types ``name`` when
    asked. The gateway's keyring commands import cfkr_intake by that name (cfmcp_cli._run_intake), so they find these two seams set.
    Run only one command in such a child."""
    return (f"import sys; sys.path.insert(0, {str(PLUGIN)!r}); import cfkr_intake; "
            f"cfkr_intake._stdin_is_terminal = lambda: True; cfkr_intake._console_answer = lambda prompt: {name!r}; ")
