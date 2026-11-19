"""WP04 round C2c, item 1: a name is warned about only when its letters really mix scripts.

Katakana's prolonged sound mark (the long vowel dash in a word like the Japanese for "server") is named for two scripts at once, and a Japanese
folder name that holds it is still one script. Fullwidth and halfwidth letters beside Latin ones are the lookalikes the warning is for.
"""
from __future__ import annotations

from test_wp04_c2c_folder_names import _clean, question  # noqa: F401  (the question reader and the autouse clean-up)


def test_katakana_with_the_prolonged_sound_mark_is_not_warned_about(monkeypatch):
    for site in ("/clients/サーバー/サイト", "/clients/サーバー東京", "/clients/さーばー"):
        assert "Look closely" not in question(monkeypatch, site), site


def test_a_fullwidth_letter_among_latin_ones_is_warned_about_and_named(monkeypatch):
    said = question(monkeypatch, "/clients/ｗebsite")  # the first letter is a fullwidth w
    assert "mixes Latin and Fullwidth letters" in said or "mixes Fullwidth and Latin letters" in said
