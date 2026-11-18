# INTENT: code does say each product's mark on the menu and no colour name, which the table keeps; check expects the menu to say each colour by the table's name; spec says his words, 2026-11-18: "Only one swap on the colors. Businees plan gets the more commanding red/rose and Financial gets greens (money). Agree on removing the color name, carrying the look throuhout the pages amd on your other recommendation"
"""The shared identity of each product: one table that the menu and the progress pages both read."""
import ast
import re

import pytest

from coreforged_mcp import cfmcp_product_identity as table
from coreforged_mcp import cfmcp_welcome_page as page
from coreforged_mcp.cfmcp_product_install import catalog


def luminance(colour):
    channels = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(first, second):
    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_the_table_has_every_product_in_the_product_tables_order_under_its_name():
    assert [(one.plugin, one.name) for one in table.identities()] == [(p.plugin, p.name) for p in catalog()]


def test_no_two_products_share_a_mark_a_colour_name_or_a_shade():
    for field in ("mark", "colour_name", "light", "dark"):
        values = [getattr(one, field) for one in table.identities()]
        assert len(set(values)) == len(values), field


def test_a_mark_is_two_or_three_capital_letters_and_a_shade_is_a_hex_colour():
    for one in table.identities():
        assert re.fullmatch(r"[A-Z]{2,3}", one.mark), one.plugin
        for shade in (one.light, one.dark, one.on_light, one.on_dark):
            assert re.fullmatch(r"#[0-9a-f]{6}", shade), one.plugin


def test_each_shade_reads_as_an_edge_on_its_page_and_each_marks_letters_read_on_their_shade():
    for one in table.identities():
        assert contrast(one.light, "#ffffff") >= 3, f"{one.plugin} on a light page"
        assert contrast(one.dark, "#000000") >= 3, f"{one.plugin} on a dark page"
        assert contrast(one.on_light, one.light) >= 4.5, f"{one.plugin}'s mark on its light shade"
        assert contrast(one.on_dark, one.dark) >= 4.5, f"{one.plugin}'s mark on its dark shade"


def test_the_stylesheet_gives_every_product_both_shades_a_rule_and_the_badge_and_fetches_nothing():
    css = table.css()
    for one in table.identities():
        assert f"--product-{one.plugin}: {one.light};" in css and f"--product-{one.plugin}: {one.dark};" in css
        assert (f'[data-product="{one.plugin}"] {{ --product: var(--product-{one.plugin}); '
                f'--on-product: var(--on-product-{one.plugin}); }}') in css
    assert "prefers-color-scheme: dark" in css and ".product-mark {" in css
    for fetched in ("url(", "@import", "expression(", "<"):
        assert fetched not in css


def test_a_manual_dark_selector_is_added_when_asked_and_refused_when_it_is_not_a_selector():
    assert '[data-theme="dark"] {' in table.css('[data-theme="dark"]')
    assert '[data-theme="dark"]' not in table.css()
    for bad in ("} body { color: red", "a; b", "", "x" * 100):
        with pytest.raises(ValueError):
            table.css(bad)


def test_identity_for_knows_each_plugin_and_nothing_else():
    assert table.identity_for("business-plan").mark == "BPB"
    for other in ("nope", "", None, 5, "../keyring"):
        assert table.identity_for(other) is None


def test_the_module_imports_nothing_from_the_gateway_so_any_page_can_read_it():
    tree = ast.parse(open(table.__file__, encoding="utf-8").read())
    imported = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    imported |= {node.module.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module}
    assert imported <= {"__future__", "re", "dataclasses"}


def test_the_menu_says_each_mark_by_the_tables_letters_and_no_colour_name_which_the_table_keeps():
    for one in table.identities():
        assert page.WORDS[f"mark_{one.plugin}"] == one.mark and f"colour_{one.plugin}" not in page.WORDS
        assert one.colour_name, "the table keeps each colour's name for a place that shows no mark"
