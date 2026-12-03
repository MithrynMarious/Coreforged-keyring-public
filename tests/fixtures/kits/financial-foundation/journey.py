"""Financial Foundation's guided setup: 11 steps, kept in the buyer's own journey file. The FoundryLine's journey
station writes this file from the spec, so change the spec and stamp again, not this file. The journey file also keeps
the guide's section marks (done, partly done or skipped), which the guide line reads.

A step completes once the steps it depends on are done. A human step also needs the human's own words as proof. Nothing
else holds a step back: Financial Foundation proposes, and the human decides.

Module-level code only builds tables (no I/O at import), so the structure gate can load this file on its own.
"""

import json
import os
import re
import tempfile
from datetime import datetime, timezone
NO_GATEWAY_SAID = "The owner's answers can't be read until the gateway is installed. Install the gateway and load this kit with it (INSTALL.md)."
try:
    from coreforged_mcp.cfmcp_buyer import BUYER_SOURCES, buyer_answer
    from coreforged_mcp.cfmcp_gate import Check, Gate, validate_gates
    GATEWAY_HERE = True
except ModuleNotFoundError as missing:
    if missing.name != "coreforged_mcp":  # a gateway is installed but a part of it is not: that stays an error
        raise
    GATEWAY_HERE = False
    BUYER_SOURCES = ()

    class Check:  # stands in for the gateway's, so the tables below still build
        def __init__(self, **fields):
            self.__dict__.update(fields)

    Gate = Check

    def validate_gates(gates):  # no gateway to check them against
        return None

    def buyer_answer(product, document, key):  # nothing of the owner's can be read, so every gated question looks open
        return None


NAME = 'Financial Foundation'
JOURNEY_PATH = os.path.join(os.path.expanduser("~"), ".coreforged", 'financial-foundation', "journey.json")
OUTLINE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "guide_outline.json")

STEPS = {'1': 'The financial interview',
 '2': 'Story 1.1: The Four Stories',
 '3': 'Story 1.2: The Source Document Inventory',
 '4': 'Story 2.1: The Balance Sheet',
 '5': 'Story 2.2: The P&L Statement',
 '6': 'Story 2.3: The Invoice Ledger',
 '7': 'Story 2.4: The Cash Flow Forecast',
 '8': 'Story 3.1: The Stress Test',
 '9': 'Story 3.2: The Loan Readiness Package',
 '10': 'The monthly close day is chosen',
 '11': 'Sign-off: the owner has reviewed what was set up and says it is right'}
STEP_DEPENDS = {'2': ['1'],
 '3': ['2'],
 '4': ['3'],
 '5': ['4'],
 '6': ['5'],
 '7': ['6'],
 '8': ['7'],
 '9': ['8'],
 '10': ['9'],
 '11': ['1', '2', '3', '4', '5', '6', '7', '8', '9', '10']}
HUMAN_STEPS = {'1': "the owner's own words, after hearing the recorded answers read back, saying they are right or what to "
      'change',
 '2': "the owner's own answer to blank 1, in their own words, not copied from their site and not filled in by the "
      'agent',
 '3': "the owner's own answer to blank 2, in their own words, not copied from their site and not filled in by the "
      'agent',
 '4': "the owner's own answer to blank 4, in their own words, not copied from their site and not filled in by the "
      'agent',
 '5': "the owner's own answer to blank 5, in their own words, not copied from their site and not filled in by the "
      'agent',
 '6': "the owner's own answer to blank 6, in their own words, not copied from their site and not filled in by the "
      'agent',
 '7': "the owner's own answer to blank 7, in their own words, not copied from their site and not filled in by the "
      'agent',
 '8': "the owner's own words in two parts: what the worst case showed, and what they will do about it",
 '9': "the owner's own answer to blank 3, in their own words, not copied from their site and not filled in by the "
      'agent',
 '11': "the owner's own words, not the agent's, saying they reviewed what was set up and that it is right"}  # the steps that need the human's own words, and what those words must say
STEP_TYPES = {'1': 'human',
 '2': 'human',
 '3': 'human',
 '4': 'human',
 '5': 'human',
 '6': 'human',
 '7': 'human',
 '8': 'human',
 '9': 'human',
 '10': 'agent',
 '11': 'human'}  # human or agent: plugin.json's structure block says the same
SIGN_OFF_STEP = '11'  # the step that closes the journey: only the human's own words can finish it
STEP_PATHS = {}  # steps on a route family that Discovery can block
PHASES = [{'name': 'Phase 1: Discovery',
  'slug': 'discovery',
  'steps': [{'number': 1,
             'title': 'The financial interview',
             'type': 'human_llm',
             'acceptance': 'Every discovery answer is recorded (ff_journey_status lists nothing unanswered), and '
                           'ff_journey_advance accepts step 1'},
            {'number': 2,
             'title': 'Story 1.1: The Four Stories',
             'type': 'human_llm',
             'acceptance': "The story's three tasks are done, the owner's entity record is written on their yes, "
                           "and blank 1 holds the owner's own answer"},
            {'number': 3,
             'title': 'Story 1.2: The Source Document Inventory',
             'type': 'human_llm',
             'acceptance': "The story's five tasks are done, the inventory is final on the owner's yes, and blank "
                           "2 holds the owner's own answer"}]},
 {'name': 'Phase 2: The Build',
  'slug': 'build',
  'steps': [{'number': 4,
             'title': 'Story 2.1: The Balance Sheet',
             'type': 'human_llm',
             'acceptance': "The story's four tasks are done, equity built from its parts matches assets minus "
                           "liabilities, the balance sheet is final on the owner's yes, and blank 4 holds the "
                           "owner's own answer"},
            {'number': 5,
             'title': 'Story 2.2: The P&L Statement',
             'type': 'human_llm',
             'acceptance': "The story's five tasks are done, the profit and loss is final on the owner's yes, no "
                           "loan principal is in the costs, and blank 5 holds the owner's own answer"},
            {'number': 6,
             'title': 'Story 2.3: The Invoice Ledger',
             'type': 'human_llm',
             'acceptance': "The story's five tasks are done, the ledger is final on the owner's yes, and blank 6 "
                           "holds the owner's own answer [needs his yes]"},
            {'number': 7,
             'title': 'Story 2.4: The Cash Flow Forecast',
             'type': 'human_llm',
             'acceptance': "The story's five tasks are done, the forecast is final on the owner's yes, and blank 7 "
                           "holds the owner's own answer"}]},
 {'name': 'Phase 3: Readiness',
  'slug': 'readiness',
  'steps': [{'number': 8,
             'title': 'Story 3.1: The Stress Test',
             'type': 'human_llm',
             'acceptance': "The story's four tests are run, the stress file is final on the owner's yes, and every "
                           'result names who decides'},
            {'number': 9,
             'title': 'Story 3.2: The Loan Readiness Package',
             'type': 'human_llm',
             'acceptance': "The story's four tasks are done, the package is final on the owner's yes, every gap is "
                           "named with who closes it, and blank 3 holds the owner's own answer"}]},
 {'name': 'The monthly close',
  'slug': 'month-close',
  'steps': [{'number': 10,
             'title': 'The monthly close day is chosen',
             'type': 'llm',
             'acceptance': "The owner's chosen day is set with ff_monthly, the owner has said yes or no to the "
                           'reminder and been told how to run /month-close each month, and the summary is '
                           'written'}]},
 {'name': 'Sign-off',
  'slug': 'sign-off',
  'steps': [{'number': 11,
             'title': 'Sign-off: the owner has reviewed what was set up and says it is right',
             'type': 'human',
             'acceptance': "the owner's own words, not the agent's, saying they reviewed what was set up and that "
                           'it is right'}]}]
SECTION_STATUSES = ("done", "partly done", "skipped")  # what a section can be marked: "next" and "later" are the guide line's

# Discovery, when the spec puts it in a tool. All empty when step 1 is the discovery step.
DISCOVER_TOOL = 'ff_journey_discover'
DISCOVERY_STEP = '1'
DISCOVERY_FIELDS = ('business_type',
 'entity_formed',
 'financial_statements',
 'seeking_funding',
 'tax_classification',
 'accounting_basis',
 'records_state',
 'earlier_names',
 'test_mode')
DISCOVERY_CHOICES = {'business_type': ['lead_gen', 'ecommerce', 'app'],
 'entity_formed': ['yes', 'no'],
 'financial_statements': ['yes', 'no'],
 'seeking_funding': ['yes', 'no'],
 'tax_classification': ['sole_prop', 'partnership', 's_corp', 'c_corp', 'unsure'],
 'accounting_basis': ['cash', 'accrual', 'unsure'],
 'records_state': ['organized', 'scattered', 'thin'],
 'earlier_names': ['yes', 'no'],
 'test_mode': ['test', 'real']}  # fields answered from a fixed set
DISCOVERY_ALIASES = {'business_type': {'lead_gen': 'lead_gen',
                   'lead_generation': 'lead_gen',
                   'ecommerce': 'ecommerce',
                   'e_commerce': 'ecommerce',
                   'app': 'app',
                   'an_app': 'app'},
 'entity_formed': {'yes': 'yes', 'no': 'no', 'no,_not_yet': 'no'},
 'financial_statements': {'yes': 'yes', 'no': 'no', 'no,_not_yet': 'no'},
 'seeking_funding': {'yes': 'yes', 'no': 'no', 'no,_or_not_yet': 'no'},
 'tax_classification': {'sole_prop': 'sole_prop',
                        'sole_proprietor,_or_a_one_owner_llc_taxed_like_one': 'sole_prop',
                        'partnership': 'partnership',
                        'partnership,_or_an_llc_with_more_than_one_owner_taxed_like_one': 'partnership',
                        's_corp': 's_corp',
                        's_corporation': 's_corp',
                        'c_corp': 'c_corp',
                        'c_corporation': 'c_corp',
                        'unsure': 'unsure',
                        'not_sure': 'unsure'},
 'accounting_basis': {'cash': 'cash',
                      "when_i'm_paid": 'cash',
                      'accrual': 'accrual',
                      'when_i_send_the_invoice': 'accrual',
                      'unsure': 'unsure',
                      'not_sure': 'unsure'},
 'records_state': {'organized': 'organized',
                   'in_accounting_software,_or_one_organized_set_of_files': 'organized',
                   'scattered': 'scattered',
                   'spread_across_email,_folders_and_card_statements': 'scattered',
                   'thin': 'thin',
                   'very_little_is_written_down': 'thin'},
 'earlier_names': {'yes': 'yes', 'no': 'no'},
 'test_mode': {'test': 'test', 'yes,_test_mode': 'test', 'real': 'real', 'no,_real_figures_only': 'real'}}  # what each choice's value and label read as, so either is accepted
DISCOVERY_PATHS = {'business_type': {'lead_gen': ['lead_gen'], 'ecommerce': ['ecommerce'], 'app': ['app']},
 'entity_formed': {'yes': ['entity_formed'], 'no': ['entity_new']},
 'financial_statements': {'yes': ['statements'], 'no': ['no_statements']},
 'seeking_funding': {'yes': ['funding'], 'no': ['no_funding']},
 'tax_classification': {'sole_prop': ['tax_sole'],
                        'partnership': ['tax_partnership'],
                        's_corp': ['tax_s_corp'],
                        'c_corp': ['tax_c_corp'],
                        'unsure': ['tax_unsure']},
 'accounting_basis': {'cash': ['basis_cash'], 'accrual': ['basis_accrual'], 'unsure': ['basis_unsure']},
 'records_state': {'organized': ['records_ready'], 'scattered': ['records_scattered'], 'thin': ['records_thin']},
 'earlier_names': {'yes': ['lineage'], 'no': []},
 'test_mode': {'test': [], 'real': []}}  # the paths each choice opens
LIST_FIELDS = ()  # free-text fields kept as lists
NONE_ALLOWED = ()  # list fields where "none" is a real answer
_YES_NO = {"y": "yes", "true": "yes", "n": "no", "false": "no"}
_NONE_WORDS = {"none", "n/a", "na", "no"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class JourneyFileDamaged(Exception):
    """The journey file is there but can't be trusted: it is cut short, isn't JSON, or has a part of the wrong kind. It is
    never taken for a journey that hasn't started, and nothing writes over it."""


def _damaged(why: str) -> JourneyFileDamaged:
    return JourneyFileDamaged(f"{NAME}'s journey file is damaged ({why}). It's at {JOURNEY_PATH}. "
                              "The owner can re-download the product using the link in their email. "
                              "If the problem persists, tell them to contact corporate@coreforged.com for customer service.")


def _read() -> dict:
    """The journey file as a dict. A file that isn't there is a journey that hasn't started. A file that is there but can't
    be read, or has a part of the wrong kind, raises JourneyFileDamaged."""
    try:
        with open(JOURNEY_PATH, encoding="utf-8") as f:
            state = json.load(f)
    except FileNotFoundError:
        return {"steps": {}}
    except (OSError, ValueError, RecursionError) as error:
        raise _damaged("it can't be read") from error
    if not isinstance(state, dict):
        raise _damaged("it isn't a record of the journey")
    for key, kind in (("steps", dict), ("discovery", dict), ("sections", dict), ("log", list),
                      ("active_paths", list), ("blocked_paths", list)):
        if key in state and not isinstance(state[key], kind):
            raise _damaged(f"its {key} part is the wrong kind")
    if not all(isinstance(record, dict) for record in state.get("steps", {}).values()):
        raise _damaged("a step's record is the wrong kind")
    if isinstance(state.get("discovery"), dict):  # the owner's answers are in the owner's file: a copy left here is dropped
        state["discovery"] = {f: a for f, a in state["discovery"].items() if f not in QUESTIONS}
    return state


def _write(state: dict) -> None:
    """Write the journey file whole: a temporary file in the same folder, then a replace, so a crash never leaves
    half a file."""
    _note_sign_off_wait(state)  # the journey file keeps a note of whether the sign-off was waiting on work
    folder = os.path.dirname(JOURNEY_PATH)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, JOURNEY_PATH)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    rebuild_page()


PAGE_NAME = "progress.html"  # the progress page, built beside the journey file by progress_page.py


def page_path() -> str:
    """Where the progress page is: beside the journey file."""
    return os.path.join(os.path.dirname(JOURNEY_PATH), PAGE_NAME)


def rebuild_page() -> None:
    """Rewrite the progress page from the journey file as it now stands. The journey's own write has already happened, so a page
    that can't be built changes neither the journey's answer nor its file: the last good page stays as it was."""
    try:
        import importlib.util
        found = importlib.util.spec_from_file_location("_journey_progress_page", os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "progress_page.py"))
        page = importlib.util.module_from_spec(found)
        found.loader.exec_module(page)
        page.build(JOURNEY_PATH)
    except Exception:
        pass


# [needs his yes] The sentences a reply gives about the progress page, drafts the writer's sheet has not seen: how to open it, that it could not
# be written, that the one there is the last written, and that the gateway is too old for it.
PAGE_OPEN_DRAFT = ("Your progress page is a file on this computer, and nothing opens it for you. Open it in the built-in browser or any browser, "
                   "and keep it open: {uri} {name} rewrites it on every step and gate check, so refresh it to see where the walk stands. "
                   "The CoreForged menu's \"Open its progress page\" opens the same file.")
PAGE_FAILED_DRAFT = ("{name} couldn't write your progress page this time ({why}). The step is recorded all the same. {name} tries again on "
                     "the next step or gate check.")
PAGE_STALE_DRAFT = ("{name} couldn't refresh your progress page this time ({why}), so the one you have is the last {name} wrote and may be "
                    "a step behind. The step is recorded all the same.")
PAGE_NEEDS_NEWER_GATEWAY = ("This kit's progress page needs a newer CoreForged gateway than the one running here, so {name} can't write "
                            "its send-off. Update the gateway, quit your AI app and open it again. The step is recorded all the same.")


def _page_lines(path, problem, status) -> dict:
    """What a reply says of the progress page: its file, how to open it and, when it couldn't be written, that the step is recorded all
    the same. The last page written stands while a new one can't be made."""
    from pathlib import Path
    kept = page_path()
    stale = path is None and os.path.isfile(kept)
    path = kept if stale else path
    why = problem or "unknown"  # the error's type name, so a missing file or a wrong call names itself
    if path is None:
        return {"progress_page_note": PAGE_FAILED_DRAFT.format(name=NAME, why=why)}
    lines = {"progress_page": path, "progress_page_open": PAGE_OPEN_DRAFT.format(name=NAME, uri=Path(path).resolve().as_uri())}
    if stale:
        lines["progress_page_note"] = PAGE_STALE_DRAFT.format(name=NAME, why=why)
    return lines


def _page_gateway_current() -> bool:
    """Whether the gateway running here draws the send-off this kit's page asks for. An older one has none, and the kit says so."""
    try:
        from coreforged_mcp import cfmcp_progress_page as shared
        return all(callable(getattr(shared, name, None)) for name in ("send_off_html", "help_html", "send_off_words_draft"))
    except Exception:
        return False


def _with_page(state: dict, status: dict) -> dict:
    """The status with the progress page's address in it, the page rewritten from the state the status was made from. A kit newer than its
    gateway says so in a note, whether or not the page could be written, and never leaves a silent null."""
    try:
        from coreforged_mcp.cfmcp_progress_page import with_page
    except ImportError:
        return {**status, "progress_page_note": PAGE_NEEDS_NEWER_GATEWAY.format(name=NAME)}
    reply = with_page({"__file__": __file__, "JOURNEY_PATH": JOURNEY_PATH, "_page_lines": _page_lines}, state, status)
    if not _page_gateway_current():
        reply = {**reply, "progress_page_note": PAGE_NEEDS_NEWER_GATEWAY.format(name=NAME)}
    return reply


def write_progress_page() -> dict:
    """Rewrite the progress page from the journey's record as it stands, writing nothing else, and say where it is. A journey not yet
    started has no page. A page that can't be written never changes the step: what comes back says so."""
    try:
        if not os.path.isfile(JOURNEY_PATH):
            return {}
        state = _read()
        if not isinstance(state, dict) or not state.get("version"):
            return {}
        return {key: value for key, value in _with_page(state, {"started": True}).items() if key.startswith("progress_page")}
    except Exception as error:
        return {"progress_page_note": PAGE_FAILED_DRAFT.format(name=NAME, why=type(error).__name__)}


def with_page_lines(reply):
    """A tool's reply with the progress page's lines in it, the page rewritten from the record the call just changed. A reply that isn't a
    dict comes back as it was."""
    return {**reply, **write_progress_page()} if isinstance(reply, dict) else reply


ADVANCE_TOOL = 'ff_journey_advance'  # the tool that finishes a step: the record's tool column
OWNER_WORDS_MAX = 1000  # characters of the owner's words that the record keeps in a yes; the journey file keeps them whole
RECORD_LINE = 8192  # the most bytes in one line of the record, its newline included


def _cut_words(words: str, room: int) -> str:
    """The owner's words as a yes keeps them: at most OWNER_WORDS_MAX characters and at most room bytes as the record writes them
    (JSON, where a character past plain ASCII takes 6 or 12 bytes), with ... where the rest was cut."""
    used, cut = 0, None
    for index, char in enumerate(words[:OWNER_WORDS_MAX]):
        used += len(json.dumps(char)) - 2
        if used > room - 3:
            cut = index
            break
    if cut is None and len(words) > OWNER_WORDS_MAX:
        cut = OWNER_WORDS_MAX
    return words if cut is None else words[:cut] + "..."


def _record_module():
    """The kit's record (record.py, beside this file), loaded by its path under a private name each time it is needed. Nothing here
    runs at import."""
    import importlib.util
    found = importlib.util.spec_from_file_location("_journey_record", os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "record.py"))
    module = importlib.util.module_from_spec(found)
    found.loader.exec_module(module)
    return module


def keep(*entries, page: bool = True) -> int:
    """Add entries, each a (kind, fields) pair, to the kit's record, in order, after the journey's own write. The record is extra: an
    entry it refuses, a record that can't be loaded and a disk that won't take the line each change neither the journey's answer nor
    its file. That entry is not written, the next one is tried and nothing more is said. Once an entry has gone in, the progress page
    is rewritten so that it lists what the record now holds. Returns how many went in."""
    kept = 0
    try:
        record = _record_module()
    except Exception:
        return 0
    for kind, fields in entries:
        try:
            record.append(kind, **fields)
            kept += 1
        except Exception:
            continue
    if kept and page:
        rebuild_page()
    return kept


def keep_step_done(step_id: str, state: dict, source: str = "agent") -> int:
    """After the journey's own write of a step done: a step_done entry, and, for a step that only the owner's own words finish, a
    yes with those words, in the form the journey's own log keeps them. source says where the yes came from: the gateway's channel
    when the owner gave it through a gate, agent when the owner's words came to the journey in the agent's call."""
    what = f"step {step_id} done: {STEPS[step_id]}"
    entries = [("step_done", {"what": what, "step": step_id, "tool": ADVANCE_TOOL})]
    if step_id in HUMAN_STEPS:
        done = state.get("steps", {}).get(step_id, {})
        words, day = str(done.get("proof") or ""), str(done.get("completed_at") or "")[:10]
        fields = {"what": what, "step": step_id, "tool": ADVANCE_TOOL, "source": source}
        bare = {"at": "0000-00-00T00:00:00+00:00", "kind": "yes", **fields, "owner_yes": f'"" ({day})'}
        words = _cut_words(words, RECORD_LINE - 1 - len(json.dumps(bare)))  # what is left of the line once the rest is in it
        entries.append(("yes", {**fields, "owner_yes": f'"{words}" ({day})'}))
    return keep(*entries)


GATE_TOOL = 'ff_gate_check'  # the gate tool: the record's tool column for a gate's assumption
FINAL_VERDICTS = ("pass", "refuse", "error")  # the verdicts the gateway keeps, as it keeps them: a not_yet is only a moment


def keep_assumption(gate_name, walked) -> int:
    """After the gateway has walked a gate for the owner: its stated assumption, the gateway's own sentence, as an assumption entry,
    for a walk that ended in a verdict. A walk that is still waiting, or didn't understand the owner, states no verdict, and the
    gateway keeps none either. Nothing is written when there is no sentence to keep. The gate tool rewrites the page after this."""
    if not isinstance(walked, dict) or walked.get("verdict") not in FINAL_VERDICTS:
        return 0
    said = walked.get("assumption")
    if not isinstance(said, str) or not said.strip():
        return 0
    fields = {"what": said.strip(), "gate": str(gate_name), "verdict": walked["verdict"], "tool": GATE_TOOL}
    if isinstance(walked.get("source"), str):
        fields["source"] = walked["source"]
    return keep(("assumption", fields), page=False)


def _excluded(step_id: str, state: dict) -> bool:
    """True if Discovery has blocked the route family this step belongs to."""
    path = STEP_PATHS.get(step_id)
    return bool(path and path in _routes(state)[1])


def _unanswered(discovery: dict) -> list:
    return [f for f in DISCOVERY_FIELDS if _open(f, discovery)]


def discovery_answer(field: str):
    """The recorded answer to one discovery question, or None if unanswered (or the journey file is damaged)."""
    if field in QUESTIONS:  # the owner's answer is the one in the owner's file, and the agent's copy never counts
        return _owner_answer(field)
    try:
        return _read().get("discovery", {}).get(field)
    except JourneyFileDamaged:
        return None


def get_status() -> dict:
    """Steps done of total, and the next step with any proof it needs."""
    try:
        state = _read()
    except JourneyFileDamaged as problem:
        return {"error": str(problem), "journey_file": JOURNEY_PATH}
    steps = state.get("steps", {})
    live = [s for s in STEPS if not _excluded(s, state)]
    done = [s for s in live if steps.get(s, {}).get("status") == "done"]
    upcoming = next((s for s in live if s not in done
                     and all(d in done or _excluded(d, state) for d in STEP_DEPENDS.get(s, []))), None)
    status = {
        "steps_done": len(done),
        "total_steps": len(live),
        "done": done,
        "next_step": upcoming,
        "next": STEPS.get(upcoming) if upcoming else None,
        "proof_needed": HUMAN_STEPS.get(upcoming) if upcoming else None,
        "journey_file": JOURNEY_PATH,
        "progress_page": page_path(),
    }
    if DISCOVERY_FIELDS:
        discovery = state.get("discovery", {})
        status.update({"started": bool(state.get("version")), "discovery": discovery,
                       "unanswered": _unanswered(discovery), "active_paths": _routes(state)[0],
                       "blocked_paths": _routes(state)[1]})
        status["waiting_on_owner"] = _waiting_on_owner()
        if not status["started"]:
            status["message"] = f"Journey not started. Run discovery first: record answers with {DISCOVER_TOOL}."
    status.update(_mode_lines())  # the owner's test mode, and what it left on record
    return status


# [needs his yes] The sentence the status gives when the owner's test-mode answer can't be read, a draft the writer's sheet has not seen.
MODE_UNKNOWN_DRAFT = "The owner's test-mode answer could not be read ({why}), so the mode is not known. No file is written until it can be read."


def _tools_common():
    """The kit's tools/_common.py, imported inside a package of its own made over this folder, so that its relative imports find the
    kit's own files. Nothing here runs at import."""
    import importlib
    import importlib.util
    import sys
    here = os.path.dirname(os.path.abspath(__file__))
    package = "_journey_plugin_package"
    if getattr(sys.modules.get(package), "__path__", None) != [here]:
        for loaded in [each for each in sys.modules if each == package or each.startswith(package + ".")]:
            del sys.modules[loaded]
        found = importlib.util.spec_from_loader(package, None, is_package=True)
        found.submodule_search_locations = [here]
        sys.modules[package] = importlib.util.module_from_spec(found)
    return importlib.import_module(package + ".tools._common")


def _mode_lines() -> dict:
    """The status's lines about the owner's test mode: the kit's tools give them (mode_lines). They are extra, and they fail closed:
    whatever stops them, the status says the mode is not known and never says real."""
    try:
        return _tools_common().mode_lines()
    except Exception as error:
        return {"mode": "unknown", "mode_note": MODE_UNKNOWN_DRAFT.format(why=type(error).__name__)}


_FILLER = 8  # letters and digits a proof can add to the step's own wording and still only be a copy of it


def _plain(text) -> str:
    """Letters and digits alone, in one case: what two wordings are compared on."""
    return re.sub(r"[\W_]+", "", str(text or "").casefold())


def _without_notes(text) -> str:
    """The text without its [bracketed notes], such as the marker a spec's words carry until they are approved."""
    return re.sub(r"\[[^\]]*\]", " ", str(text or ""))


def _repeats_requirement(step_id: str, proof: str) -> bool:
    """True if the proof only hands back the step's own wording: what the step asks for, its title, its acceptance
    sentence or the error that asks for the proof, give or take case, punctuation, a bracketed note and a few extra
    letters. That narrows the gap and doesn't close it: this check can't tell who typed the words."""
    acceptance = {str(s["number"]): s["acceptance"] for p in PHASES for s in p["steps"]}.get(step_id)
    asked = (HUMAN_STEPS.get(step_id), STEPS.get(step_id), acceptance,
             f"Step {step_id} needs proof: {HUMAN_STEPS.get(step_id)}.")
    for clean in (str, _without_notes):
        mine = _plain(clean(proof))
        if any(theirs and theirs in mine and len(mine) - len(theirs) < _FILLER
               for theirs in (_plain(clean(text)) for text in asked)):
            return True
    return False


def advance(step_id: str, proof: str = "") -> dict:
    """Mark a step done once its dependencies are. A human step needs the human's own words as proof. The discovery step
    needs every discovery answer on record."""
    step_id = str(step_id or "").strip()
    proof = (proof or "").strip()
    if step_id not in STEPS:
        return {"error": f"Unknown step. Steps are {', '.join(STEPS)}."}
    try:
        state = _read()
    except JourneyFileDamaged as problem:
        return {"error": str(problem)}
    if DISCOVERY_FIELDS and not state.get("version"):
        return {"error": f"Journey not started. Run discovery first: record answers with {DISCOVER_TOOL}."}
    path = STEP_PATHS.get(step_id)
    if path and path in _routes(state)[1]:
        return {"error": f"Step {step_id} is on blocked path '{path}'."}
    steps = state.setdefault("steps", {})
    if step_id in HUMAN_STEPS and steps.get(step_id, {}).get("proof"):  # the owner's words are on record, and they stay
        return {"error": f"Step {step_id} is already done. The owner's own words are on record, and they stay as they were. "
                         "Nothing more is needed for it."}
    unmet = [d for d in STEP_DEPENDS.get(step_id, [])
             if steps.get(d, {}).get("status") != "done" and not _excluded(d, state)]
    if unmet:
        return {"error": f"Step {step_id} depends on incomplete steps: {unmet}"}
    if step_id == SIGN_OFF_STEP:  # only the owner's yes, given on their own side, finishes it
        return _finish_sign_off(state, steps)
    if step_id == DISCOVERY_STEP:
        missing = _unanswered(state.get("discovery", {}))
        if missing:
            return {"error": f"Step {step_id} needs every discovery answer recorded first.", "unanswered": missing,
                    "hint": _discovery_hint(missing), "waiting_on_owner": _waiting_on_owner()}
    if step_id in HUMAN_STEPS and not proof:
        return {"error": f"Step {step_id} needs proof: {HUMAN_STEPS[step_id]}."}
    if step_id in HUMAN_STEPS and _repeats_requirement(step_id, proof):
        return {"error": f"Step {step_id} needs the owner's own words as proof, and this only repeats what the step asks for. "
                         "Ask the owner, and pass what they said as proof. "
                         "If they already said it, pass their words as they said them."}
    record = {"status": "done", "completed_at": _now()}
    if proof:
        record["proof"] = proof
    waiting_before = sign_off_waits_on(state)
    steps[step_id] = record
    if waiting_before and not sign_off_waits_on(state):  # the work is done: a yes given before it was is dropped
        _drop_sign_off_verdict(state)
    if step_id in HUMAN_STEPS:  # the owner's words, as a dated line that is only ever added to, as EOM's change log keeps them
        log = state.get("log") if isinstance(state.get("log"), list) else []
        log.append({"at": record["completed_at"], "step": step_id, "what": f"step {step_id} done: {STEPS[step_id]}",
                    "owner_yes": f'"{proof}" ({record["completed_at"][:10]})'})
        state["log"] = log
    _write(state)
    keep_step_done(step_id, state)
    return {"step": step_id, "status": "done", "completed_at": record["completed_at"]}


def _normalize_choice(field: str, raw: str):
    """(value, None) for an accepted answer, ("", None) for a blank one, or (None, error) for anything else. The error
    never repeats the input."""
    text = (raw or "").strip().lower()
    if not text:
        return "", None
    key = _key(text)
    if "yes" in DISCOVERY_CHOICES[field] and "no" in DISCOVERY_CHOICES[field]:
        key = _YES_NO.get(key, key)
    value = DISCOVERY_ALIASES.get(field, {}).get(key)
    if value is not None:
        return value, None
    return None, f"{field} must be one of: {', '.join(DISCOVERY_CHOICES[field])}"


def _key(text) -> str:
    return re.sub(r"[\s-]+", "_", str(text or "").strip().lower())


def _normalize_list(field: str, raw: str):
    """A list of distinct, non-blank items; [] for an explicit "none" where that is a real answer; None for a blank
    (leave the recorded answer alone). Items split on commas, or on semicolons and line breaks when the text has any."""
    text = (raw or "").strip()
    if not text:
        return None
    if field in NONE_ALLOWED and text.lower() in _NONE_WORDS:
        return []
    parts = re.split(r"[;\n]", text) if re.search(r"[;\n]", text) else text.split(",")
    items = []
    for part in parts:
        item = part.strip()
        if item and item not in items:
            items.append(item)
    return items or None


def _compute_paths(discovery: dict):
    """Active and blocked route families from the recorded answers. An option opens the paths it activates and blocks the
    paths its sibling options activate. An unanswered question opens nothing and blocks nothing."""
    active, blocked = set(), set()
    for field, options in DISCOVERY_PATHS.items():
        chosen = _chosen(field, discovery)
        if chosen not in options:
            continue
        mine = set(options[chosen])
        others = {p for value, paths in options.items() if value != chosen for p in paths}
        active |= mine
        blocked |= others - mine
    return sorted(active), sorted(blocked)


def discover(**answers) -> dict:
    """Run discovery: store answers and set the active and blocked paths.

    Every argument is optional on every call, not just the first. A blank value never erases an answer already on
    record. Fixed-choice fields are checked before anything is written: one bad answer rejects the whole call, names the
    accepted values, and changes nothing.
    """
    unknown = sorted(set(answers) - set(DISCOVERY_FIELDS))
    if unknown:
        return {"error": f"Unknown discovery question: {', '.join(unknown)}.",
                "hint": f"The questions are {', '.join(DISCOVERY_FIELDS)}. Nothing was written."}
    for_the_owner = [f for f in QUESTIONS if str(answers.get(f) or "").strip()]  # the owner answers these, on their side
    if for_the_owner:
        return {"error": f"Only the owner can answer {', '.join(for_the_owner)}, on their own side. Nothing was written.",
                "hint": OWNER_ONLY}
    updates, errors = {}, []
    for field in DISCOVERY_FIELDS:
        raw = answers.get(field, "")
        if field in DISCOVERY_CHOICES:
            value, error = _normalize_choice(field, raw)
            if error:
                errors.append(error)
            elif value:
                updates[field] = value
        elif field in LIST_FIELDS:
            items = _normalize_list(field, raw)
            if items is not None:
                updates[field] = items
        else:
            text = (raw or "").strip()
            if text:
                updates[field] = text
    if errors:
        return {"error": "; ".join(errors),
                "hint": "Ask the human again and pass one of the listed values. Nothing was written."}
    try:
        state = _read()
    except JourneyFileDamaged as problem:
        return {"error": str(problem)}
    if not state.get("version"):
        kept = {key: state[key] for key in ("sections", "log") if key in state}  # a first discover drops nothing recorded
        state = {"version": 1, "started_at": _now(), "discovery": {}, "active_paths": [], "blocked_paths": [],
                 "steps": state.get("steps", {})}
        state.update(kept)
    discovery = dict(state.get("discovery", {}))
    discovery.update(updates)
    state["discovery"] = {f: discovery[f] for f in DISCOVERY_FIELDS if f in discovery}
    state["active_paths"], state["blocked_paths"] = _compute_paths(state["discovery"])
    _write(state)
    return {"discovery": state["discovery"], "active_paths": state["active_paths"],
            "blocked_paths": state["blocked_paths"], "unanswered": _unanswered(state["discovery"]), "waiting_on_owner": _waiting_on_owner()}


def outline():
    """The guide's sections, from the outline shipped beside this file. None when it can't be read."""
    try:
        with open(OUTLINE_PATH, encoding="utf-8") as f:
            sections = json.load(f)
    except (OSError, ValueError):
        return None
    found = [s for s in sections if isinstance(s, dict) and isinstance(s.get("id"), str)] \
        if isinstance(sections, list) else []
    return found or None


def _sign_off_section() -> str:
    """The number of the guide section that holds the sign-off step: sections are numbered by phase, as the outline is."""
    for number, phase in enumerate(PHASES, 1):
        if any(str(step["number"]) == SIGN_OFF_STEP for step in phase["steps"]):
            return str(number)
    return ""


def mark_section(section_id: str, status: str, proof: str = "") -> dict:
    """Record a guide section as done, partly done or skipped, beside the setup steps. The section must be one the guide
    has. The proof says what shows it, and a skipped section needs none. Nothing is written when anything is wrong."""
    section_id = str(section_id or "").strip()
    status = str(status or "").strip()
    proof = str(proof or "").strip()
    if status not in SECTION_STATUSES:
        return {"error": 'status must be "done", "partly done" or "skipped".'}
    sections = outline()
    if sections is None:
        return {"error": f"{NAME} couldn't read the guide's sections, so it can't record one."}
    ids = [section["id"] for section in sections]
    if section_id not in ids:
        return {"error": f"The guide has no Section {section_id}. Its sections are numbered {ids[0]} to {ids[-1]}."}
    try:
        state = _read()
    except JourneyFileDamaged as problem:
        return {"error": str(problem)}
    if (status == "done" and section_id == _sign_off_section()
            and state.get("steps", {}).get(SIGN_OFF_STEP, {}).get("status") != "done"):
        # [needs his yes] The refusal names the owner's channels as the other refusals do: the chat first, then the menu, then the terminal.
        return {"error": f"Section {section_id} holds the sign-off, and only the owner's own words can finish it. It can be "
                         f"marked done once step {SIGN_OFF_STEP} is done. " + "Ask the owner. They answer for themselves: in the chat, through ff_gate_check with the question's id; else in the CoreForged menu (`coreforged-mcp welcome`); or, last, in their own terminal with `coreforged-mcp gate ff` and the question's id, which you give them. Your own say-so never counts, only their words as they typed them. In their AI app, call ff_gate_check with gate_name 'sign_off' to ask them."}
    marks = state.get("sections") if isinstance(state.get("sections"), dict) else {}
    record = {"status": status}
    if proof:
        record["proof"] = proof
    record["at"] = _now()
    marks[section_id] = record
    state["sections"] = marks
    _write(state)
    return {"section": section_id, "status": status, "at": record["at"]}


def guide_line() -> str:
    """The line every tool answer carries: the guide's next section, from the outline and the section marks, in EOM's
    words. A partly done section says how many of its steps are left. A step is done when the section's own mark for it
    says so (EOM's), or when it is a journey step, which the outline names in journey_step, that the journey file has
    done."""
    sections = outline()
    if not sections:  # no section could be read: never "0 of 0"
        return (f"Guide: the sections couldn't be read, so there is no count yet. Check the {NAME} install before you "
                "offer the next section.")
    state = _read()
    marks = state.get("sections") if isinstance(state.get("sections"), dict) else {}
    journey_steps = state.get("steps") if isinstance(state.get("steps"), dict) else {}

    def status_of(entry):
        status = entry.get("status") if isinstance(entry, dict) else None
        return status if status in SECTION_STATUSES else "not started"

    def section_status(section):
        return status_of(marks.get(section["id"]))

    def journey_done(step_id):
        record = journey_steps.get(step_id)
        return isinstance(record, dict) and record.get("status") == "done"

    def steps_left(section):
        mark = marks.get(section["id"])
        own = mark.get("steps") if isinstance(mark, dict) and isinstance(mark.get("steps"), dict) else {}
        return sum(status_of(own.get(step["id"])) != "done" and not journey_done(step.get("journey_step"))
                   for step in section.get("steps", []))

    total, done = len(sections), sum(section_status(s) == "done" for s in sections)
    if done == total:
        return f"Guide: all {total} sections are done."
    head = f"Guide: {done} of {total} sections done."
    upcoming = next((s for s in sections if section_status(s) not in ("done", "skipped")), None)
    if upcoming is None:
        return head
    if section_status(upcoming) != "partly done":
        return f"{head} Next: Section {upcoming['id']}, {upcoming['title']}. Offer it to the owner."
    left = steps_left(upcoming)
    later = next((s for s in sections[sections.index(upcoming) + 1:] if section_status(s) not in ("done", "skipped")), None)
    then = f", then Section {later['id']}, {later['title']}" if later else ""
    return (f"{head} Section {upcoming['id']}, {upcoming['title']}, is partly done: {left} step{'' if left == 1 else 's'} "
            f"left. Offer to finish it{then}.")


# The owner's gates. The owner answers these on their own side (their AI app, the page or their own terminal), and only the
# gateway records what they said. The gateway finds QUESTIONS and GATES in this file by those names. A question's answer is
# recorded in the owner's own file, in the document its gate names.
SIGN_OFF_GATE = 'sign_off'
# [needs his yes] The test-mode question and its two choices are drafts the writer's sheet has not seen: whether to use made-up figures for now.
_QUESTION_TABLE = {'business_type': {'owner': 'financial-foundation',
                   'document': 'business-plan',
                   'choices': (('lead_gen', 'Lead generation'), ('ecommerce', 'E-commerce'), ('app', 'An app')),
                   'ask': 'What kind of business is this? Type a number or the words: 1. Lead generation 2. '
                          'E-commerce 3. An app'},
 'entity_formed': {'owner': 'financial-foundation',
                   'document': 'business-plan',
                   'choices': (('yes', 'Yes'), ('no', 'No, not yet')),
                   'ask': 'Have you formed a legal entity for the business? Type a number or the words: 1. Yes 2. '
                          'No, not yet'},
 'financial_statements': {'owner': 'financial-foundation',
                          'document': 'business-plan',
                          'choices': (('yes', 'Yes'), ('no', 'No, not yet')),
                          'ask': 'Do you have current financial statements? Type a number or the words: 1. Yes 2. '
                                 'No, not yet'},
 'seeking_funding': {'owner': 'financial-foundation',
                     'document': 'business-plan',
                     'choices': (('yes', 'Yes'), ('no', 'No, or not yet')),
                     'ask': 'Are you planning to ask a lender for money? Type a number or the words: 1. Yes 2. No, '
                            'or not yet'},
 'tax_classification': {'owner': 'financial-foundation',
                        'document': 'discovery-financial-foundation',
                        'choices': (('sole_prop', 'Sole proprietor, or a one-owner LLC taxed like one'),
                                    ('partnership',
                                     'Partnership, or an LLC with more than one owner taxed like one'),
                                    ('s_corp', 'S corporation'),
                                    ('c_corp', 'C corporation'),
                                    ('unsure', 'Not sure')),
                        'ask': 'How is the business taxed? Type a number or the words: 1. Sole proprietor, or a '
                               'one-owner LLC taxed like one 2. Partnership, or an LLC with more than one owner '
                               'taxed like one 3. S corporation 4. C corporation 5. Not sure'},
 'accounting_basis': {'owner': 'financial-foundation',
                      'document': 'discovery-financial-foundation',
                      'choices': (('cash', "When I'm paid"),
                                  ('accrual', 'When I send the invoice'),
                                  ('unsure', 'Not sure')),
                      'ask': "Do you count income when you're paid, or when you send the invoice? Type a number or "
                             "the words: 1. When I'm paid 2. When I send the invoice 3. Not sure"},
 'records_state': {'owner': 'financial-foundation',
                   'document': 'discovery-financial-foundation',
                   'choices': (('organized', 'In accounting software, or one organized set of files'),
                               ('scattered', 'Spread across email, folders and card statements'),
                               ('thin', 'Very little is written down')),
                   'ask': 'Where do your business records live today? Type a number or the words: 1. In accounting '
                          'software, or one organized set of files 2. Spread across email, folders and card '
                          'statements 3. Very little is written down'},
 'earlier_names': {'owner': 'financial-foundation',
                   'document': 'discovery-financial-foundation',
                   'choices': (('yes', 'Yes'), ('no', 'No')),
                   'ask': 'Has the business ever invoiced under another name? Type a number or the words: 1. Yes '
                          '2. No'},
 'test_mode': {'owner': 'financial-foundation',
               'document': 'discovery-financial-foundation',
               'choices': (('test', 'Yes, test mode'), ('real', 'No, real figures only')),
               'ask': 'Use made-up figures for now? Type a number or the words: 1. Yes, test mode 2. No, real '
                      'figures only'}}

QUESTIONS = {
    field: Gate(step=field, question=True, owner=row["owner"], document=row["document"], choices=row["choices"],
                paths={"default": Check(buyer_does=row["ask"], sources=BUYER_SOURCES, expects=("choice",), remembered=True,
                                        stakes="pacing")})
    for field, row in _QUESTION_TABLE.items()}
GATES = {SIGN_OFF_GATE: Gate(step=SIGN_OFF_STEP, paths={"default": Check(
    buyer_does='Have you reviewed what was set up, and is it right? Type yes or no.', sources=BUYER_SOURCES, expects=("yes",),
    stakes="pacing")})}
validate_gates(QUESTIONS)
validate_gates(GATES)


def sign_off_waits_on(state=None) -> list:
    """The steps the sign-off waits on that are not done, in journey order: the steps advance checks before it lets the sign-off
    through, leaving out a step on a path Discovery blocked. Empty once the owner has all the work to sign off."""
    state = _read() if state is None else state
    steps = state.get("steps", {})
    return [d for d in STEP_DEPENDS.get(SIGN_OFF_STEP, []) if steps.get(d, {}).get("status") != "done" and not _excluded(d, state)]


def _drop_sign_off_verdict(state: dict) -> None:
    """Forget a sign-off verdict on record. The gateway keeps a verdict as {verdict, source} with no time, so the journey can't
    ask when a yes was given. It makes the order certain instead: advance calls this the moment the last step the sign-off waits
    on is done, so the only yes left to count is one given after the work."""
    for key in ("gate_verdicts", "gate_words"):
        kept = state.get(key)
        if isinstance(kept, dict):
            kept.pop(SIGN_OFF_STEP, None)
            if not kept:
                del state[key]


SIGN_OFF_WAITING = "sign_off_waiting"  # the journey file's note that, when the journey last looked, the sign-off was waiting on work
SIGN_OFF_LOOKED = "sign_off_looked"  # the journey file's mark that the journey has kept that note: a file saved before it lacks it


def _note_sign_off_wait(state: dict) -> bool:
    """Keep the journey's note of whether the sign-off was waiting on work, and act on a wait that ended with no step done. The
    owner can close a path in their own file and leave the sign-off nothing to wait on, and nothing in the journey runs when they
    do. So every write notes in the journey file that the sign-off is waiting, and the next time the journey looks and finds
    nothing left, a sign-off verdict already on record is dropped: a yes given while the work was open is asked for again, and so
    is one given between the wait's end and this look, which errs safe. A file saved before the journey kept the note has no
    mark that it did, and nothing in it dates a verdict on record against the work, so the first look at such a file drops a
    verdict on record too, unless the work is still open (the rules above then apply) or the sign-off is already done (its yes
    stays on record). True when the state changed."""
    waiting = bool(sign_off_waits_on(state))
    noted = state.get(SIGN_OFF_WAITING)
    first = SIGN_OFF_LOOKED not in state
    state[SIGN_OFF_LOOKED] = True
    if waiting:
        state[SIGN_OFF_WAITING] = True
        return first or noted is not True
    ended = SIGN_OFF_WAITING in state
    if ended:
        del state[SIGN_OFF_WAITING]
    signed = state.get("steps", {}).get(SIGN_OFF_STEP, {}).get("status") == "done"
    if (ended and noted is True) or (first and not signed):
        _drop_sign_off_verdict(state)
    return ended or first


def _finish_sign_off(state: dict, steps: dict) -> dict:
    """Finish the sign-off step. Only the owner can: it counts once the gateway has recorded the owner's own yes, given through
    one of their channels (their AI app, the page or their terminal). Whatever the agent passes is ignored, and the owner's own
    words, as the gateway kept them, are the proof."""
    if _note_sign_off_wait(state):  # the work it waited on ended with no step done (a path closed): a yes on record is dropped
        _write(state)
    verdicts = state.get("gate_verdicts")
    verdict = verdicts.get(SIGN_OFF_STEP) if isinstance(verdicts, dict) else None
    if not (isinstance(verdict, dict) and verdict.get("verdict") == "pass" and verdict.get("source") in BUYER_SOURCES):
        # [needs his yes] The hint lists the chat first, then the menu with its command, then the terminal. It no longer says that words
        # you pass for them never count: their own words, relayed with the ask_id, do. The menu's command is `welcome` until the menu has its own.
        return {"error": f"Step {SIGN_OFF_STEP} is the sign-off, and only the owner can finish it, on their own side.",
                "hint": "The owner finishes it by answering the sign-off question themselves. In the chat: call ff_gate_check with gate_name "
                        "'sign_off', put the question to them in your own message, then call it again with their reply as owner_words, "
                        "your reading of it as owner_reading, the ask_id and, as consent_quote, the words of theirs that say yes. If the chat "
                        "can't carry it, they answer in the CoreForged menu (`coreforged-mcp welcome`), and the last resort is their own "
                        "terminal with `coreforged-mcp gate ff sign_off`. Your own say-so never counts, only their words as they typed them."}
    words = state.get("gate_words")
    said = words.get(SIGN_OFF_STEP) if isinstance(words, dict) else None
    proof = said if isinstance(said, str) and said.strip() else f"a yes through the {verdict['source']} channel, recorded by the gateway"
    record = {"status": "done", "completed_at": _now(), "proof": proof}
    steps[SIGN_OFF_STEP] = record
    log = state.get("log") if isinstance(state.get("log"), list) else []
    log.append({"at": record["completed_at"], "step": SIGN_OFF_STEP, "what": f"step {SIGN_OFF_STEP} done: {STEPS[SIGN_OFF_STEP]}",
                "owner_yes": f'"{proof}" ({record["completed_at"][:10]})'})
    state["log"] = log
    _write(state)
    keep_step_done(SIGN_OFF_STEP, state, verdict["source"])
    return {"step": SIGN_OFF_STEP, "status": "done", "completed_at": record["completed_at"]}


# The journey decides with the owner's answers from the owner's file: the paths an answer opens, whether discovery is complete,
# and what is still waiting on the owner. An answer counts only from the owner's own channel and only when it is one of the
# question's choices. The agent's words never count, and an answer is used to decide, never shown back.
# [needs his yes] What the AI is told when it tries to answer for the owner: the chat first, then the menu, then the terminal, and that
# only the owner's own words count.
OWNER_ONLY = "Ask the owner. They answer for themselves: in the chat, through ff_gate_check with the question's id; else in the CoreForged menu (`coreforged-mcp welcome`); or, last, in their own terminal with `coreforged-mcp gate ff` and the question's id, which you give them. Your own say-so never counts, only their words as they typed them."


def _owner_answer(field: str):
    """The owner's own answer to a gated question, or None while they haven't given it. It is the fact in the owner's file,
    read through the one function a product reads it by."""
    gate = QUESTIONS[field]
    value = buyer_answer(gate.owner, gate.document, field)
    return value if value in [choice for choice, _label in gate.choices] else None


def _chosen(field: str, discovery: dict):
    """The answer that sets a question's paths: the owner's for a gated question, the recorded one for any other."""
    return _owner_answer(field) if field in QUESTIONS else discovery.get(field)


def _open(field: str, discovery: dict) -> bool:
    """True while a question has no answer: the owner's for a gated question, the recorded one for any other."""
    return _owner_answer(field) is None if field in QUESTIONS else field not in discovery


def _routes(state: dict):
    """Active and blocked route families from the answers as they stand now, so an answer the owner gives after discovery has
    started opens its paths at once."""
    return _compute_paths(state.get("discovery", {}))


def _waiting_on_owner() -> list:
    """The gated questions the owner hasn't answered, in the order the spec asks them."""
    return [f for f in DISCOVERY_FIELDS if f in QUESTIONS and _owner_answer(f) is None]


def _discovery_hint(missing: list) -> str:
    """What to do about the discovery answers still missing: the agent records its own, and the owner answers theirs."""
    parts = []
    if not GATEWAY_HERE:  # nothing in the owner's file can be read here, so what looks missing may only be unread
        parts.append(NO_GATEWAY_SAID)
    if any(f not in QUESTIONS for f in missing):
        parts.append(f"Ask the human, then record the answers with {DISCOVER_TOOL}.")
    if any(f in QUESTIONS for f in missing):
        parts.append(OWNER_ONLY)
    return " ".join(parts)


def answer_on_record(field: str):
    """The owner's answer to a gated question that is already in their file, as (the choice, its label), or None while they
    haven't given it. It is read the way the journey routes on it (_owner_answer), so a question is on record exactly when it is no
    longer waiting on the owner. The gate tool answers from this and does not ask again."""
    value = _owner_answer(field)
    return None if value is None else (value, dict(QUESTIONS[field].choices)[value])
