# INTENT: code does build OLD_BRAND_CARD_TEMPLATE as the 1.5.4 blank, with the old first section and the old customer-words line "in their words, not yours."; check expects the old blank to differ from this release's in its first section only; spec says his C-071 words on the third 2026-12-06 sheet, "in their words as they might explain it, not yours.", which the kit's EOM and BPB templates carry, so a card made from the 1.5.4 blank holds the old customer-words line too
"""The blank Brand Card names its first section a one-sentence statement (his pick on the third 2026-12-06 sheet, "In a single sentence"), and a
card an earlier release made from the old blank, with the old heading and the old customer-words line, is as blank as one made now: every reader still counts it as no card yet."""
from coreforged_mcp import cfmcp_business_folder as bf
from coreforged_mcp import cfmcp_on_record as on_record

NEW_FIRST = "## One-sentence statement\nWhat you do, for whom, and why it matters, in a single sentence.\n"
OLD_FIRST = "## One-breath statement\nWhat you do, for whom, and why it matters, said in one breath.\n"
NEW_C071 = "in their words as they might explain it, not yours.\n"
OLD_C071 = "in their words, not yours.\n"


def test_the_blank_card_names_its_first_section_a_one_sentence_statement():
    assert NEW_FIRST in bf.BRAND_CARD_TEMPLATE
    assert "One-breath" not in bf.BRAND_CARD_TEMPLATE and "one breath" not in bf.BRAND_CARD_TEMPLATE


def test_a_blank_card_an_earlier_release_made_still_counts_as_blank():
    old = bf.BRAND_CARD_TEMPLATE.replace(NEW_FIRST, OLD_FIRST).replace(NEW_C071, OLD_C071)
    assert old != bf.BRAND_CARD_TEMPLATE and "## One-breath statement" in old and OLD_C071 in old
    assert bf.OLD_BRAND_CARD_TEMPLATE == old
    assert bf.is_blank_card(old) and bf.is_blank_card(old.replace("\n", "\r\n")) and bf.is_blank_card("﻿" + old + "\n\n  ")


def test_a_card_with_an_answer_in_it_is_no_blank_card_under_either_heading():
    for template in (bf.BRAND_CARD_TEMPLATE, bf.OLD_BRAND_CARD_TEMPLATE):
        assert not bf.is_blank_card(template.replace("## Proof\n", "## Proof\nTen years.\n"))
    assert not bf.is_blank_card(bf.OLD_BRAND_CARD_TEMPLATE.replace(OLD_FIRST, "## One-breath statement\nWe mend roofs for homeowners.\n"))
    assert not bf.is_blank_card(bf.BRAND_CARD_TEMPLATE.replace(NEW_FIRST, "## One-sentence statement\nWe mend roofs for homeowners.\n"))
    assert not bf.is_blank_card(None) and not bf.is_blank_card("")


def test_the_on_record_reader_counts_a_card_made_from_either_blank_as_blank(tmp_path):
    card = tmp_path / "brand_card.md"
    for template in (bf.OLD_BRAND_CARD_TEMPLATE, bf.BRAND_CARD_TEMPLATE):
        card.write_text(template, encoding="utf-8")
        assert on_record._blank(str(card))
    card.write_text(bf.OLD_BRAND_CARD_TEMPLATE.replace("## Proof\n", "## Proof\nTen years.\n"), encoding="utf-8")
    assert not on_record._blank(str(card))
