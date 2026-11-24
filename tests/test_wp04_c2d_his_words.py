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


def test_spend_scripts_is_his_words_without_the_doubled_not():
    assert g.SPEND_SCRIPTS_DRAFT == (' The folder name {name} mixes {scripts} letters which can look like the same folder while not being the same. '
                                     '(example: a folder named "b1essed" and one named "blessed" can look similar in some fonts but are treated as '
                                     'separate entities).')
    said = g._folder_notes("/clients/one/websit\u0435")  # a Cyrillic e in a Latin name
    assert said.startswith(" The folder name websit") and "mixes Latin and Cyrillic letters which can look like the same folder" in said


def test_standing_elsewhere_is_his_words():
    assert page.STANDING_ELSEWHERE_DRAFT == ("Turning this on lets your AI use your keys, so it is done at your terminal or on a menu CoreForged opened in "
                                             "your own browser. This page is independent of this session for security reasons.")
