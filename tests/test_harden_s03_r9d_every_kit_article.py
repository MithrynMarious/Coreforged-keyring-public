"""The kit refusal's article for every product name (his word, 2026-11-12: "an Engine Optimization Manager kit"):
install-plugin's refusal says "a" or "an" by the sound of the kit's name, for each kit in the gateway's product table.
The articles are chosen here by ear, one per name, so a kit added to the table without one fails until its article is
chosen, rather than taking whatever its first letter suggests."""
from coreforged_mcp import cfmcp_kit_signature as kit
from coreforged_mcp import cfmcp_product_install as products

# Each kit's name as the buyer reads it, with the article its first sound takes.
SAID = {
    "Business Plan Builder": "a",
    "Digital Analytics Manager": "a",
    "Engine Optimization Manager": "an",
    "Financial Foundation": "a",
    "Paid Media Manager": "a",
}


def test_every_kit_in_the_product_table_takes_the_article_its_name_sounds_like():
    kits = [product for product in products.catalog() if not product.bundled]
    assert sorted(product.name for product in kits) == sorted(SAID)
    for product in kits:
        said = kit.install_refusal("'kit.zip'", product.plugin, "altered")
        assert said.startswith(f"Refused 'kit.zip', {SAID[product.name]} {product.name} kit: "), said
