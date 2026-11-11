"""The Menu's list of more CoreForged products reads the product table, and EOM is named in the gateway's name tables.

The list was written by hand. It offered a "SEO Bundle" that is no product, called Paid Media "Coming soon" after it shipped,
and left out EOM, Business Plan Builder and Financial Foundation. It is now the product table's products but the KeyRing, in
the table's order (cfmcp_product_install.catalog), each with its name from the table and a line of its own, and a product
that joins the table is offered with no change to the Menu. EOM joins the names that the CLI's page and the gateway's page
give the products. It stays out of the table of products that reach Google only through the KeyRing: a copy of one of those
that does not require the KeyRing is called out of date, and nothing says that of EOM's.

Every home here is a scratch folder, and the Menu's usage file is moved into it.
"""
import cryptography.fernet  # noqa: F401  loaded before anything unloads a gateway's first imports
import mcp.server.fastmcp  # noqa: F401
import pydantic.root_model  # noqa: F401
import pytest

from coreforged_mcp import cfmcp_menu as menu
from coreforged_mcp import cfmcp_product_install as table

# The lines the Menu shows, in the table's order: the product's name from the table, then its line.
LINES = [
    "  Digital Analytics Manager — GA4, GTM, Search Console — your keys are managed, now see what they reveal",
    "  Paid Media Manager — Google Ads search campaigns through your agent",
    "  Engine Optimization Manager — SEO and AI Search checks",
    "  Business Plan Builder — An interview-led business plan for a small business",
    "  Financial Foundation — Financial planning for a small business",
]


@pytest.fixture
def usage(monkeypatch, tmp_path):
    monkeypatch.setattr(menu, "COREFORGED_DIR", str(tmp_path / ".coreforged"))
    monkeypatch.setattr(menu, "USAGE_FILE", str(tmp_path / ".coreforged" / "tool_usage.json"))


def _offered():
    return [product for product in table.catalog() if not product.bundled]


def _texts():
    return (menu.get_menu("sweep"), menu.thank_you_message())


def test_the_list_is_the_tables_products_but_the_keyring_in_the_tables_order():
    assert [p["id"] for p in menu.COREFORGED_PRODUCTS] == [p.plugin for p in _offered()]
    assert [p["name"] for p in menu.COREFORGED_PRODUCTS] == [p.name for p in _offered()]
    assert [p["id"] for p in menu.COREFORGED_PRODUCTS] == ["digital-analytics", "paid-media", "eom", "business-plan",
                                                           "financial-foundation"]


def test_the_menu_and_the_thank_you_show_each_products_line_in_that_order(usage):
    for text in _texts():
        lines = text.splitlines()
        assert all(line in lines for line in LINES), text
        places = [lines.index(line) for line in LINES]
        assert places == sorted(places)


def test_no_seo_bundle_and_no_coming_soon(usage):
    for text in _texts():
        assert "SEO Bundle" not in text and "Coming soon" not in text
    assert "seo-bundle" not in [p["id"] for p in menu.COREFORGED_PRODUCTS]


def test_a_product_that_joins_the_table_is_offered_with_no_change_to_the_menu(usage, monkeypatch):
    monkeypatch.setitem(table._PRODUCTS, "brand-new-kit", table.Product("brand-new", "brand-new", "Brand New Kit", False, "bnk"))
    for text in _texts():
        assert "  Brand New Kit" in text.splitlines()
    assert menu.COREFORGED_PRODUCTS[-1]["id"] == "brand-new"


def test_eom_is_named_in_the_clis_and_the_gateways_tables_which_stay_equal():
    from coreforged_mcp import cfmcp_cli as cli
    from coreforged_mcp import cfmcp_gateway as gateway
    assert cli._PRODUCT_NAMES["eom"] == gateway._DISPLAY_NAMES["eom"] == "Engine Optimization Manager"
    assert cli._PRODUCT_NAMES == gateway._DISPLAY_NAMES


def test_the_keyring_route_table_still_holds_only_dam_and_paid_media():
    """Unchanged: a copy of a product in this table that does not require the KeyRing is called out of date."""
    from coreforged_mcp import cfmcp_gateway as gateway
    assert sorted(gateway._KEYRING_PRODUCTS) == ["digital-analytics", "paid-media"]


def test_digital_analytics_line_is_as_it_was(usage):
    for text in _texts():
        assert "GA4, GTM, Search Console — your keys are managed, now see what they reveal" in text
        assert f"  Browse all: {menu.PRODUCTS_URL}" in text.splitlines()
