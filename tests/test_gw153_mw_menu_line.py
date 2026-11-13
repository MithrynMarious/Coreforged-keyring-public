"""The Menu's line for Digital Analytics Manager says the buyer's keys are in place and invites them to put the keys to use.

The line used to say "your keys are managed, now see what they reveal". The product list, the Menu and the thank-you all carry the
new line under the product's name and none carries the old words, and the other four products' lines are as they were.

Every home here is a scratch folder, and the Menu's usage file is moved into it.
"""
import cryptography.fernet  # noqa: F401  loaded before anything unloads a gateway's first imports
import mcp.server.fastmcp  # noqa: F401
import pydantic.root_model  # noqa: F401
import pytest

from coreforged_mcp import cfmcp_menu as menu

NEW = "GA4, GTM, Search Console — your keys are in place, let's put them to use"
OLD_WORDS = ("your keys are managed", "now see what they reveal")

# The other products' lines, by the product's plugin name, as they were before the Digital Analytics line was reworded.
OTHERS = {
    "paid-media": "Google Ads search campaigns through your agent",
    "eom": "SEO and AI Search checks",
    "business-plan": "An interview-led business plan for a small business",
    "financial-foundation": "Financial planning for a small business",
}


@pytest.fixture
def usage(monkeypatch, tmp_path):
    monkeypatch.setattr(menu, "COREFORGED_DIR", str(tmp_path / ".coreforged"))
    monkeypatch.setattr(menu, "USAGE_FILE", str(tmp_path / ".coreforged" / "tool_usage.json"))


def _texts():
    return (menu.get_menu("sweep"), menu.thank_you_message())


def _products():
    return {product["id"]: product for product in menu.COREFORGED_PRODUCTS}


def test_the_product_list_carries_the_new_line():
    assert _products()["digital-analytics"]["description"] == NEW


def test_the_menu_and_the_thank_you_show_the_new_line_under_the_products_name(usage):
    name = _products()["digital-analytics"]["name"]
    assert name == "Digital Analytics Manager"
    for text in _texts():
        assert f"  {name} — {NEW}" in text.splitlines(), text


def test_neither_the_menu_nor_the_thank_you_nor_the_list_carries_the_old_words(usage):
    for text in _texts() + (_products()["digital-analytics"]["description"],):
        assert not any(words in text for words in OLD_WORDS), text


def test_the_other_products_lines_are_as_they_were(usage):
    products = _products()
    texts = _texts()  # the Menu is shown once an hour for a tool, so the texts are read once
    for plugin, line in OTHERS.items():
        assert products[plugin]["description"] == line
        for text in texts:
            assert f"  {products[plugin]['name']} — {line}" in text.splitlines(), text
