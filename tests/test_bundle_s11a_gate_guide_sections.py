# INTENT: code does leave eom out of KITS_WITH_GATES, so the ratchet passes with EOM's gates empty; check expects only business-plan, digital-analytics, financial-foundation and paid-media to yield a gate; spec says CipherWard's E15f judgment, finding 1: EOM declares four gates since E15f, so the ratchet holds it to yield them too
r"""BUNDLE S-11a (EPIC-BUNDLEWALKB-292): every gate names a section of its kit's Human Readable guide, and the section is there.

DEC-001 (the Magistrate, 2026-11-21): every choice of how to proceed ends at the Human Readable guide. Gate.guide_section
(cfmcp_gate.py) is the gateway's record of that last rung for one gate, so a gate whose section is empty, or names a heading
that its kit's guide doesn't have, has no last rung. S-11a only measures. The gaps are S-11c's work list, one story per kit,
and nothing here fills a section.

What a section names. The gates that set one (DAM's tag_fires, tag_fires_direct and tag_fires_wp) write
"<guide file, from the kit's root>, <the heading's text>", as in "journey/03-tags.md, S-12: GA4 Configuration Tag (GTM path)".
That form names a heading whose text is the only one like it in its file. A text that is a heading more than once ("Manual Method"
is one six times in BPB_RefinedWisdom1.md) is named by its parent: "<guide file>, <parent heading> > <heading>" (Sofer, 2026-11-23).
That form looks for the heading inside the parent's section, which runs from the parent to the next heading at the parent's level
or above, so it holds every heading below the parent, at any depth. S-11c writes its sections by this. A section that names more
than one heading, in either form, is AMBIGUOUS and fails: the buyer is sent to a guide that has two answers. A section resolves
when its file is one of its kit's guides and it names exactly one heading there. Only one parent is read, so a path of three levels
("A > B > C") names no heading and fails closed as "no such heading". A heading whose own text holds " > " is named by that text,
whole, as a parent ("Plan > Phase > Step" is "Step" inside "Plan > Phase") or as the heading inside a parent.

What a heading is. An ATX heading ("## Text", a closing run of #s dropped, an HTML comment on its line dropped) or a setext heading
(text over === or ---), at any level. Not one inside a code fence, an HTML comment, a blockquote or indented code, since a buyer
doesn't read those as headings; a heading in a blockquote can't be named. A section quotes the heading's raw text, as written: inline
markup stays ("## **Bold** step" is named "**Bold** step"), and a backslash escape may be named either way ("## Esc \#" is "Esc \#"
or "Esc #"). A run of white space counts as one space, and case counts.

A kit's guides are the files its assembler ships as guides: the *_RefinedWisdom*.md at the root of its folder, and the .md files at
the top level of its journey/ folder, as assemble_digital_analytics.py ships them. A sub-folder of journey/ isn't shipped. A section
that isn't in that form (no file, a file that isn't one of the kit's guides, a bare heading) doesn't resolve, since nothing says
which guide to open.

The kits are read from the copies a buyer's download is built from, claudecode's foundryline/output/<kit>/plugin/journey.py,
beside this checkout (K-299). Every kit there with a journey.py is measured, so a kit that joins needs no change here. A kit that
goes missing must not pass unnoticed, so KITS_WITH_A_JOURNEY must all be found and load, and KITS_WITH_GATES must each yield a gate,
in both modes. Only each journey's GATES are read, not its QUESTIONS: on Sofer's call of 2026-11-23 a question has no way the
owner can refuse, so it has no last rung.

Two modes:

- The suite's default is a ratchet. KNOWN_GAPS lists today's gates that don't resolve, one (kit, gate key) each. A gate that
  doesn't resolve and isn't listed fails, so no new gate ships without its section. A listed gate that now resolves, or is no
  longer a gate of its kit, fails too. So does a list that isn't exactly KNOWN_GAPS_CEILING long, which is lowered in the same
  change that takes a gap off, and one that holds an entry outside FROZEN_GAPS, today's 24. The list only shrinks, and stays honest
  even when a gap goes out as another comes in. It is skipped where claudecode isn't beside this checkout, as the DAM and Paid
  Media copy checks are.
- Strict mode is the release check, CF_GUIDE_SECTIONS_STRICT=1. It fails on every gate that doesn't resolve, whatever
  KNOWN_GAPS says, and with claudecode absent it fails ("not checked") instead of skipping. Run it with that variable set to 1 in
  the shell: py -3 -m pytest tests/test_bundle_s11a_gate_guide_sections.py

The mechanism is held by the tests below the two checks: a section judged each way its words say, by how often its heading is
there and in the forms a heading takes, a kit missing from the checkout, a fake gate with no section that the ratchet names, and a
listed gap that now resolves that it names too.
"""
import dataclasses
import functools
import importlib.util
import os
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Callable, NamedTuple

import pytest

from coreforged_mcp.cfmcp_gate import Gate

STRICT_ENV = "CF_GUIDE_SECTIONS_STRICT"
STRICT = os.environ.get(STRICT_ENV) == "1"

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT.parent / "claudecode" / "foundryline" / "output"

RESOLVES = "resolves"
EMPTY = "empty"
MALFORMED = "not '<file>, <heading>'"
NOT_A_GUIDE = "not a guide of its kit"
UNREADABLE = "guide can't be read"
NO_HEADING = "no such heading"
AMBIGUOUS = "names more than one heading"

# The kits this check must find under OUTPUT, by name. The glob in survey() finds a kit that joins, but it can't tell a kit that was
# never there from one that has gone from the checkout, and a kit that isn't found isn't measured. So each of the first must be found
# and load, and each of the second must yield a gate. Add a kit here when it joins; never take one off.
KITS_WITH_A_JOURNEY = frozenset({"agent-keyring", "business-plan", "digital-analytics", "eom", "financial-foundation", "paid-media"})
KITS_WITH_GATES = frozenset({"business-plan", "digital-analytics", "eom", "financial-foundation", "paid-media"})

# Today's gates that don't resolve, S-11c's work list: one (kit, gate key) each. Take an entry off when its gate's section
# resolves, which the ratchet insists on. Never add one: a new gate ships with its section, and the ceiling and FROZEN_GAPS, below the
# list, hold it to that.
KNOWN_GAPS = frozenset({
    # business-plan
    ("business-plan", "sign_off"),
    # digital-analytics
    ("digital-analytics", "bigquery_export"),
    ("digital-analytics", "cart_and_commerce"),
    ("digital-analytics", "connectivity"),
    ("digital-analytics", "consent"),
    ("digital-analytics", "conversions"),
    ("digital-analytics", "dashboard_done"),
    ("digital-analytics", "dashboard_pages_1_3"),
    ("digital-analytics", "dashboard_pages_4_6"),
    ("digital-analytics", "dashboard_pages_7_8"),
    ("digital-analytics", "dashboard_registered"),
    ("digital-analytics", "post_scan_clean"),
    ("digital-analytics", "property_access"),
    ("digital-analytics", "property_id"),
    ("digital-analytics", "reports"),
    ("digital-analytics", "sitemap_submitted"),
    # financial-foundation
    ("financial-foundation", "sign_off"),
    # paid-media
    ("paid-media", "campaigns_saved"),
    ("paid-media", "conversions_firing"),
    ("paid-media", "credentials_confirmed"),
    ("paid-media", "keyword_plan_reviewed"),
    ("paid-media", "landing_pages_approved"),
    ("paid-media", "launch_reviewed"),
    ("paid-media", "negatives_attached"),
})
# How many gates KNOWN_GAPS holds, exactly: lower it in the same change that takes an entry off the list, so the room a closed gap
# leaves can't be taken by another. Never raise it.
KNOWN_GAPS_CEILING = 24
# Today's 24 gaps as they stood on 2026-11-23, frozen: this copy is never edited, and KNOWN_GAPS may hold only entries of it, so a new
# gap can't come in as another goes out in the same change, which the length alone wouldn't see.
FROZEN_GAPS = frozenset({
    # business-plan
    ("business-plan", "sign_off"),
    # digital-analytics
    ("digital-analytics", "bigquery_export"),
    ("digital-analytics", "cart_and_commerce"),
    ("digital-analytics", "connectivity"),
    ("digital-analytics", "consent"),
    ("digital-analytics", "conversions"),
    ("digital-analytics", "dashboard_done"),
    ("digital-analytics", "dashboard_pages_1_3"),
    ("digital-analytics", "dashboard_pages_4_6"),
    ("digital-analytics", "dashboard_pages_7_8"),
    ("digital-analytics", "dashboard_registered"),
    ("digital-analytics", "post_scan_clean"),
    ("digital-analytics", "property_access"),
    ("digital-analytics", "property_id"),
    ("digital-analytics", "reports"),
    ("digital-analytics", "sitemap_submitted"),
    # financial-foundation
    ("financial-foundation", "sign_off"),
    # paid-media
    ("paid-media", "campaigns_saved"),
    ("paid-media", "conversions_firing"),
    ("paid-media", "credentials_confirmed"),
    ("paid-media", "keyword_plan_reviewed"),
    ("paid-media", "landing_pages_approved"),
    ("paid-media", "launch_reviewed"),
    ("paid-media", "negatives_attached"),
})


class Row(NamedTuple):
    kit: str
    key: str          # the gate's key in its journey's GATES
    step: str
    section: str
    verdict: str
    question: bool
    placeholder: bool


class Survey(NamedTuple):
    rows: list
    guides: dict      # kit -> the guide files it ships, from its root
    failed: dict      # kit -> why its journey.py wouldn't load


class Heading(NamedTuple):
    level: int        # 1 to 6
    text: str         # its raw text, white space collapsed
    names: frozenset  # what a section may call it: that text, and the text with its backslash escapes resolved


# --- reading a kit ---

_ATX = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$")
_SETEXT = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
# A backtick fence's info string can't hold a backtick (CommonMark), so "```x``` and more" is a line of inline code, not a fence.
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_COMMENT = re.compile(r"^ {0,3}<!--")
_INLINE_COMMENT = re.compile(r"<!--.*?-->")
_ESCAPE = re.compile(r"\\([!-/:-@\[-`{-~])")
# A line that starts something other than a paragraph: a quote, HTML, a table row, a list item or a rule.
_NOT_TEXT = re.compile(r"^ {0,3}(?:[>|<]|[-+*](?:[ \t]|$)|\d{1,9}[.)](?:[ \t]|$)|([-*_])(?:[ \t]*\1){2,}[ \t]*$)")


def heading_of(text: str, level: int) -> Heading:
    raw = " ".join(text.split())
    return Heading(level, raw, frozenset({raw, " ".join(_ESCAPE.sub(r"\1", raw).split())}))


def is_text(line: str, going: bool) -> bool:
    """Whether a line can be a line of a paragraph, the text that a setext underline turns into a heading. ``going``: one is open."""
    if not line.strip():
        return False
    if not going and line.startswith(("\t", "    ")):
        return False  # indented code can't start a paragraph
    return not _NOT_TEXT.match(line)


def headings(text: str) -> list:
    """Every heading of a markdown file, in order, ATX or setext, at any level, as the buyer reads it: not one inside a code fence,
    an HTML comment, a blockquote or indented code. White space is collapsed and a comment on a heading's line is dropped."""
    found, fence, comment, paragraph = [], None, False, []
    for line in text.splitlines():
        if comment:  # an HTML comment block runs to the line that holds -->
            comment = "-->" not in line
            continue
        marker = _FENCE.match(line)
        if fence is not None:  # in a fence, only a bare fence of the same kind, as long or longer, closes it
            if marker and marker.group(1)[0] == fence[0] and len(marker.group(1)) >= len(fence) and not marker.group(2).strip():
                fence = None
            continue
        if marker and not (marker.group(1)[0] == "`" and "`" in marker.group(2)):
            fence, paragraph = marker.group(1), []
            continue
        if _COMMENT.match(line):
            comment, paragraph = "-->" not in line[line.index("<!--") + 2:], []
            continue
        line = _INLINE_COMMENT.sub("", line)
        atx, under = _ATX.match(line), _SETEXT.match(line)
        if atx:
            found.append(heading_of(atx.group(2), len(atx.group(1))))
            paragraph = []
        elif under and paragraph:
            found.append(heading_of(" ".join(paragraph), 1 if under.group(1)[0] == "=" else 2))
            paragraph = []
        elif is_text(line, bool(paragraph)):
            paragraph.append(line.strip())
        else:
            paragraph = []
    return found


def named_by(wanted: str, found: list) -> set:
    """The headings of ``found``, as places in it, that ``wanted`` names. Those whose own text it is and, when it reads
    "<parent> > <heading>", those inside a heading with the parent's text: a section runs to the next heading at its level or above."""
    hits = {at for at, heading in enumerate(found) if wanted in heading.names}
    for gap in re.finditer(" > ", wanted):
        parent, child = wanted[:gap.start()], wanted[gap.end():]
        for at, heading in enumerate(found):
            if parent in heading.names:
                for inside in range(at + 1, len(found)):
                    if found[inside].level <= heading.level:
                        break
                    if child in found[inside].names:
                        hits.add(inside)
    return hits


def guide_files(kit_dir: Path) -> list:
    """The guides a kit ships, as paths from its root: the *_RefinedWisdom*.md at its root, then the .md files at journey/'s top level."""
    beside = sorted(path.name for path in kit_dir.glob("*_RefinedWisdom*.md") if path.is_file())
    phases = kit_dir / "journey"
    under = sorted(f"journey/{path.name}" for path in phases.glob("*.md") if path.is_file()) if phases.is_dir() else []
    return beside + under


def judge(section, kit_dir: Path, guides: list, read: dict) -> str:
    """What one section is: EMPTY, a way it fails to resolve, AMBIGUOUS, or RESOLVES. ``read`` holds each guide's headings once."""
    if not isinstance(section, str):
        return MALFORMED
    if not section.strip():
        return EMPTY
    named, comma, heading = section.partition(",")
    heading = " ".join(heading.split())
    if not comma or not heading:
        return MALFORMED
    named = named.strip()
    if named not in guides:
        return NOT_A_GUIDE
    if named not in read:
        try:
            read[named] = headings((kit_dir / named).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            read[named] = None
    if read[named] is None:
        return UNREADABLE
    hits = len(named_by(heading, read[named]))
    if hits > 1:
        return AMBIGUOUS
    return RESOLVES if hits else NO_HEADING


def load_module(kit_dir: Path):
    """A kit's journey.py, run on its own as the gateway runs an installed one (cfmcp_gate._load_installed_journey): under a
    name of its own, left out of sys.modules afterwards, and writing no bytecode into the kit's folder."""
    path = kit_dir / "plugin" / "journey.py"
    name = "_s11a_journey_" + re.sub(r"\W", "_", kit_dir.name)
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    wrote = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = wrote
        sys.modules.pop(name, None)
    return module


def load_gates(kit_dir: Path) -> dict:
    gates = getattr(load_module(kit_dir), "GATES", None)
    return gates if isinstance(gates, dict) else {}


def survey(output: Path = OUTPUT, load: Callable = load_gates) -> Survey:
    """Every gate of every kit under ``output`` that has a journey.py, judged. A kit whose journey won't load goes in
    ``failed``, since a kit that can't be read is not checked."""
    rows, guides, failed = [], {}, {}
    for journey in sorted(output.glob("*/plugin/journey.py")):
        kit_dir = journey.parent.parent
        kit = kit_dir.name
        guides[kit] = guide_files(kit_dir)
        try:
            gates = load(kit_dir)
        except Exception as problem:  # noqa: BLE001  (any failure to load means the kit was not measured)
            failed[kit] = f"{type(problem).__name__}: {problem}"
            continue
        read = {}
        for key, gate in sorted(gates.items()):
            section = getattr(gate, "guide_section", "")
            rows.append(Row(kit, key, str(getattr(gate, "step", "")), section if isinstance(section, str) else repr(section),
                            judge(section, kit_dir, guides[kit], read), bool(getattr(gate, "question", False)),
                            bool(getattr(gate, "placeholder", False))))
    return Survey(rows, guides, failed)


@functools.lru_cache(maxsize=1)
def measured() -> Survey:
    return survey()


# --- saying what was found ---

def tally(found: Survey) -> str:
    """One line a kit: its gates, how many resolve, how many are empty, how many name a section that doesn't resolve, and the
    guides its check reads."""
    lines, total = [], Counter()
    for kit in sorted(found.guides):
        counts = Counter(row.verdict for row in found.rows if row.kit == kit)
        count = sum(counts.values())
        named = count - counts[RESOLVES] - counts[EMPTY]
        total.update({"gates": count, "resolve": counts[RESOLVES], "empty": counts[EMPTY], "named": named})
        guides = found.guides[kit]
        beside = [name for name in guides if "/" not in name]
        phases = len(guides) - len(beside)
        reads = ", ".join(beside + ([f"journey/*.md ({phases})"] if phases else [])) or "NO GUIDE FILE, so every gate fails"
        if kit in found.failed:
            lines.append(f"  {kit}: journey.py would not load, so it was not measured ({found.failed[kit]})")
        else:
            lines.append(f"  {kit}: {count} gates, {counts[RESOLVES]} resolve, {counts[EMPTY]} empty, {named} name a section "
                         f"that doesn't resolve (reads {reads})")
    lines.append(f"  all kits: {total['gates']} gates, {total['resolve']} resolve, {total['empty']} empty, {total['named']} "
                 "name a section that doesn't resolve")
    return "\n".join(lines)


def work_list(rows) -> str:
    """The gates that don't resolve, one line a kit, with the reason beside each that names a section."""
    lines = []
    for kit in sorted({row.kit for row in rows}):
        gaps = [row for row in rows if row.kit == kit and row.verdict != RESOLVES]
        if gaps:
            lines.append(f"  {kit}: " + ", ".join(row.key if row.verdict == EMPTY else f"{row.key} ({row.verdict})" for row in gaps))
    return "\n".join(lines)


def ratchet_problems(rows, known) -> tuple:
    """(the gates that don't resolve and aren't on the list, the entries on the list that now resolve or are no longer gates)."""
    gaps = {(row.kit, row.key) for row in rows if row.verdict != RESOLVES}
    return sorted(gaps - set(known)), sorted(set(known) - gaps)


def kits_missing(found: Survey) -> tuple:
    """(the kits that must have a journey.py and weren't found, the kits that declare gates and had none read). A kit whose
    journey.py won't load is in ``failed``, and is said there."""
    return (sorted(KITS_WITH_A_JOURNEY - set(found.guides)),
            sorted(KITS_WITH_GATES - {row.kit for row in found.rows} - set(found.failed)))


def need_the_kits():
    if OUTPUT.is_dir():
        return
    said = f"{OUTPUT} is not beside this checkout, so no kit's gates were checked"
    if STRICT:
        pytest.fail("not checked: " + said, pytrace=False)
    pytest.skip(said)


def need_a_measurement(found: Survey):
    if found.failed:
        pytest.fail("not checked: a kit's journey.py would not load:\n" + "\n".join(f"  {kit}: {why}" for kit, why in found.failed.items()),
                    pytrace=False)
    if not found.rows:
        pytest.fail(f"not checked: no gate was found under {OUTPUT}", pytrace=False)
    absent, silent = kits_missing(found)
    said = []
    if absent:
        said.append(f"no plugin/journey.py was found under {OUTPUT} for {', '.join(absent)}")
    if silent:
        said.append(f"no gate was read from {', '.join(silent)}, which declares gates (is its GATES a dict?)")
    if said:
        pytest.fail("not checked: " + "; ".join(said), pytrace=False)


# --- the two checks ---

def test_every_gate_names_a_guide_section_that_resolves_or_is_a_known_gap():
    """The suite's ratchet: no gate without a section ships, and a gap that is closed comes off the list."""
    need_the_kits()
    found = measured()
    need_a_measurement(found)
    new, healed = ratchet_problems(found.rows, KNOWN_GAPS)
    verdicts = {(row.kit, row.key): row.verdict for row in found.rows}

    def line(kit, key):  # a gate that names a section says how it fails
        return f"  {kit}: {key}" + ("" if verdicts[kit, key] == EMPTY else f" ({verdicts[kit, key]})")

    said = []
    if new:
        said.append("these gates have no guide section that resolves, and are not on KNOWN_GAPS. A gate ships with its section, "
                    "'<guide file>, <heading text>', or '<guide file>, <parent heading> > <heading text>' when the heading text is "
                    "there more than once, which resolves to one heading in its kit's guide (S-11a, DEC-001):\n"
                    + "\n".join(line(kit, key) for kit, key in new))
    if healed:
        said.append("these are on KNOWN_GAPS and now resolve, or are no longer gates of their kit. Take them off the list:\n"
                    + "\n".join(f"  {kit}: {key}" for kit, key in healed))
    if said:
        pytest.fail("\n".join(said) + "\n" + tally(found), pytrace=False)


def test_the_ceiling_is_lowered_in_the_same_change_that_takes_a_gap_off_the_list():
    """The ceiling is the list's exact length, so the room a closed gap leaves can't be taken by another."""
    held = len(KNOWN_GAPS)
    advice = (f"Lower KNOWN_GAPS_CEILING to {held}, in the same change that took the gap off." if held < KNOWN_GAPS_CEILING
              else "The list only shrinks: a new gate ships with its section.")
    assert held == KNOWN_GAPS_CEILING, f"KNOWN_GAPS holds {held} gates and its ceiling is {KNOWN_GAPS_CEILING}. {advice}"


def test_no_gap_is_on_the_list_that_was_not_among_the_24_it_was_frozen_with():
    """A new gap can't come in as another goes out in the same change, which keeps the length. The list may hold only entries of
    FROZEN_GAPS, the 24 of 2026-11-23, and that copy is never edited."""
    assert len(FROZEN_GAPS) == 24, "FROZEN_GAPS is the 24 gaps of 2026-11-23, and is never edited"
    new = sorted(KNOWN_GAPS - FROZEN_GAPS)
    assert not new, f"these are on KNOWN_GAPS and were not among the 24 gaps of 2026-11-23. A new gate ships with its section: {new}"


def test_the_list_of_known_gaps_only_shrinks():
    """A gate that ships without its section fails the ratchet, and so does a list that has grown to hold it."""
    assert len(KNOWN_GAPS) <= KNOWN_GAPS_CEILING, (
        f"KNOWN_GAPS holds {len(KNOWN_GAPS)} gates, over its ceiling of {KNOWN_GAPS_CEILING}. The list is S-11c's work list and only "
        "shrinks: a new gate ships with its section.")


@pytest.mark.skipif(not STRICT, reason=f"the release check: set {STRICT_ENV}=1 to run it")
def test_release_check_every_gate_names_a_guide_section_that_resolves():
    """Strict mode: whatever KNOWN_GAPS says, a gate whose section is empty or doesn't resolve fails the release."""
    need_the_kits()
    found = measured()
    need_a_measurement(found)
    gaps = [row for row in found.rows if row.verdict != RESOLVES]
    if gaps:
        pytest.fail(f"release check (DEC-001): {len(gaps)} of {len(found.rows)} gates have no guide section that resolves to a "
                    "heading in their kit's guide.\n" + tally(found) + "\nThe gates:\n" + work_list(found.rows), pytrace=False)


# --- the mechanism ---

def a_kit(tmp_path: Path) -> Path:
    kit = tmp_path / "kit"
    (kit / "journey").mkdir(parents=True)
    (kit / "ZZ_RefinedWisdom1.md").write_text("# Setup\n## Section 1: Start\n### Manual Method\n", encoding="utf-8")
    (kit / "journey" / "01-a.md").write_text(
        "# Phase 1\n## S-1: Real heading ##\n## Step 1, then step 2\n```\n# not a heading, it is in a fence\n```\n"
        "~~~sh\n## nor this\n~~~\n    ## nor this, it is code\n", encoding="utf-8")
    (kit / "journey" / "02-bad.md").write_bytes(b"## S-2: Real\n\xff\xfe\n")
    (kit / "notes.md").write_text("## Heading in a file that is not a guide\n", encoding="utf-8")
    return kit


@pytest.mark.parametrize("section, verdict", [
    ("", EMPTY),
    ("   ", EMPTY),
    ("journey/01-a.md, S-1: Real heading", RESOLVES),
    ("journey/01-a.md,   S-1:   Real   heading  ", RESOLVES),
    ("journey/01-a.md, Step 1, then step 2", RESOLVES),
    ("ZZ_RefinedWisdom1.md, Manual Method", RESOLVES),
    ("journey/01-a.md, S-1", NO_HEADING),
    ("journey/01-a.md, s-1: real heading", NO_HEADING),
    ("journey/01-a.md, not a heading, it is in a fence", NO_HEADING),
    ("journey/01-a.md, nor this", NO_HEADING),
    ("journey/01-a.md, nor this, it is code", NO_HEADING),
    ("journey/01-a.md", MALFORMED),
    ("journey/01-a.md,", MALFORMED),
    ("S-1: Real heading", MALFORMED),
    ("notes.md, Heading in a file that is not a guide", NOT_A_GUIDE),
    ("journey/99-missing.md, S-1: Real heading", NOT_A_GUIDE),
    ("journey\\01-a.md, S-1: Real heading", NOT_A_GUIDE),
    ("journey/02-bad.md, S-2: Real", UNREADABLE),
])
def test_a_section_is_judged_the_way_its_words_say(section, verdict, tmp_path):
    kit = a_kit(tmp_path)
    guides = guide_files(kit)
    assert guides == ["ZZ_RefinedWisdom1.md", "journey/01-a.md", "journey/02-bad.md"], "notes.md is not one of the kit's guides"
    assert judge(section, kit, guides, {}) == verdict


# The forms a heading takes in 02-forms.md, one of the guides of the kit below.
FORMS = r"""Setext Title
============

Setext Sub
----------

Two line
setext
======

## Esc \#
## **Bold** step
## With a note <!-- gone -->
<!--
## In a comment
-->
<!-- one line -->
## After the comments
```x``` is inline code, not a fence
## Not hidden by that line
```
# shell comment in a real fence
```
## Later real

> ## Quoted

| a | b |
|---|---|
| 1 | 2 |

- a list item
---

Text over a rule

---
"""


def a_kit_of_forms(tmp_path: Path) -> Path:
    kit = tmp_path / "forms"
    (kit / "journey" / "sub").mkdir(parents=True)
    (kit / "ZZ_RefinedWisdom1.md").write_text(
        "# Book\n## Section 1: Start\n### Manual Method\n### Check\n## Section 2: Next\n### Manual Method\n#### Detail\n### Check\n"
        "## Only Once\n# Appendix\n### Manual Method\n", encoding="utf-8")
    (kit / "journey" / "01-twice.md").write_text("## Part A\n### Step\n## Part A\n### Step\n## Plan > Do\n", encoding="utf-8")
    (kit / "journey" / "02-forms.md").write_text(FORMS, encoding="utf-8")
    (kit / "journey" / "03-open.md").write_text("## Before\n<!--\n## After an unclosed comment\n", encoding="utf-8")
    (kit / "journey" / "sub" / "deep.md").write_text("## Deep\n", encoding="utf-8")
    return kit


@pytest.mark.parametrize("section, verdict", [
    # a text that is a heading more than once is named by its parent, whose section ends at a heading of its level or above
    ("ZZ_RefinedWisdom1.md, Manual Method", AMBIGUOUS),
    ("ZZ_RefinedWisdom1.md, Check", AMBIGUOUS),
    ("ZZ_RefinedWisdom1.md, Section 1: Start > Manual Method", RESOLVES),
    ("ZZ_RefinedWisdom1.md, Section 2: Next > Manual Method", RESOLVES),
    ("ZZ_RefinedWisdom1.md, Section 2: Next   >   Detail", RESOLVES),
    ("ZZ_RefinedWisdom1.md, Appendix > Manual Method", RESOLVES),
    ("ZZ_RefinedWisdom1.md, Book > Manual Method", AMBIGUOUS),
    ("ZZ_RefinedWisdom1.md, Section 1: Start > Detail", NO_HEADING),
    ("ZZ_RefinedWisdom1.md, Only Once > Manual Method", NO_HEADING),
    ("ZZ_RefinedWisdom1.md, Section 1: Start > Section 2: Next", NO_HEADING),
    ("ZZ_RefinedWisdom1.md, Nowhere > Manual Method", NO_HEADING),
    ("ZZ_RefinedWisdom1.md, Only Once", RESOLVES),
    ("ZZ_RefinedWisdom1.md, Book > Only Once", RESOLVES),
    ("journey/01-twice.md, Part A", AMBIGUOUS),
    ("journey/01-twice.md, Part A > Step", AMBIGUOUS),
    ("journey/01-twice.md, Plan > Do", RESOLVES),
    # a heading as the buyer reads it
    ("journey/02-forms.md, Setext Title", RESOLVES),
    ("journey/02-forms.md, Setext Sub", RESOLVES),
    ("journey/02-forms.md, Two line setext", RESOLVES),
    ("journey/02-forms.md, Esc \\#", RESOLVES),
    ("journey/02-forms.md, Esc #", RESOLVES),
    ("journey/02-forms.md, **Bold** step", RESOLVES),
    ("journey/02-forms.md, Bold step", NO_HEADING),
    ("journey/02-forms.md, With a note", RESOLVES),
    ("journey/02-forms.md, With a note <!-- gone -->", NO_HEADING),
    ("journey/02-forms.md, In a comment", NO_HEADING),
    ("journey/02-forms.md, After the comments", RESOLVES),
    ("journey/02-forms.md, Not hidden by that line", RESOLVES),
    ("journey/02-forms.md, shell comment in a real fence", NO_HEADING),
    ("journey/02-forms.md, Later real", RESOLVES),
    ("journey/02-forms.md, Quoted", NO_HEADING),
    ("journey/02-forms.md, | a | b |", NO_HEADING),
    ("journey/02-forms.md, a list item", NO_HEADING),
    ("journey/02-forms.md, Text over a rule", NO_HEADING),
    ("journey/03-open.md, Before", RESOLVES),
    ("journey/03-open.md, After an unclosed comment", NO_HEADING),
    # a kit ships the top level of journey/, so a file in a sub-folder is not one of its guides
    ("journey/sub/deep.md, Deep", NOT_A_GUIDE),
])
def test_a_heading_is_named_by_its_text_or_by_its_parent_and_read_as_the_buyer_reads_it(section, verdict, tmp_path):
    kit = a_kit_of_forms(tmp_path)
    guides = guide_files(kit)
    assert guides == ["ZZ_RefinedWisdom1.md", "journey/01-twice.md", "journey/02-forms.md", "journey/03-open.md"], "sub/deep.md is not shipped"
    assert judge(section, kit, guides, {}) == verdict


@pytest.mark.parametrize("section, verdict", [
    ("Plan > Phase", RESOLVES),             # a heading whose own text holds " > " is named by that text
    ("Plan > Phase > Step", RESOLVES),      # and is a parent too, when the cut after it is the one that fits
    ("Plan > Phase > Other", RESOLVES),
    ("Book > Plan > Phase", RESOLVES),      # or the heading inside a parent, when the cut before it is the one that fits
    ("Later > Step", RESOLVES),
    ("Step", AMBIGUOUS),
    ("A > B", AMBIGUOUS),                   # the text of one heading, and "B" inside "A": two headings
    ("Plan > Step", NO_HEADING),
    ("Book > Later > Step", NO_HEADING),    # three levels: only one parent is read, so it names no heading
    ("Book > Plan > Phase > Step", NO_HEADING),
])
def test_a_heading_whose_own_text_holds_the_cut_is_named_whole_and_three_levels_fail_closed(section, verdict, tmp_path):
    kit = tmp_path / "kit"
    kit.mkdir()
    (kit / "ZZ_RefinedWisdom1.md").write_text("# Book\n## Plan > Phase\n### Step\n### Other\n## Later\n### Step\n## A\n### B\n## A > B\n",
                                              encoding="utf-8")
    assert judge(f"ZZ_RefinedWisdom1.md, {section}", kit, guide_files(kit), {}) == verdict


def test_a_kit_with_no_guide_file_fails_every_gate_it_names(tmp_path):
    (tmp_path / "plugin").mkdir()
    assert guide_files(tmp_path) == []
    assert judge("GUIDE.md, Anything", tmp_path, [], {}) == NOT_A_GUIDE
    assert judge("", tmp_path, [], {}) == EMPTY


def test_the_gates_that_already_carry_a_section_resolve():
    """The three DAM gates that set one are the convention this check reads, so each resolves, or the reading is wrong."""
    need_the_kits()
    rows = {(row.kit, row.key): row for row in measured().rows}
    for key in ("tag_fires", "tag_fires_direct", "tag_fires_wp"):
        row = rows[("digital-analytics", key)]
        assert row.section.startswith("journey/03-tags.md, ") and row.verdict == RESOLVES, row


def row_of(kit, key, verdict):
    return Row(kit, key, "1", "", verdict, False, False)


def test_the_ratchet_names_a_new_gate_with_no_section_and_a_listed_gap_that_resolves():
    rows = [row_of("a", "listed_and_open", EMPTY), row_of("a", "listed_and_closed", RESOLVES), row_of("a", "new_and_empty", EMPTY),
            row_of("b", "new_and_wrong", NO_HEADING), row_of("b", "new_and_closed", RESOLVES)]
    known = {("a", "listed_and_open"), ("a", "listed_and_closed"), ("a", "listed_and_gone")}
    assert ratchet_problems(rows, known) == ([("a", "new_and_empty"), ("b", "new_and_wrong")],
                                             [("a", "listed_and_closed"), ("a", "listed_and_gone")])
    assert ratchet_problems(rows[:1], known)[0] == [], "a listed gap that is still open is no problem"


def test_the_ratchet_names_a_new_gate_whose_section_names_more_than_one_heading():
    rows = [row_of("a", "twice", AMBIGUOUS), row_of("a", "once", RESOLVES)]
    assert ratchet_problems(rows, set()) == ([("a", "twice")], [])
    assert ratchet_problems(rows, {("a", "twice")}) == ([], []), "a listed gap that is ambiguous is still open"


def test_a_fake_gate_with_an_empty_section_fails_the_ratchet_in_a_real_kit():
    need_the_kits()
    need_a_measurement(measured())
    kit = measured().rows[0].kit  # a kit that has gates

    def with_a_fake(kit_dir):
        gates = dict(load_gates(kit_dir))
        if kit_dir.name == kit:
            gates["a_fake_gate"] = Gate(step="99")
        return gates

    found = survey(load=with_a_fake)
    assert found.failed == {}
    new, healed = ratchet_problems(found.rows, KNOWN_GAPS)
    assert new == [(kit, "a_fake_gate")] and healed == []


def test_a_listed_gap_that_now_resolves_fails_the_ratchet_in_a_real_kit():
    need_the_kits()
    if not KNOWN_GAPS:
        pytest.skip("no gap is listed, so none can be closed")
    kit, key = sorted(KNOWN_GAPS)[0]
    kit_dir = OUTPUT / kit

    def once(name):  # the headings that are the only ones of their text in the guide, so a section naming one resolves exactly once
        counts = Counter(found.text for found in headings((kit_dir / name).read_text(encoding="utf-8")))
        return sorted(text for text, count in counts.items() if count == 1)

    guide, heading = next((name, texts[0]) for name in guide_files(kit_dir) if (texts := once(name)))

    def with_it_closed(kit_dir_):
        gates = dict(load_gates(kit_dir_))
        if kit_dir_.name == kit and key in gates:
            gates[key] = dataclasses.replace(gates[key], guide_section=f"{guide}, {heading}")
        return gates

    found = survey(load=with_it_closed)
    new, healed = ratchet_problems(found.rows, KNOWN_GAPS)
    assert healed == [(kit, key)] and new == []


# --- a kit that goes missing is not a kit that passes ---

A_GATE = "from coreforged_mcp.cfmcp_gate import Gate\nGATES = {'a_gate': Gate(step='1')}\n"


def an_output(where: Path, kits, journeys: dict = None) -> Path:
    """A stand-in for claudecode's foundryline/output: each kit has a journey.py with one gate (or the text given) and a guide."""
    for kit in kits:
        (where / kit / "plugin").mkdir(parents=True)
        (where / kit / "plugin" / "journey.py").write_text((journeys or {}).get(kit, A_GATE), encoding="utf-8")
        (where / kit / "G_RefinedWisdom.md").write_text("# Root\n", encoding="utf-8")
    return where


def test_every_kit_that_must_be_there_is_found_and_each_one_that_goes_missing_is_named(tmp_path):
    whole = survey(an_output(tmp_path / "whole", KITS_WITH_A_JOURNEY))
    need_a_measurement(whole)
    assert kits_missing(whole) == ([], [])
    for gone in sorted(KITS_WITH_A_JOURNEY):
        found = survey(an_output(tmp_path / f"without-{gone}", KITS_WITH_A_JOURNEY - {gone}))
        assert kits_missing(found)[0] == [gone]
        with pytest.raises(pytest.fail.Exception, match=re.escape(gone)):
            need_a_measurement(found)


def test_a_kit_that_declares_gates_but_yields_none_is_named(tmp_path):
    for silent in sorted(KITS_WITH_GATES):
        found = survey(an_output(tmp_path / silent, KITS_WITH_A_JOURNEY, {silent: "GATES = {}\n"}))
        assert kits_missing(found) == ([], [silent])
        with pytest.raises(pytest.fail.Exception, match=re.escape(silent)):
            need_a_measurement(found)


def test_a_journey_whose_gates_are_not_a_dict_reads_as_no_gates_and_is_named(tmp_path):
    found = survey(an_output(tmp_path, KITS_WITH_A_JOURNEY, {"digital-analytics": "import types\nGATES = types.MappingProxyType({})\n"}))
    assert found.failed == {} and kits_missing(found) == ([], ["digital-analytics"])
    with pytest.raises(pytest.fail.Exception, match="digital-analytics"):
        need_a_measurement(found)


def test_a_kit_missing_from_the_checkout_fails_the_ratchet_and_the_release_check_by_name(tmp_path, monkeypatch):
    here = sys.modules[__name__]
    found = survey(an_output(tmp_path, KITS_WITH_A_JOURNEY - {"paid-media"}))
    monkeypatch.setattr(here, "OUTPUT", tmp_path)
    monkeypatch.setattr(here, "measured", lambda: found)
    for check in (test_every_gate_names_a_guide_section_that_resolves_or_is_a_known_gap,
                  test_release_check_every_gate_names_a_guide_section_that_resolves):
        with pytest.raises(pytest.fail.Exception, match="paid-media"):
            check()


@pytest.mark.parametrize("verdict", [AMBIGUOUS, NO_HEADING, NOT_A_GUIDE, MALFORMED, UNREADABLE, EMPTY])
def test_the_release_check_fails_a_gate_whatever_way_its_section_does_not_resolve(verdict, tmp_path, monkeypatch):
    here = sys.modules[__name__]
    guides = {kit: [] for kit in KITS_WITH_A_JOURNEY}
    resolving = [row_of(kit, "a_gate", RESOLVES) for kit in sorted(KITS_WITH_GATES)]
    monkeypatch.setattr(here, "OUTPUT", tmp_path)
    # with every gate resolving the release check passes, so what fails below is the one gate that doesn't
    monkeypatch.setattr(here, "measured", lambda: Survey(resolving, guides, {}))
    test_release_check_every_gate_names_a_guide_section_that_resolves()
    monkeypatch.setattr(here, "measured", lambda: Survey(resolving + [row_of("business-plan", "a_bad_gate", verdict)], guides, {}))
    with pytest.raises(pytest.fail.Exception, match="a_bad_gate"):
        test_release_check_every_gate_names_a_guide_section_that_resolves()
