"""The kit refusal's article (the Magistrate, 2026-11-12): "an" before a vowel sound, so install-plugin's refusal reads
"an Engine Optimization Manager kit" where it read "a Engine Optimization Manager kit", and every other product keeps
"a"."""
import pytest

from coreforged_mcp import cfmcp_kit_signature as kit


@pytest.mark.parametrize("plugin, said", [
    ("eom", "an Engine Optimization Manager kit"),
    ("digital-analytics", "a Digital Analytics Manager kit"),
    ("paid-media", "a Paid Media Manager kit"),
    ("business-plan", "a Business Plan Builder kit"),
    ("financial-foundation", "a Financial Foundation kit"),
])
def test_the_install_refusal_takes_an_before_a_vowel_sound(plugin, said):
    assert kit.install_refusal("'kit.zip'", plugin, "altered").startswith(f"Refused 'kit.zip', {said}: ")
