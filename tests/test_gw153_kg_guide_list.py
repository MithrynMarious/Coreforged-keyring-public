"""The KeyRing guide's list of CoreForged products is the Menu's list of the products that use the KeyRing's keys.

guides/keyring/AGENT_INSTRUCTIONS.md ends with a list of the products that go with the KeyRing. The Menu offers every product in the
gateway's product table but the KeyRing (cfmcp_product_install.catalog), each under its name in the table and with a line of its own
(cfmcp_menu.coreforged_products). The guide's list names the ones that use the KeyRing's keys, in the same order, under the same
names and with the same lines, word for word. Business Plan Builder and Financial Foundation read nothing from the KeyRing, so the
list leaves them out. A long entry wraps in the guide as it does in any markdown file, so a wrapped entry's words are joined with
one space before they are compared.

The names and lines are read from the gateway's own table each time and are never copied into this file, so a product that joins the
table, a name that changes or a line that is reworded turns this red until the guide follows.
"""
import re
from pathlib import Path

import cryptography.fernet  # noqa: F401  loaded before anything unloads a gateway's first imports
import mcp.server.fastmcp  # noqa: F401
import pydantic.root_model  # noqa: F401

from coreforged_mcp import cfmcp_menu as menu

GUIDE = Path(__file__).resolve().parents[1] / "guides" / "keyring" / "AGENT_INSTRUCTIONS.md"
HEADING = "## Related CoreForged Products"
ENTRY = re.compile(r"\*\*(?P<name>.+?)\*\*(?: — (?P<line>.+))?")

# The products in the gateway's table, by the plugin name the table gives each, that use no KeyRing keys: the specs of Business Plan
# Builder and Financial Foundation both say nothing in them reads the KeyRing, so the guide's list leaves them out. Every other product
# the Menu offers is in the list, so a product that joins the table turns this red until it is listed in the guide or placed here.
NO_KEYS = ("business-plan", "financial-foundation")

# What the list carried before the product table named the products: the names it gave them, and the old words of the first line.
OLD = ("Digital Analytics Bundle", "SEO Bundle", "Paid Keywords Bundle", "Your analytics keys are managed",
       "now see what they reveal")


def _guide_text() -> str:
    return GUIDE.read_text(encoding="utf-8")


def _guide_list() -> list[tuple[str, str]]:
    """The guide's list as [(name, line)]: each "- **Name** — line" entry under the products heading, down to the next heading or the
    end of the file, with an entry's wrapped rows joined by one space. An entry with no line has "" for it."""
    text = _guide_text()
    assert HEADING in text, f"{GUIDE.name} has no '{HEADING}' section"
    section = re.split(r"^## ", text.split(HEADING, 1)[1], maxsplit=1, flags=re.M)[0]
    entries: list[str] = []
    open_entry = False
    for row in section.splitlines():
        if row.startswith("- "):
            entries.append(row[2:].strip())
            open_entry = True
        elif open_entry and row.startswith("  ") and row.strip():
            entries[-1] += " " + row.strip()
        else:
            open_entry = False
    listed = []
    for entry in entries:
        found = ENTRY.fullmatch(entry)
        assert found, f"an entry in the guide's list is not '**Name** — line': {entry!r}"
        listed.append((found["name"], found["line"] or ""))
    return listed


def _menu_list() -> list[tuple[str, str]]:
    """The products the Menu offers that use the KeyRing's keys as [(name, line)], read from the gateway's table: each product in it
    but the KeyRing and those in NO_KEYS, in its order."""
    return [(product["name"], product["description"]) for product in menu.coreforged_products() if product["id"] not in NO_KEYS]


def test_the_guides_list_is_the_menus_list_of_products_that_use_keys_word_for_word():
    offered = _menu_list()
    assert offered, "the Menu offers no product that uses the KeyRing's keys, so there is nothing to hold the guide's list to"
    assert _guide_list() == offered


def test_the_guide_carries_none_of_the_old_names_or_words():
    text = " ".join(_guide_text().split()).lower()
    assert [old for old in OLD if old.lower() in text] == []
