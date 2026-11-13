"""The claim page couldn't add EOM, because the 1.5.0 gateway's product table didn't know it.

1.5.1's table knows EOM by its licence slug, which the Polar webhook derives from the product's name
("Engine Optimization Manager"), and by the gateway's own slug, which is its bucket folder (coreforgedmcp-eom). EOM docks
through a loadout of its own, and the identity line names EOM and Paid Media.

Tests written first. Against 1.5.0's code, the product, loadout and folder-slug name tests are red. The two licence-slug
name cases pass there already, because the title-cased fallback spells them the same; they guard the table's entries."""
import json
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_identity as identity
from coreforged_mcp import cfmcp_product_install as products


@pytest.mark.parametrize("slug", ["engine-optimization-manager", "coreforgedmcp-eom", "Engine-Optimization-Manager"])
def test_a_licence_for_eom_finds_eom(slug):
    product = products.product_for(slug)
    assert product is not None, slug
    assert (product.plugin, product.loadout, product.bundled, product.principal) == ("eom", "eom", False, "eom")
    assert product.name == "Engine Optimization Manager"


def test_the_catalog_lists_eom_once_after_the_others():
    plugins = [product.plugin for product in products.catalog()]
    assert plugins.count("eom") == 1 and plugins[-3] == "eom"  # the two kits that joined after it follow it


def test_eoms_loadout_docks_the_keyring_and_eom_as_eom():
    loadouts = json.loads(Path(products.__file__).with_name("cfmcp_loadouts.json").read_text(encoding="utf-8"))
    eom = loadouts["loadouts"]["eom"]
    assert (eom["plugins"], eom["caller"]) == (["keyring", "eom"], "eom")


@pytest.mark.parametrize("slug, name", [
    ("engine-optimization-manager", "Engine Optimization Manager"),
    ("coreforgedmcp-eom", "Engine Optimization Manager"),
    ("paid-media-manager", "Paid Media Manager"),
    ("coreforgedmcp-paid-media", "Paid Media Manager"),
])
def test_the_identity_line_names_eom_and_paid_media(slug, name):
    assert identity._friendly_product(slug) == name
