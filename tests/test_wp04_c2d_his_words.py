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
