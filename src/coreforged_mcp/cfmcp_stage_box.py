"""The stage box: how a kit makes its AI follow a stage's own manual before the journey goes on.

A kit boxes a stage by naming it in its journey (Kit.boxed) and keeping the stage's "done when" list in a small
checklist file beside its journey files. The AI then runs one gateway tool, coreforged_stage_box, in three moves:

  open    hands over the stage's part of the manual and records a receipt: the stage, a hash of each section
          handed over, and the time.
  check   takes the AI's output for the stage (its text, or a text file in the kit's own folder) and checks it
          against the list. A pass is recorded after the receipt. A miss names each point that's missing and the
          manual section that covers it, and the AI goes back to the manual, not to the owner.
  status  says where the stage stands, and nothing about the stages after it.

The kit's advance refuses a boxed stage until a recorded pass follows a recorded receipt that matches the manual as
it is now (refusal). The box checks
the AI's work against the product's method, never the owner's wording. Its checks look for the method's marks and
don't grade prose. It makes no model call, and any AI assistant that can call a tool can use it.

The receipt and the pass sit in the kit's journey file, under "stage_box", as the gate verdicts do. The box is a soft
gate: it slows the AI so the owner can follow along, and it doesn't defend against a program that edits that file.
"""
from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Callable

STATE_KEY = "stage_box"
TOOL_NAME = "coreforged_stage_box"
ACTIONS = ("open", "check", "status")

MAX_OUTPUT_CHARS = 200_000   # what the box reads of an output; a longer one is refused, never cut
MAX_SECTION_CHARS = 60_000   # a manual section longer than this is handed over cut, and says so
MAX_FILE_BYTES = 2_000_000   # a manual file larger than this isn't read
MAX_CHECKLIST_BYTES = 64_000
MAX_PATTERN_CHARS = 300
MAX_TABS = 40
OUTPUT_SUFFIXES = (".md", ".txt", ".html", ".htm", ".json")
SECTION_MARK = "§"      # "journey/08-dashboard.md § Dashboard Page Index"

# What the buyer's AI says and reads (text for the buyer's sheet).
PASS_LINE_DRAFT = "{title}: my work follows the guide's checklist for this step, all {count} points. Moving on."
MISS_NEXT_DRAFT = ("Go back to the guide sections named under each miss, fix the work, and check again. The owner has "
                   "nothing to fix here, so don't ask them.")
OPEN_NEXT_DRAFT = ("Read the manual above and make the work this step asks for from it. Then call {call} with the work "
                   "as output. The check looks for the method's marks and names whatever is missing.")
CLOSED_DO_DRAFT = "Call {call}: it hands over this step's manual before you make anything."
OPEN_DO_DRAFT = "Make this step's work from the manual, then call {call} with it."
MISSED_DO_DRAFT = "Go back to the manual sections the last check named, fix the work, and call {call} again."
PASSED_DO_DRAFT = "The box has passed this step's work. Finish the step and advance it."
SEALED_DRAFT = ("{rel} is still sealed, so the box can't read it and the step stays closed. The owner opens the "
                "guides once with `coreforged-mcp claim`, and then the step opens.")


STALE_DRAFT = ("The manual changed since it was handed over; open it again with {call}, so the work is checked "
               "against the manual as it is now.")
STALE_ERROR_DRAFT = ("Step {stage} runs in the stage box, and the manual changed since its work was checked; open "
                     "it again so the work is checked against the manual as it is now.")
STALE_DO_DRAFT = "The manual changed since it was handed over. Call {call} again."
REOPENED_DRAFT = ("The step was opened again, or its receipt is gone, while this was checked. Open the step and "
                  "check again.")


STALE_OTHER_DO_DRAFT = ("The receipt came from another copy of the manual ({was}), and the box now reads {now}. A pass made against the other "
                       "copy doesn't count. Call {call} again.")
STALE_OTHER_ERROR_DRAFT = ("Step {stage} runs in the stage box, and its work was checked against another copy of the manual ({was}); the box now "
                           "reads {now}. Open the step again, so the work is checked against this one.")
STALE_OTHER_DRAFT = ("The receipt came from another copy of the manual ({was}), and the box now reads {now}. Open it again with {call}, so the "
                     "work is checked against this one.")
IGNORED_NOTE_DRAFT = "The box ignored {n} remembered folder(s) that aren't the installed kit's: {which}."
NOT_THE_INSTALLED_DRAFT = ("The guide for the installed kit isn't in a folder the box can use. The owner unzips the installed release's zip, keeps the zip beside the "
                           "folder it unzipped into, runs `coreforged-mcp install-plugin` on the zip again so that CoreForged remembers that folder, and then opens "
                           "the guide with `coreforged-mcp claim`.")


STALE_UNBOUND_DO_DRAFT = ("The receipt came from an older DAM, made before the box held a receipt to its checklist and its source, so it can't count. Call "
                         "{call} again, and the work is checked against the copy the box reads now.")
STALE_UNBOUND_DRAFT = ("The receipt came from an older DAM, made before the box held a receipt to its checklist and its source, so it can't count. Open it "
                       "again with {call}, so the work is checked against the copy the box reads now.")
STALE_UNBOUND_ERROR_DRAFT = ("Step {stage} runs in the stage box, and its receipt came from an older DAM, made before the box held a receipt to its checklist "
                             "and its source. Open the step again, so the work is checked against the copy the box reads now.")
LEDGER_NONE_DRAFT = "The ledger check: DAM has no ledger for this property yet, so there is no entry for the plan to cite."
LEDGER_EMPTY_DRAFT = ("The ledger check: DAM's ledger holds no open Context or Exclusion entry from the owner for this property, so there is no entry for the plan to cite.")
LEDGER_UNREADABLE_DRAFT = ("DAM couldn't read its ledger: {why}. The plan can't be checked against it, so nothing was recorded. Ask the owner to look at DAM's folder, then check again.")
LEDGER_MOVED_DRAFT = "Step {stage}'s plan passed the ledger check before the owner confirmed {ids}. Cite {them} in the plan and check it again."
LEDGER_OLDER_DRAFT = "Step {stage}'s plan passed the box under an older DAM, which didn't record the ledger's entries, so DAM can't tell whether it cites {ids}. Check the plan again."


class ChecklistError(ValueError):
    """A checklist that can't be used: its stage stays closed until the file reads."""


def _no_unmet(stage: str, state: dict) -> list:
    return []


def _no_ledger(stage: str, state: dict):
    return None


@dataclass(frozen=True)
class Kit:
    """What a kit tells the box about itself.

    ``checklists`` and the manual's files are paths under ``roots``, looked for in order, first hit wins, and never
    outside a root. ``data_roots`` are the only folders an output file may be read from. ``unmet`` gives the steps a
    stage still waits on, so the box opens a stage only when the journey has reached it. ``ledger`` gives the ids of the owner's open ledger entries that a stage's plan must cite, read from the
    kit's own ledger and never from the AI's work: None when the kit has no ledger."""
    name: str
    journey_path: str
    boxed: tuple
    checklists: tuple
    roots: tuple
    data_roots: tuple = ()
    unmet: Callable = _no_unmet
    labels: tuple = ()   # what each of the roots is, in words, so that the box can say which one it read
    ignored: tuple = ()  # remembered folders the kit left out, each a (folder, why) pair, so that the box can say so
    signed: tuple | None = None  # the installed kit's signed record, (entry, sha-256) pairs: a guide file is read only if it is the one listed
    ledger: Callable = _no_ledger


@dataclass(frozen=True)
class Item:
    """One point of a stage's "done when" list."""
    id: str
    scope: str            # "tab": each tab's section must meet it. "plan": the whole output must.
    needs: str
    marks: tuple = ()     # compiled patterns: any one of them in the text meets the point
    needs_all: tuple = ()  # compiled patterns: every one of them must be in the text
    see: tuple = ()       # the manual sections that cover the point, as "file § heading"
    check: str = ""       # a built-in check instead of marks: "tabs" or "ledger"


@dataclass(frozen=True)
class Stage:
    id: str
    title: str
    output: str           # what the stage's output is, in a line
    manual: tuple         # "file § heading" for each section handed over; a bare file name is the whole file
    items: tuple
    checklist_sha: str = ""  # the sha-256 of the checklist this stage was read from, which a receipt binds


_CHECKS = ("tabs", "ledger")
_STAGE = re.compile(r"^##[ \t]+Stage[ \t]+([0-9A-Za-z-]+)[ \t]*:[ \t]*(.+?)[ \t]*$")
_OUTPUT = re.compile(r"^Output:[ \t]*(.+?)[ \t]*$")
_BULLET = re.compile(r"^-[ \t]+(.+?)[ \t]*$")
_ITEM = re.compile(r"^-[ \t]+([a-z][a-z0-9_]*)[ \t]+\[(each tab|whole plan)\][ \t]*:[ \t]*(.+?)[ \t]*$")
_KEY = re.compile(r"^[ \t]+(mark|all|see|check)[ \t]*:[ \t]*(.+?)[ \t]*$")
_TICKS = re.compile(r"`([^`]+)`")


def _pattern(text: str, where: str) -> re.Pattern:
    if len(text) > MAX_PATTERN_CHARS:
        raise ChecklistError(f"{where}: a mark is longer than {MAX_PATTERN_CHARS} characters")
    try:
        return re.compile(text, re.IGNORECASE)
    except re.error as err:
        raise ChecklistError(f"{where}: a mark isn't a pattern ({err})") from None


def parse_checklist(text: str) -> dict:
    """The stages a checklist file holds, by id. A stage is ``## Stage <id>: <title>``, an ``Output:`` line, a
    ``Manual:`` list of ``- file § heading`` lines, and a ``Done when:`` list. A point reads
    ``- <id> [each tab|whole plan]: <what it needs>``, then indented ``mark:`` (any one of these patterns),
    ``all:`` (every one), ``see:`` and ``check:`` lines. Patterns sit in backticks. Anything else is prose and is
    ignored. A point the box can't check raises ChecklistError, so a broken list never reads as a pass."""
    raw: list = []
    stage = item = None
    mode = ""
    for line in text.splitlines():
        found = _STAGE.match(line)
        if found:
            stage = {"id": found[1], "title": found[2], "output": "", "manual": [], "items": []}
            raw.append(stage)
            item, mode = None, ""
            continue
        if stage is None:
            continue
        if line.startswith("## "):
            stage = item = None
            continue
        if mode == "" and _OUTPUT.match(line):
            stage["output"] = _OUTPUT.match(line)[1]
            continue
        if line.strip() == "Manual:":
            mode, item = "manual", None
            continue
        if line.strip() == "Done when:":
            mode, item = "done", None
            continue
        if mode == "manual":
            bullet = _BULLET.match(line)
            if bullet:
                stage["manual"].append(bullet[1])
        elif mode == "done":
            point = _ITEM.match(line)
            if point:
                item = {"id": point[1], "scope": "tab" if point[2] == "each tab" else "plan", "needs": point[3],
                        "mark": [], "all": [], "see": [], "check": ""}
                stage["items"].append(item)
                continue
            key = _KEY.match(line)
            if key and item is not None:
                name, value = key[1], key[2]
                if name in ("mark", "all"):
                    patterns = _TICKS.findall(value)
                    if not patterns:
                        raise ChecklistError(f"stage {stage['id']}, {item['id']}: {name}: wants patterns in backticks")
                    item[name].extend(patterns)
                elif name == "see":
                    item["see"].append(value)
                else:
                    item["check"] = value
    stages: dict = {}
    for entry in raw:
        where = f"stage {entry['id']}"
        if entry["id"] in stages:
            raise ChecklistError(f"{where}: named twice")
        if not entry["manual"] or not entry["items"]:
            raise ChecklistError(f"{where}: needs a Manual list and a Done when list")
        seen = set()
        items = []
        for point in entry["items"]:
            label = f"{where}, {point['id']}"
            if point["id"] in seen:
                raise ChecklistError(f"{label}: named twice")
            seen.add(point["id"])
            if point["check"] and point["check"] not in _CHECKS:
                raise ChecklistError(f"{label}: no built-in check called {point['check']!r}")
            if not (point["mark"] or point["all"] or point["check"]):
                raise ChecklistError(f"{label}: has no marks to look for")
            items.append(Item(
                id=point["id"], scope=point["scope"], needs=point["needs"],
                marks=tuple(_pattern(p, label) for p in point["mark"]),
                needs_all=tuple(_pattern(p, label) for p in point["all"]),
                see=tuple(point["see"]), check=point["check"]))
        stages[entry["id"]] = Stage(entry["id"], entry["title"], entry["output"], tuple(entry["manual"]), tuple(items))
    return stages


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")  # fixed width, so strings sort in time order


def _inside(base: str, path: str) -> bool:
    try:
        low = os.path.normcase(base)
        return os.path.commonpath([low, os.path.normcase(path)]) == low
    except ValueError:
        return False


def _decoded(data: bytes) -> str:
    return data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")


def _read_bytes(path: str, limit: int) -> bytes | None:
    """Up to ``limit`` + 1 bytes of the file at ``path``, from one open, or None when it can't be read here."""
    try:
        with open(path, "rb") as handle:
            return handle.read(limit + 1)
    except OSError:
        return None


def _off_record(kit: Kit, rel: str, data: bytes | None) -> str | None:
    """Why ``data``, the bytes of the file called ``rel``, aren't what the installed kit's signed record lists for it, or None when they are, or when there is
    no record to hold them to. A guide that is still sealed is no guide yet, and is handed over as sealed."""
    if kit.signed is None:
        return None
    wanted = dict(kit.signed).get(rel)
    if wanted is None:
        return f"{rel} isn't in the installed kit's signed record"
    if data is None:
        return f"{rel} can't be read here"
    if len(data) > MAX_FILE_BYTES:
        return f"{rel} is larger than the box reads"
    if _sealed(_decoded(data)):
        return None
    if hashlib.sha256(data).hexdigest() != wanted:
        return f"{rel} isn't the file the installed kit's signed record lists: its sha-256 differs"
    return None


def _unbound(kit: Kit, rel: str, path: str) -> str | None:
    """Why the file at ``path`` isn't the one the installed kit's signed record lists for ``rel``, or None when it is, or when there is no record to hold it
    to. It reads the file only to say so, for the box's messages and its source: what the box parses is read by _read_bound."""
    listed = kit.signed is not None and dict(kit.signed).get(rel) is not None
    return _off_record(kit, rel, _read_bytes(path, MAX_FILE_BYTES) if listed else None)


def _unbound_files(kit: Kit, rels) -> list:
    """The files under the kit's roots that the signed record doesn't list as they are, each {"file", "why"}: left out of what the box reads, and named."""
    found = []
    for rel in dict.fromkeys(rels):
        for root in kit.roots:
            if not root:
                continue
            base = os.path.realpath(root)
            path = os.path.realpath(os.path.join(base, rel))
            if _inside(base, path) and os.path.isfile(path):
                why = _unbound(kit, rel, path)
                if why:
                    found.append({"file": path, "why": why})
    return found


def _left_out_note(kit: Kit, rels) -> str:
    """What the box says about a guide file it left out because it isn't the one the signed record lists, and how the owner gets the right one."""
    left = _unbound_files(kit, rels)
    if not left:
        return ""
    return " The box left out " + "; ".join(f"{item['file']} ({item['why']})" for item in left) + "."


def _found(kit: Kit, rel: str) -> tuple:
    """(path, the index of the root it was found under), or (None, None): the first file called ``rel`` under one of the kit's roots that is the file the
    installed kit's signed record lists, when the kit has one. A name that climbs out of a root finds nothing."""
    for index, root in enumerate(kit.roots):
        if not root:
            continue
        base = os.path.realpath(root)
        path = os.path.realpath(os.path.join(base, rel))
        if _inside(base, path) and os.path.isfile(path) and _unbound(kit, rel, path) is None:
            return path, index
    return None, None


def _find(kit: Kit, rel: str) -> str | None:
    """The first file called ``rel`` under one of the kit's roots that the signed record lists: its path, and nothing read from it. What the box parses
    comes from _read_bound."""
    return _found(kit, rel)[0]


def _read_bound(kit: Kit, rel: str, limit: int = MAX_FILE_BYTES) -> tuple:
    """(path, text): the first file called ``rel`` under one of the kit's roots that is the file the installed kit's signed record lists, when the kit has one,
    and its text; or (None, None). The file is opened once, and the bytes that are hashed against the record are the bytes that are decoded and parsed, so a
    writer can't have the hash see one version and the box read another. The text is None when the file can't be read or is longer than ``limit``."""
    for root in kit.roots:
        if not root:
            continue
        base = os.path.realpath(root)
        path = os.path.realpath(os.path.join(base, rel))
        if not (_inside(base, path) and os.path.isfile(path)):
            continue
        listed = kit.signed is None or dict(kit.signed).get(rel) is not None
        data = _read_bytes(path, max(limit, MAX_FILE_BYTES)) if listed else None
        if _off_record(kit, rel, data) is None:
            return path, None if data is None or len(data) > limit else _decoded(data)
    return None, None


def _read_text(path: str, limit: int = MAX_FILE_BYTES) -> str | None:
    try:
        if os.path.getsize(path) > limit:
            return None
        with open(path, "rb") as handle:
            data = handle.read(limit + 1)
    except OSError:
        return None
    return _decoded(data)


def _sealed(text: str) -> bool:
    """Whether ``text`` is a guide the download sealed for its buyer and the claim hasn't opened yet."""
    try:
        from coreforged_mcp import cfmcp_guidebook_decode as decode
    except ImportError:
        return False
    return bool(decode.WHOLE_FILE_ENVELOPE_V3.match(text) or decode.WHOLE_FILE_ENVELOPE.match(text))


def _label(kit: Kit, index) -> str:
    return kit.labels[index] if isinstance(index, int) and index < len(kit.labels) else ""


def _source(kit: Kit, stage) -> dict:
    """Which folder the box reads the step from, in words: where the checklist and the manual's files are found, first hit as ever. ``also_read``
    names any other folder one of them came from. {"read": None} when none is found."""
    used = []
    refs = list(kit.checklists) + ([_split_ref(ref)[0] for ref in stage.manual] if stage is not None else [])
    for rel in refs:
        index = _found(kit, rel)[1]
        if index is not None and index not in used:
            used.append(index)
    if not used:
        return {"read": None, "folder": None}
    first = {"read": _label(kit, used[0]) or "a folder of the kit's", "folder": kit.roots[used[0]]}
    if len(used) > 1:
        first["also_read"] = [{"read": _label(kit, i) or "a folder of the kit's", "folder": kit.roots[i]} for i in used[1:]]
    return first


def _ignored(kit: Kit) -> list:
    return [{"folder": folder, "why": why} for folder, why in kit.ignored]


def _ignored_note(kit: Kit) -> str:
    """What the box says when the kit left a remembered folder out."""
    if not kit.ignored:
        return ""
    return " " + IGNORED_NOTE_DRAFT.format(n=len(kit.ignored), which="; ".join(f"{folder} ({why})" for folder, why in kit.ignored))


def _way_back(kit: Kit) -> str:
    """What the owner does when the box can't read the guide. With a kit installed, the unzipped folder of its release has to be remembered, and only
    install-plugin does that, so the words are the ones the box gives when it ignores a folder. With none installed, the owner opens the guide."""
    if kit.signed is not None:
        return " " + NOT_THE_INSTALLED_DRAFT
    return " The owner opens the guide with `coreforged-mcp claim`."


def _older_receipt(entry: dict) -> bool:
    """A receipt from before the box held a receipt to its checklist and its source: it records no source, or no checklist."""
    receipt = entry.get("receipt") if isinstance(entry.get("receipt"), dict) else {}
    return not isinstance(receipt.get("source"), dict) or "checklist" not in receipt


def _was_other_copy(entry: dict, now: dict):
    """The source a receipt was made from, when it isn't the folder the box reads now; else None."""
    receipt = entry.get("receipt") if isinstance(entry.get("receipt"), dict) else {}
    was = receipt.get("source")
    if not isinstance(was, dict) or not was.get("folder") or not now.get("folder"):
        return None
    same = os.path.normcase(os.path.realpath(str(was["folder"]))) == os.path.normcase(os.path.realpath(str(now["folder"])))
    return None if same else was


def load_stage(kit: Kit, stage_id: str) -> tuple:
    """(Stage, None), or (None, why) when the step isn't boxed or its checklist can't be read."""
    if stage_id not in kit.boxed:
        return None, f"Step {stage_id} isn't boxed."
    why = f"No checklist in this kit's folders names step {stage_id}."
    gone = False
    for rel in kit.checklists:
        path, text = _read_bound(kit, rel, MAX_CHECKLIST_BYTES)
        gone = path is None
        if path is None:
            why = f"{rel} isn't in this kit's folders here, so the step stays closed." + _left_out_note(kit, [rel])
            continue
        if text is None:
            why = f"{rel} can't be read here, so the step stays closed."
            continue
        if _sealed(text):
            why = SEALED_DRAFT.format(rel=rel)
            continue
        try:
            stages = parse_checklist(text)
        except ChecklistError as err:
            return None, f"{rel} can't be used ({err}), so the step stays closed."
        if stage_id in stages:
            return replace(stages[stage_id], checklist_sha=hashlib.sha256(text.encode("utf-8")).hexdigest()), None
    return None, why + _ignored_note(kit) + (_way_back(kit) if gone else "")


_HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")


def _norm(text: str) -> str:
    return " ".join(text.replace("*", "").replace("`", "").split()).casefold()


def _section(text: str, heading: str) -> str | None:
    """The part of ``text`` under a markdown heading, down to the next heading of its level or higher. The heading
    matches whole, else by its start. An empty ``heading`` is the whole text."""
    if not heading:
        return text
    want = _norm(heading)
    lines = text.split("\n")
    start = level = None
    prefix = None
    for number, line in enumerate(lines):
        found = _HEADING.match(line)
        if not found:
            continue
        title = _norm(found[2])
        if title == want:
            start, level = number, len(found[1])
            break
        if prefix is None and title.startswith(want):
            prefix = (number, len(found[1]))
    if start is None and prefix is not None:
        start, level = prefix
    if start is None:
        return None
    end = len(lines)
    for number in range(start + 1, len(lines)):
        found = _HEADING.match(lines[number])
        if found and len(found[1]) <= level:
            end = number
            break
    return "\n".join(lines[start:end]).strip("\n")


def _split_ref(ref: str) -> tuple:
    rel, _, heading = ref.partition(SECTION_MARK)
    return rel.strip(), heading.strip()


def _hand_over(kit: Kit, stage: Stage) -> tuple:
    handed, missing = [], []
    for ref in stage.manual:
        rel, heading = _split_ref(ref)
        path, text = _read_bound(kit, rel)
        if path is None:
            missing.append({"ref": ref, "why": f"{rel} isn't in this kit's folders here." + _left_out_note(kit, [rel])})
            continue
        if text is not None and _sealed(text):
            missing.append({"ref": ref, "why": SEALED_DRAFT.format(rel=rel), "sealed": True})
            continue
        body = None if text is None else _section(text, heading)
        if body is None:
            missing.append({"ref": ref, "why": "that section can't be read here. The guide may still be sealed: "
                                               "the owner opens it with `coreforged-mcp claim`."})
            continue
        if len(body) > MAX_SECTION_CHARS:
            body = body[:MAX_SECTION_CHARS] + f"\n[cut here: the rest is in {rel}]"
        handed.append({"ref": ref, "text": body, "sha256": hashlib.sha256(body.encode("utf-8")).hexdigest()})
    return handed, missing


# --- the state: one record per boxed stage, in the kit's journey file ---

def _entry(state: dict, stage_id: str) -> dict:
    boxes = state.get(STATE_KEY)
    entry = boxes.get(stage_id) if isinstance(boxes, dict) else None
    return entry if isinstance(entry, dict) else {}


def _has_receipt(entry: dict) -> bool:
    receipt = entry.get("receipt")
    return (isinstance(receipt, dict) and isinstance(receipt.get("id"), str) and bool(receipt["id"])
            and isinstance(receipt.get("at"), str) and isinstance(receipt.get("sections"), dict)
            and bool(receipt["sections"]))


def _bound(entry: dict) -> bool:
    """A recorded pass that follows a recorded receipt: it names that receipt and was made at or after it."""
    if not _has_receipt(entry):
        return False
    passed = entry.get("pass")
    return (isinstance(passed, dict) and passed.get("receipt") == entry["receipt"]["id"]
            and isinstance(passed.get("at"), str) and passed["at"] >= entry["receipt"]["at"])


def _current_sections(kit: Kit, stage_id: str) -> dict | None:
    """The hash of each manual section the box would hand over now, by reference, or None when the stage or its
    manual can't be read. A receipt matches the manual when its hashes are these."""
    stage, _why = load_stage(kit, stage_id)
    if stage is None:
        return None
    handed, _missing = _hand_over(kit, stage)
    return {item["ref"]: item["sha256"] for item in handed} or None


def _receipt_is_current(kit: Kit, stage_id: str, entry: dict) -> bool:
    """Whether the receipt's hashes are those of the manual as it is now. A manual that can't be read now matches
    nothing, and a section that has gone or come since the receipt makes it differ."""
    current = _current_sections(kit, stage_id)
    if current is None or not _has_receipt(entry) or current != entry["receipt"]["sections"]:
        return False
    receipt, stage = entry["receipt"], load_stage(kit, stage_id)[0]
    return stage is not None and isinstance(receipt.get("source"), dict) and receipt.get("checklist") == stage.checklist_sha


def _released(kit: Kit, stage_id: str, entry: dict) -> bool:
    """A pass counts only when it follows its receipt and that receipt matches the manual as it is now."""
    return _bound(entry) and _receipt_is_current(kit, stage_id, entry)


def _write_entry(kit: Kit, stage_id: str, change: Callable) -> str | None:
    """Apply ``change(entry)`` to the stage's record inside the journey file's lock. None, or why it wasn't written."""
    from coreforged_mcp.cfmcp_gate import update_journey
    outcome: dict = {}

    def apply(state: dict) -> dict:
        if not state.get("version"):
            outcome["why"] = "Journey not started. Run discovery first."
            return state
        boxes = state.get(STATE_KEY)
        if not isinstance(boxes, dict):
            boxes = state[STATE_KEY] = {}
        entry = boxes.get(stage_id)
        if not isinstance(entry, dict):
            entry = boxes[stage_id] = {}
        why = change(entry)
        if why:
            outcome["why"] = why
        return state

    update_journey(kit.journey_path, apply)
    return outcome.get("why")


def _call(kit: Kit, stage_id: str, action: str) -> str:
    extra = ", output=<your work>" if action == "check" else ""
    return f"{TOOL_NAME}(kit='{kit.name}', stage='{stage_id}', action='{action}'{extra})"


def view(kit: Kit, stage_id: str, state: dict) -> dict:
    """Where a boxed stage stands and the one call to make next. Nothing of the manual, and nothing of the stages
    after it: this is what a kit's status shows. A receipt that doesn't match the manual as it is now is stale: its
    work, passed or not, was checked against another manual."""
    entry = _entry(state, stage_id)
    if not _has_receipt(entry):
        return {"stage": stage_id, "state": "closed", "do": CLOSED_DO_DRAFT.format(call=_call(kit, stage_id, "open"))}
    if not _receipt_is_current(kit, stage_id, entry):
        now = _source(kit, load_stage(kit, stage_id)[0])
        was = _was_other_copy(entry, now)
        if was:
            return {"stage": stage_id, "state": "stale", "receipt_read_from": was, "source": now,
                    "do": STALE_OTHER_DO_DRAFT.format(was=was["folder"], now=now["folder"], call=_call(kit, stage_id, "open"))}
        if _older_receipt(entry):
            return {"stage": stage_id, "state": "stale", "older_receipt": True,
                    "do": STALE_UNBOUND_DO_DRAFT.format(call=_call(kit, stage_id, "open"))}
        return {"stage": stage_id, "state": "stale", "do": STALE_DO_DRAFT.format(call=_call(kit, stage_id, "open"))}
    if _bound(entry):
        return {"stage": stage_id, "state": "passed", "do": PASSED_DO_DRAFT}
    last = entry.get("last_check")
    if isinstance(last, dict) and isinstance(last.get("missing"), list):
        return {"stage": stage_id, "state": "missed", "missing": [str(m) for m in last["missing"]][:20],
                "do": MISSED_DO_DRAFT.format(call=_call(kit, stage_id, "check"))}
    return {"stage": stage_id, "state": "open", "do": OPEN_DO_DRAFT.format(call=_call(kit, stage_id, "check"))}


def _wants_ledger(stage: Stage) -> bool:
    return any(item.check == "ledger" for item in stage.items)


def _why_unreadable(error: Exception) -> str:
    return (str(error).strip() or error.__class__.__name__)[:1200]


def _ledger_moved(kit: Kit, stage_id: str, state: dict) -> dict | None:
    """None, or what the advance returns for a step whose plan passed before the kit's ledger gained an entry the plan must cite: the ledger as it stands now against the ids the pass was recorded with. A ledger
    that can't be read holds the advance too."""
    stage, _why = load_stage(kit, stage_id)
    if stage is None or not _wants_ledger(stage):
        return None
    try:
        now = kit.ledger(stage_id, state)
    except Exception as e:
        return {"error": LEDGER_UNREADABLE_DRAFT.format(why=_why_unreadable(e)), "stage_box": {"stage": stage_id, "state": "missed", "missing": ["ledger"]},
                "hint": f"Once the ledger reads, call {_call(kit, stage_id, 'check')} again."}
    recorded = _entry(state, stage_id).get("pass") or {}
    before = {str(item) for item in (recorded.get("ledger") or [])}
    new = [str(item) for item in (now or []) if str(item) not in before]
    if not new:
        return None
    # a pass with no "ledger" in it is one an older DAM recorded: it kept no ids, so what was confirmed after the pass can't be told from what was confirmed before it
    return {"error": (LEDGER_MOVED_DRAFT if "ledger" in recorded else LEDGER_OLDER_DRAFT).format(stage=stage_id, ids=", ".join(new), them="it" if len(new) == 1 else "them"),
            "stage_box": {"stage": stage_id, "state": "missed", "missing": ["ledger"], "missing_ids": new, "do": MISSED_DO_DRAFT.format(call=_call(kit, stage_id, "check"))},
            "hint": f"Call {_call(kit, stage_id, 'check')} again with the plan citing {', '.join(new)}."}


def refusal(kit: Kit, stage_id: str, state: dict) -> dict | None:
    """What a kit's advance returns for a boxed step whose work hasn't passed the box, or None for a step that isn't
    boxed or has been released: its pass follows a receipt that matches the manual as it is now. It reads the state
    it is given and the manual's files, and takes no lock, so advance can call it holding the journey's."""
    if stage_id not in kit.boxed:
        return None
    shown = view(kit, stage_id, state)
    if shown["state"] == "passed":
        return _ledger_moved(kit, stage_id, state)
    return {
        "error": ((STALE_OTHER_ERROR_DRAFT.format(stage=stage_id, was=shown["receipt_read_from"]["folder"], now=shown["source"]["folder"])
                   if shown.get("receipt_read_from")
                   else (STALE_UNBOUND_ERROR_DRAFT if shown.get("older_receipt") else STALE_ERROR_DRAFT).format(stage=stage_id))
                  if shown["state"] == "stale"
                  else f"Step {stage_id} runs in the stage box, and its work hasn't passed the box yet."),
        "stage_box": shown,
        "hint": f"Call {_call(kit, stage_id, 'open')} first. The box hands over the step's manual, checks the work "
                f"against it, and releases the step only on a pass.",
    }


# --- open ---

def open_stage(kit: Kit, stage_id: str) -> dict:
    stage, why = load_stage(kit, stage_id)
    if stage is None:
        return {"error": why}
    from coreforged_mcp.cfmcp_gate import read_journey
    state = read_journey(kit.journey_path)
    if not state.get("version"):
        return {"error": "Journey not started. Run discovery first."}
    waits = [str(step) for step in kit.unmet(stage_id, state)]
    if waits:
        return {"error": f"Step {stage_id} comes after steps {waits}, which aren't done yet. The box hands over a "
                         f"step's manual when the journey reaches the step.", "waiting_on": waits}
    handed, missing = _hand_over(kit, stage)
    if not handed:
        sealed = [m for m in missing if m.get("sealed")]
        why = (sealed[0]["why"] if sealed and len(sealed) == len(missing)
               else "This step's manual can't be read here, so the step stays closed." + (_way_back(kit) if kit.signed is not None else ""))
        return {"error": why, "not_found": missing}
    source = _source(kit, stage)
    result = {"stage": stage_id, "title": stage.title, "output_wanted": stage.output,
              "manual": handed, "not_found": missing, "source": source}
    left = _unbound_files(kit, list(kit.checklists) + [_split_ref(ref)[0] for ref in stage.manual]) if kit.signed is not None else []
    if left:
        result["ignored_files"] = left
    if kit.ignored:
        result["ignored"] = _ignored(kit)
        result["ignored_note"] = _ignored_note(kit).strip()
    if missing:
        result["note"] = "Part of the manual isn't here. Tell the owner which part, and use what was handed over."
    if _released(kit, stage_id, _entry(state, stage_id)):
        result.update(opened=True, passed=True, already_passed=True,
                      next="This step's work has already passed the box. The manual is here to read again.")
        return result
    receipt_at = _now()
    sections = {item["ref"]: item["sha256"] for item in handed}
    receipt_id = hashlib.sha256(
        (stage_id + receipt_at + "".join(sorted(sections.values()))).encode("utf-8")).hexdigest()[:16]

    def record(entry: dict):
        entry["receipt"] = {"id": receipt_id, "at": receipt_at, "sections": sections, "checklist": stage.checklist_sha,
                            "source": {"read": source.get("read"), "folder": source.get("folder")}}
        entry.pop("last_check", None)
        entry.pop("pass", None)  # a pass that follows no receipt of this record is not a pass

    failed = _write_entry(kit, stage_id, record)
    if failed:
        return {"error": failed}
    result.update(opened=True, receipt={"id": receipt_id, "at": receipt_at, "sections": list(sections)},
                  next=OPEN_NEXT_DRAFT.format(call=_call(kit, stage_id, "check")))
    return result


# --- check ---

_TAB_HEAD = re.compile(r"^#{1,6}[ \t]+(?:\*\*|__)?(?:tab|page|chapter)\b[ \t]*#?\d*[ \t]*[:–—-]?[ \t]*(?P<name>.*)$",
                       re.IGNORECASE)
_TAB_LINE = re.compile(r"^[ \t]{0,3}(?:[-*+][ \t]+|\d{1,2}[.)][ \t]+)?(?:\*\*|__)?(?:tab|page|chapter)\b[ \t]*#?\d*[ \t]*"
                       r"[:–—-][ \t]*(?P<name>.*)$", re.IGNORECASE)


def _tabs(text: str) -> list:
    """(name, section) for each tab the output sets out: a heading or list line that starts with Tab, Page or
    Chapter and names it, in 60 characters or fewer. A long line that merely starts with the word is prose."""
    lines = text.split("\n")
    heads = []
    for number, line in enumerate(lines):
        found = _TAB_HEAD.match(line) or _TAB_LINE.match(line)
        if not found:
            continue
        name = found.group("name").strip().strip("*_`#:–—- \t")
        if len(name) <= 60 and name:
            heads.append((number, name))
    sections = []
    for index, (number, name) in enumerate(heads[:MAX_TABS]):
        end = heads[index + 1][0] if index + 1 < len(heads) else len(lines)
        sections.append((name, "\n".join(lines[number:end])))
    return sections


def _meets(item: Item, text: str) -> bool:
    if item.needs_all and not all(pattern.search(text) for pattern in item.needs_all):
        return False
    return not item.marks or any(pattern.search(text) for pattern in item.marks)


def _uncited(ids, output: str) -> list:
    """The ids, of those the kit's ledger says are open, that the output never names. An id counts only as a whole word, so it is never found inside a longer one."""
    return [entry_id for entry_id in ids if not re.search(r"(?<![0-9A-Za-z])" + re.escape(str(entry_id)) + r"(?![0-9A-Za-z])", output, re.IGNORECASE)]


def evaluate(stage: Stage, output: str, ledger=None) -> dict:
    """The stage's list against an output: {"passed", "count", "missing"}, and "notes" when a check passed for want of anything to check. Each miss gives the point, what it needs,
    the tabs that lack it, the ledger ids it never cites, and where the manual covers it. ``ledger`` is what the kit's ledger says is open (a list of ids), or None for no ledger."""
    tabs = _tabs(output)
    sections = tabs or [("(no tab sections found)", output)]
    missing = []
    notes: list = []
    for item in stage.items:
        lacking: list = []
        uncited: list = []
        if item.check == "tabs":
            met = bool(tabs)
        elif item.check == "ledger":
            if ledger is None:
                notes.append(LEDGER_NONE_DRAFT)
            elif not ledger:
                notes.append(LEDGER_EMPTY_DRAFT)
            uncited = _uncited(ledger or (), output)
            met = not uncited
        elif item.scope == "tab":
            lacking = [name for name, body in sections if not _meets(item, body)]
            met = not lacking
        else:
            met = _meets(item, output)
        if not met:
            miss = {"id": item.id, "needs": item.needs, "see": list(item.see)}
            if lacking:
                miss["missing_in"] = lacking[:12]
            if uncited:
                miss["missing_ids"] = uncited
            missing.append(miss)
    return {"passed": not missing, "count": len(stage.items), "missing": missing, **({"notes": notes} if notes else {})}


def _output_text(kit: Kit, output: str, output_path: str) -> tuple:
    if output and output_path:
        return None, "Give the work as output or as output_path, not both."
    if output:
        if len(output) > MAX_OUTPUT_CHARS:
            return None, f"That output is longer than {MAX_OUTPUT_CHARS} characters. Check a shorter version."
        return output.replace("\r\n", "\n"), None
    if not output_path:
        return None, "Pass the work: its text as output, or a text file in the kit's own folder as output_path."
    for root in kit.data_roots:
        if not root:
            continue
        base = os.path.realpath(root)
        path = os.path.realpath(output_path if os.path.isabs(output_path) else os.path.join(base, output_path))
        if not _inside(base, path) or not os.path.isfile(path):
            continue
        if not path.lower().endswith(OUTPUT_SUFFIXES):
            return None, f"Only text files are checked ({', '.join(OUTPUT_SUFFIXES)})."
        text = _read_text(path, MAX_OUTPUT_CHARS * 4)
        if text is None or len(text) > MAX_OUTPUT_CHARS:
            return None, f"That file is longer than {MAX_OUTPUT_CHARS} characters, or can't be read."
        return text, None
    return None, "That file isn't in the kit's own folder. Put the work there, or pass its text as output."


def check_stage(kit: Kit, stage_id: str, output: str = "", output_path: str = "") -> dict:
    stage, why = load_stage(kit, stage_id)
    if stage is None:
        return {"error": why}
    from coreforged_mcp.cfmcp_gate import read_journey
    state = read_journey(kit.journey_path)
    if not state.get("version"):
        return {"error": "Journey not started. Run discovery first."}
    if not _has_receipt(_entry(state, stage_id)):
        return {"error": f"Open the step first. The box checks work against the manual it has handed over, and "
                         f"nothing has been handed over for step {stage_id}.", "do": _call(kit, stage_id, "open")}
    held = _entry(state, stage_id)
    if not _receipt_is_current(kit, stage_id, held):  # the receipt is for a manual that has since changed
        now = _source(kit, stage)
        was = _was_other_copy(held, now)
        if was:
            return {"error": STALE_OTHER_DRAFT.format(was=was["folder"], now=now["folder"], call=_call(kit, stage_id, "open")),
                    "do": _call(kit, stage_id, "open"), "source": now, "receipt_read_from": was}
        text_of = STALE_UNBOUND_DRAFT if _older_receipt(held) else STALE_DRAFT
        return {"error": text_of.format(call=_call(kit, stage_id, "open")), "do": _call(kit, stage_id, "open"), "source": now}
    receipt_id = held["receipt"]["id"]
    text, why = _output_text(kit, output, output_path)
    if text is None:
        return {"error": why}
    cited = None
    if _wants_ledger(stage):
        try:
            cited = kit.ledger(stage_id, state)
        except Exception as e:  # a ledger that can't be read is not an empty one: the check refuses, and records nothing
            return {"error": LEDGER_UNREADABLE_DRAFT.format(why=_why_unreadable(e))}
    result = evaluate(stage, text) if cited is None else evaluate(stage, text, cited)
    source = _source(kit, stage)
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    at = _now()

    def record(entry: dict):
        if not _has_receipt(entry) or entry["receipt"]["id"] != receipt_id:
            return REOPENED_DRAFT
        if result["passed"]:
            entry["pass"] = {"at": at, "receipt": entry["receipt"]["id"], "output_sha256": digest,
                             "chars": len(text), "points": result["count"], **({"ledger": None if cited is None else [str(item) for item in cited]} if _wants_ledger(stage) else {})}
            entry.pop("last_check", None)
        else:
            entry["last_check"] = {"at": at, "missing": [miss["id"] for miss in result["missing"]]}

    failed = _write_entry(kit, stage_id, record)
    if failed:
        return {"error": failed}
    if result["passed"]:
        return {"stage": stage_id, "title": stage.title, "passed": True, "checked": result["count"],
                "tell_the_owner": PASS_LINE_DRAFT.format(title=stage.title, count=result["count"]),
                "next": f"Passed. Step {stage_id} can advance once its own work is done.", "source": source, **({"notes": result["notes"]} if result.get("notes") else {})}
    cover: list = []
    for miss in result["missing"]:
        cover.extend(ref for ref in miss["see"] if ref not in cover)
    return {"stage": stage_id, "title": stage.title, "passed": False, "checked": result["count"],
            "missing": result["missing"], "go_back_to": cover, "next": MISS_NEXT_DRAFT, "source": source, **({"notes": result["notes"]} if result.get("notes") else {})}


def status_of(kit: Kit, stage_id: str) -> dict:
    from coreforged_mcp.cfmcp_gate import read_journey
    state = read_journey(kit.journey_path)
    if not state.get("version"):
        return {"error": "Journey not started. Run discovery first."}
    shown = view(kit, stage_id, state)
    shown.setdefault("source", _source(kit, load_stage(kit, stage_id)[0]))
    if kit.ignored:
        shown["ignored"] = _ignored(kit)
    return shown


# --- the tool ---

TOOL_DOC = (
    "The stage box. A kit boxes a step so its work follows the product's own guide. Run it before you build anything "
    "for a boxed step. action='open' hands over the step's part of the guide and records that you were given it. "
    "action='check' takes your work as output (its text) or output_path (a text file in the kit's own folder) and "
    "checks it against the step's 'done when' list: it passes, or it names each point that's missing and the guide "
    "section that covers it, and you go back to that section. action='status' says where the step stands. The kit's "
    "advance refuses a boxed step until its work has passed. The check never looks at what the owner said."
)


NO_BOX_DRAFT = ("No kit by that name that has a stage box is docked or installed here. Check the kit's name, and that its current release is "
                "installed (coreforged-mcp install-plugin <the kit's .zip>) and docked: quit your AI app and open it again.")
OLDER_DOCKED_DRAFT = ("The copy of {kit} this gateway docked has no stage box, but the copy installed on this computer has one: it was installed "
                      "after the gateway docked. Quit your AI app and open it again, so the gateway docks the installed copy, then call the "
                      "box again. Until then the docked copy can't be trusted to hold a boxed step.")


def _installed_journey(plugin: str):
    """The journey of the copy of ``plugin`` installed in the buyer's home, or None; it never raises."""
    try:
        from coreforged_mcp.cfmcp_gate import installed_journey
        return installed_journey(plugin)
    except Exception:
        return None


def _step_id(stage: object) -> str:
    return re.sub(r"^(?:step|s)[\s-]*", "", str(stage or "").strip(), flags=re.IGNORECASE).upper()


def _resolve(name: object):
    from coreforged_mcp.cfmcp_gate import gate_kit
    return gate_kit(name)


def run(kit: object, stage: object, action: object = "open", output: object = "", output_path: object = "",
        *, resolve: Callable | None = None) -> dict:
    """The tool's body. ``kit`` is a kit's plugin name or its principal (digital-analytics or dam), as the gateway's
    other tools take it. Every argument may be a payload's, so none is trusted."""
    act = str(action or "open").strip().lower()
    if act not in ACTIONS:
        return {"error": f"Unknown action {action!r}. Use one of: {', '.join(ACTIONS)}."}
    found = (resolve or _resolve)(kit)
    make = getattr(found[1] if found else None, "stage_box", None)
    if not callable(make):
        plugin = getattr(found[0], "plugin", None) if found else None
        if isinstance(plugin, str) and callable(getattr(_installed_journey(plugin), "stage_box", None)):
            return {"error": OLDER_DOCKED_DRAFT.format(kit=plugin)}  # the installed copy has a box, and the one that docked has none
        return {"error": NO_BOX_DRAFT}
    try:
        box = make()
    except Exception:
        return {"error": "That kit's stage box couldn't be set up."}
    step = _step_id(stage)
    if step not in box.boxed:
        return {"error": f"Step {step or stage!r} isn't boxed. The boxed steps are: {', '.join(box.boxed)}."}
    if act == "open":
        return open_stage(box, step)
    if act == "check":
        return check_stage(box, step, output if isinstance(output, str) else "",
                           output_path if isinstance(output_path, str) else "")
    return status_of(box, step)
