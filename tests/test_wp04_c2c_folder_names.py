"""WP04 round C2c, item 1: the owner reads a site's folder as it is, not as it is dressed.

The spend question shows the folder. A right-to-left override, a zero-width space, a newline or an escape inside a name can make two folders
read alike or hide a line; each is written out as a visible code (\\u202e, \\u200b, \\u000a). A name whose letters mix scripts (a Cyrillic
"e" in a Latin name) gets a warning that names the scripts.
"""
from __future__ import annotations

import asyncio
import hashlib
import os

import pytest

from coreforged_mcp import cfmcp_gate as g

PLAN = hashlib.sha256(b"plan").hexdigest()


@pytest.fixture(autouse=True)
def _clean():
    g.clear_spend()
    yield
    g.clear_spend()


def question(monkeypatch, site, **more):
    asked = []

    async def form(ctx, check):
        asked.append(check.buyer_does)
        return None

    monkeypatch.setattr(g, "_try_elicit", form)
    asyncio.run(g.ask_to_spend(None, site, 2.0, PLAN, **more))
    g.clear_spend()
    return asked[-1]


def test_a_right_to_left_override_is_written_out(monkeypatch):
    said = question(monkeypatch, "/clients/one/‮bus/website")
    assert "\\u202e" in said and "‮" not in said


def test_a_zero_width_space_is_written_out(monkeypatch):
    said = question(monkeypatch, "/clients/one/web​site")
    assert "web\\u200bsite" in said and "​" not in said


def test_a_newline_and_an_escape_are_written_out(monkeypatch):
    said = question(monkeypatch, "/clients/one\nTwo/\x1b[31mwebsite")  # Windows can't hold a newline in a name; the engine is given the string
    assert "one\\u000aTwo" in said and "\\u001b[31mwebsite" in said
    assert "\n" not in said.split("Type yes or no.")[0].split("site at ")[1].split(". EOM")[0]


def test_a_format_character_outside_the_basic_plane_is_written_out(monkeypatch):
    said = question(monkeypatch, "/clients/one/web\U000e0001site")  # a language tag
    assert "web\\U000e0001site" in said


def test_under_the_home_folder_the_short_form_is_escaped_too(monkeypatch, tmp_path):
    for key in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(key, str(tmp_path))
    said = question(monkeypatch, str(tmp_path / "one" / "‮website"))
    assert os.path.join("~", "one", "\\u202ewebsite") in said and "‮" not in said


def test_a_latin_name_with_a_cyrillic_letter_is_warned_about_and_the_scripts_are_named(monkeypatch):
    said = question(monkeypatch, "/clients/one/websitе")  # the last letter is Cyrillic, not Latin
    assert "The folder name websitе mixes Latin and Cyrillic letters which can look like the same folder while not being the same." in said


def test_a_warning_writes_out_what_it_names(monkeypatch):
    said = question(monkeypatch, "/clients/one/websitе​")
    assert "The folder name websitе\\u200b mixes Latin and Cyrillic letters" in said


def test_names_in_one_script_are_not_warned_about(monkeypatch):
    for site in ("/clients/one/website-2", "/clients/Проекты/сайт",  # all Cyrillic
                 "/clients/Café/über", "/clients/サイト東京/ひらがな",  # Latin with accents; Japanese
                 "/clients/안녕/北京"):  # Korean and Chinese, in separate names
        assert "The folder name" not in question(monkeypatch, site), site


def test_the_plan_words_are_written_out_and_an_unpriced_name_is_not_shown(monkeypatch):
    said = question(monkeypatch, "/clients/one/website", what="3 questions to \u202eChatGPT for 2026-11", unpriced=["Perp\u200blexity"])
    assert "\\u202eChatGPT" in said and "\u202e" not in said and "Perp" not in said and "\u200b" not in said