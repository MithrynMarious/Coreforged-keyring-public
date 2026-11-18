"""The look of each CoreForged product: its name, the name of its colour, its shades for a light page and a dark one, and its
mark. The CoreForged menu reads it, and so do the progress pages, so a product looks the same wherever the buyer meets it.

Everything here is a draft of the look, until the product owner approves it. Colour is never the only cue: a product is
always named beside its colour's name, and its mark is letters.

A page uses it in two steps. It serves css() with its own stylesheet, and it puts a product's plugin name on an element as
data-product="<plugin>". That gives the element --product, the product's shade for the page's theme, and --on-product, the
colour for letters on it. The mark is then <span class="product-mark" data-product="<plugin>" aria-hidden="true">DAM</span>
beside the product's name, and a page may style anything else with var(--product).

The names are the product table's (cfmcp_product_install.catalog), and a test keeps the two equal. This module imports nothing
from the gateway, so a progress page and the menu can both read it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = ["MARK_CSS", "PRODUCT_IDENTITIES_DRAFT", "ProductIdentity", "css", "identities", "identity_for"]


@dataclass(frozen=True)
class ProductIdentity:
    plugin: str  # the plugin's name, which a page carries as data-product
    name: str  # the product's name for the buyer, as the product table has it
    mark: str  # the letters of the badge: two or three capitals
    colour_name: str  # said in words beside the product's name
    light: str  # the shade on a light page: 3:1 or better against white, so it reads as an edge
    dark: str  # the shade on a dark page: 3:1 or better against black
    on_light: str  # the colour of the mark's letters on the light shade: 4.5:1 or better
    on_dark: str  # the colour of the mark's letters on the dark shade: 4.5:1 or better


# In the product table's order, the KeyRing first. Draft, for the product owner's look.
PRODUCT_IDENTITIES_DRAFT: tuple[ProductIdentity, ...] = (
    ProductIdentity("keyring", "CoreforgedMCP KeyRing", "KR", "teal", "#0f766e", "#2dd4bf", "#ffffff", "#000000"),
    ProductIdentity("digital-analytics", "Digital Analytics Manager", "DAM", "amber", "#b45309", "#fbbf24", "#ffffff",
                    "#000000"),
    ProductIdentity("paid-media", "Paid Media Manager", "PMM", "blue", "#1d4ed8", "#60a5fa", "#ffffff", "#000000"),
    ProductIdentity("eom", "Engine Optimization Manager", "EOM", "purple", "#7e22ce", "#c084fc", "#ffffff", "#000000"),
    ProductIdentity("business-plan", "Business Plan Builder", "BPB", "green", "#15803d", "#4ade80", "#ffffff", "#000000"),
    ProductIdentity("financial-foundation", "Financial Foundation", "FF", "rose", "#be123c", "#fb7185", "#ffffff",
                    "#000000"),
)

_BY_PLUGIN = {identity.plugin: identity for identity in PRODUCT_IDENTITIES_DRAFT}
_SELECTOR = re.compile(r"[A-Za-z0-9_\-\[\]=\"'.# :>]{1,80}")

# The badge: the mark's letters in --on-product on a block of --product. Layout only; a page adds nothing to it.
MARK_CSS = (
    ".product-mark {\n"
    "  display: inline-flex;\n"
    "  align-items: center;\n"
    "  justify-content: center;\n"
    "  min-width: 2.25rem;\n"
    "  padding: 0.1rem 0.4rem;\n"
    "  border-radius: 0.35rem;\n"
    "  background: var(--product, GrayText);\n"
    "  color: var(--on-product, Canvas);\n"
    "  font: 700 0.75rem/1.3 ui-sans-serif, system-ui, sans-serif;\n"
    "  letter-spacing: 0.04em;\n"
    "}\n"
)


def identities() -> tuple[ProductIdentity, ...]:
    """Every product's identity, in the product table's order."""
    return PRODUCT_IDENTITIES_DRAFT


def identity_for(plugin: object) -> ProductIdentity | None:
    """The identity of the product whose plugin is ``plugin``, or None for a name that isn't a product's."""
    return _BY_PLUGIN.get(plugin) if isinstance(plugin, str) else None


def css(dark_selector: str | None = None) -> str:
    """The stylesheet text that gives a page every product's shades: the light shades, the dark ones under
    prefers-color-scheme, one data-product rule for each product, and the mark's badge. ``dark_selector``, such as
    [data-theme="dark"], adds the dark shades under that selector too, for a page that lets the buyer choose. It holds no
    address and imports nothing."""
    if dark_selector is not None and not _SELECTOR.fullmatch(dark_selector):
        raise ValueError("dark_selector is a CSS selector")
    light = "".join(f"  --product-{i.plugin}: {i.light};\n  --on-product-{i.plugin}: {i.on_light};\n" for i in identities())
    dark = "".join(f"  --product-{i.plugin}: {i.dark};\n  --on-product-{i.plugin}: {i.on_dark};\n" for i in identities())
    indented = "".join("  " + line + "\n" for line in dark.splitlines())
    text = f":root {{\n{light}}}\n@media (prefers-color-scheme: dark) {{\n  :root {{\n{indented}  }}\n}}\n"
    if dark_selector:
        text += f"{dark_selector} {{\n{dark}}}\n"
    for i in identities():
        text += (f'[data-product="{i.plugin}"] {{ --product: var(--product-{i.plugin}); '
                 f'--on-product: var(--on-product-{i.plugin}); }}\n')
    return text + MARK_CSS
