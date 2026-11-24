"""BUNDLE S-11a (EPIC-BUNDLEWALKB-292): every gate names a section of its kit's Human Readable guide, and the section is there.

DEC-001 (the Magistrate, 2026-11-21): every choice of how to proceed ends at the Human Readable guide. Gate.guide_section
(cfmcp_gate.py) is the gateway's record of that last rung for one gate, so a gate whose section is empty, or names a heading
that its kit's guide doesn't have, has no last rung. S-11a only measures. The gaps are S-11c's work list, one story per kit,
and nothing here fills a section.

What a section names. The gates that set one (DAM's tag_fires, tag_fires_direct and tag_fires_wp) write
"<guide file, from the kit's root>, <the heading's text>", as in "journey/03-tags.md, S-12: GA4 Configuration Tag (GTM path)".
It resolves when that file is one of its kit's guides and has a heading, at any level and outside a code fence, with exactly
that text (a run of white space counts as one space). A kit's guides are the *_RefinedWisdom*.md at the root of its folder and
every .md under its journey/ folder, the files its assembler ships as guides. A section that isn't in that form (no file, a
file that isn't one of the kit's guides, a bare heading) doesn't resolve, since nothing says which guide to open.

The kits are read from the copies a buyer's download is built from, claudecode's foundryline/output/<kit>/plugin/journey.py,
beside this checkout (K-299). Every kit there with a journey.py is measured, so a kit that joins needs no change here. Only each
journey's GATES are read, not its QUESTIONS.

Two modes:

- The suite's default is a ratchet. KNOWN_GAPS lists today's gates that don't resolve, one (kit, gate key) each. A gate that
  doesn't resolve and isn't listed fails, so no new gate ships without its section. A listed gate that now resolves, or is no
  longer a gate of its kit, fails too, so the list only shrinks and stays honest. It is skipped where claudecode isn't beside
  this checkout, as the DAM and Paid Media copy checks are.
- Strict mode is the release check, CF_GUIDE_SECTIONS_STRICT=1. It fails on every gate that doesn't resolve, whatever
  KNOWN_GAPS says, and with claudecode absent it fails ("not checked") instead of skipping. Run it with that variable set to 1 in
  the shell: py -3 -m pytest tests/test_bundle_s11a_gate_guide_sections.py

The mechanism is held by the tests below the two checks: a section judged each way its words say, a fake gate with no section
that the ratchet names, and a listed gap that now resolves that it names too.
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

# Today's gates that don't resolve, S-11c's work list: one (kit, gate key) each. Take an entry off when its gate's section
# resolves, which the ratchet insists on. Never add one: a new gate ships with its section.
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


# --- reading a kit ---

_HEADING = re.compile(r"^ {0,3}#{1,6}[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")


def headings(text: str) -> set:
    """The text of every ATX heading in a markdown file, at any level, outside a code fence, white space collapsed."""
    found, fence = set(), None
    for line in text.splitlines():
        marker = _FENCE.match(line)
        if marker:
            ticks, rest = marker.groups()
            if fence is None:
                fence = ticks
            elif ticks[0] == fence[0] and len(ticks) >= len(fence) and not rest.strip():
                fence = None
            continue
        if fence is None:
            heading = _HEADING.match(line)
            if heading:
                found.add(" ".join(heading.group(1).split()))
    return found


def guide_files(kit_dir: Path) -> list:
    """The guides a kit ships, as paths from its root: the *_RefinedWisdom*.md at its root, then every .md under journey/."""
    beside = sorted(path.name for path in kit_dir.glob("*_RefinedWisdom*.md") if path.is_file())
    phases = kit_dir / "journey"
    under = sorted(path.relative_to(kit_dir).as_posix() for path in phases.rglob("*.md")) if phases.is_dir() else []
    return beside + under


def judge(section, kit_dir: Path, guides: list, read: dict) -> str:
    """What one section is: EMPTY, one of the ways it fails to resolve, or RESOLVES. ``read`` holds each guide's headings once."""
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
    return RESOLVES if heading in read[named] else NO_HEADING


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
    """One line a kit: its gates, how many resolve, how many are empty, how many name a section that isn't there, and the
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
                         f"that isn't there (reads {reads})")
    lines.append(f"  all kits: {total['gates']} gates, {total['resolve']} resolve, {total['empty']} empty, {total['named']} "
                 "name a section that isn't there")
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


# --- the two checks ---

def test_every_gate_names_a_guide_section_that_resolves_or_is_a_known_gap():
    """The suite's ratchet: no gate without a section ships, and a gap that is closed comes off the list."""
    need_the_kits()
    found = measured()
    need_a_measurement(found)
    new, healed = ratchet_problems(found.rows, KNOWN_GAPS)
    said = []
    if new:
        said.append("these gates have no guide section that resolves, and are not on KNOWN_GAPS. A gate ships with its section, "
                    "'<guide file>, <heading text>', which resolves to a heading in its kit's guide (S-11a, DEC-001):\n"
                    + "\n".join(f"  {kit}: {key}" for kit, key in new))
    if healed:
        said.append("these are on KNOWN_GAPS and now resolve, or are no longer gates of their kit. Take them off the list:\n"
                    + "\n".join(f"  {kit}: {key}" for kit, key in healed))
    if said:
        pytest.fail("\n".join(said) + "\n" + tally(found), pytrace=False)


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
    guide, heading = next((name, sorted(found)[0]) for name in guide_files(kit_dir)
                          if (found := headings((kit_dir / name).read_text(encoding="utf-8"))))

    def with_it_closed(kit_dir_):
        gates = dict(load_gates(kit_dir_))
        if kit_dir_.name == kit and key in gates:
            gates[key] = dataclasses.replace(gates[key], guide_section=f"{guide}, {heading}")
        return gates

    found = survey(load=with_it_closed)
    new, healed = ratchet_problems(found.rows, KNOWN_GAPS)
    assert healed == [(kit, key)] and new == []
