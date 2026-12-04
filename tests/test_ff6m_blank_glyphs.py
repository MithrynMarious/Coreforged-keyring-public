"""FF round FF6m, CipherWard's FF6l LOW 1: four more characters that are blank by design still made lines that look empty, and an answer of only them was taken.

U+13441 and U+13442 (Egyptian hieroglyph full and half blank), U+16FE4 (Khitan small script filler) and U+1D159 (musical null notehead) join U+2800 (Braille blank) as characters that draw
nothing: a line of only them, with spaces, is a blank line, and a selector with nothing before it, or only them, draws nothing. Orphan joiners and selectors (U+1BC9D, U+2D7F, U+1107F) are left:
renderers draw a dotted circle for them.
"""
import pytest

from coreforged_mcp import cfmcp_gate as gate

GLYPHS = {"U+2800 Braille blank": "⠀", "U+13441 hieroglyph full blank": "\U00013441", "U+13442 hieroglyph half blank": "\U00013442",
          "U+16FE4 Khitan filler": "\U00016FE4", "U+1D159 null notehead": "\U0001D159"}


@pytest.mark.parametrize("glyph", GLYPHS.values(), ids=GLYPHS.keys())
def test_twenty_of_it_alone_reads_unclear(glyph):
    assert gate.read_text(glyph * 20) == ("unclear", None)
    assert gate.read_text(("\n" + glyph) * 20) == ("unclear", None)
    assert gate.read_text((glyph + " ") * 20) == ("unclear", None)


@pytest.mark.parametrize("glyph", GLYPHS.values(), ids=GLYPHS.keys())
def test_five_of_it_on_a_line_between_words_fold_as_a_blank_line(glyph):
    assert gate.read_text("a\n" + glyph * 5 + "\nb") == ("pass", "a\n\nb")
    assert gate.read_text("a" + ("\n" + glyph) * 290) == ("pass", "a")
    assert gate.read_text("a" + ("\n" + glyph) * 290 + "\nb") == ("pass", "a\n\nb")


@pytest.mark.parametrize("glyph", GLYPHS.values(), ids=GLYPHS.keys())
def test_a_selector_after_it_has_nothing_to_modify(glyph):
    assert gate.read_text("a\n" + glyph + "️\nb") == ("pass", "a\n\nb")
    assert gate.read_text(("\n" + glyph + "️") * 20) == ("unclear", None)


@pytest.mark.parametrize("glyph", GLYPHS.values(), ids=GLYPHS.keys())
def test_among_real_characters_it_is_kept(glyph):
    assert gate.read_text("a" + glyph + "b") == ("pass", "a" + glyph + "b")
    assert gate.read_text("a\n" + glyph + "b\nc") == ("pass", "a\n" + glyph + "b\nc")
    assert gate.read_text("ok ❤️ and " + glyph + "x") == ("pass", "ok ❤️ and " + glyph + "x")
