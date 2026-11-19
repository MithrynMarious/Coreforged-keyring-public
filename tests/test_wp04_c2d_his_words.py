"""WP04 round C2d, item 2: the wordings he changed on his review page are in the product as he wrote them.

Only an obvious typo is fixed: a full stop added to the gate command's line, and the doubled "not" in the folder-name warning.
"""
from __future__ import annotations

from coreforged_mcp import cfmcp_cli as cli
from coreforged_mcp import cfmcp_gate as g
from coreforged_mcp import cfmcp_welcome_page as page


def test_already_given_is_his_words():
    assert g.ALREADY_GIVEN_DRAFT == "You already answered this."


def test_approve_tail_is_his_words():
    assert g.APPROVE_TAIL_DRAFT == 'Reply "yes" to proceed, or tell me what to change first.'


def test_gate_name_the_step_is_his_words_with_the_full_stop():
    assert cli.GATE_NAME_THE_STEP_DRAFT == 'Name which step you would like to answer or "--all" to answer every open question in one sitting.'


def test_sitting_not_a_terminal_is_his_words():
    assert g.SITTING_NOT_A_TERMINAL_DRAFT == ("This step requires you. Open your own terminal or PowerShell and run the same command there. "
                                              "I can guide you to opening a terminal if you need it.")
