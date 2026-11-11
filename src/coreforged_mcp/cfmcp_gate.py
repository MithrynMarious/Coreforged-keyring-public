"""Human gates — the pattern that keeps the buyer in the loop.

A gate is soft on what the buyer says, strict on where it comes from, and checked on what happened.
Only the gateway gives a verdict, and only from the buyer's side.

Each product declares its gates in its journey.py, beside HUMAN_GATED_STEPS. A self-check at import
refuses any gate that lacks a source or a check, or whose fails_on names a condition no source on
that path can observe.

The journey file has one writer: the gateway. Both page answers and advance() write through
_write_journey(), which holds an OS file lock (the same pattern as docked.json's). The backup
keeps the last good state, written before each replace.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Literal

_LOCK_WAIT = 10.0
_LOCK_POLL = 0.05

Verdict = Literal["pass", "not_yet", "refuse", "error", "unclear"]
Source = Literal["read", "elicit", "page", "tty"]
Shape = Literal["yes", "number", "id", "choice", "text", "refusal", "url", "clear_yes", "any_number"]


@dataclass(frozen=True)
class Check:
    """One path through a gate: what the buyer does, where the answer comes from, and what passes."""
    buyer_does: str
    sources: tuple[Source, ...]
    expects: tuple[Shape, ...] = ("yes",)
    passes: Callable[..., Verdict] | None = None
    fails_on: tuple[str, ...] = ()
    remembered: bool = False  # a discovery question or stop-Cloud: its form and prompts carry his line once (3f, 3h)
    pause: str | None = None  # a first prompt the way asks before its own, such as the count's
    pause_help: str | None = None  # the reply to a no at that first prompt: not yet, with help
    pause_again: str | None = None  # the first prompt's own ask-again line, for an unclear answer (5d)
    again: str | None = None  # the way's own ask-again line, for an unclear count
    fails_on_lines: tuple = ()  # (condition, sentence) pairs: the way's own failure lines, first


@dataclass(frozen=True)
class Gate:
    """A gate on one step, with one or more paths the buyer can take."""
    step: str
    stage_after: int | None = None
    on_refuse: Literal["next_path", "human_guide"] = "next_path"
    paths: dict[str, Check] = field(default_factory=dict)
    placeholder: bool = False
    # Picks the path from the journey's state, for a gate whose path follows a discovery answer rather than a name in
    # active_paths. It returns a path name; one the gate doesn't declare is ignored. (resolve_gate_path)
    pick_path: Callable[[dict], str | None] | None = None
    # A discovery question the buyer answers, not a step they do: its yes and its no are both
    # answers, recorded under the journey's "answers" by its name (``step``), so a no never routes to another way.
    question: bool = False
    # The question whose answer pick_path reads. Until the buyer answers it, the gate takes no way: every channel waits
    # with that question, and none falls back to the gate's first way (waiting_on_question).
    asks: "Gate | None" = None
    # For a question: the product that asks it. Its answer is a fact in the buyer's own store (cfmcp_buyer), in the
    # gate's document ("discovery" unless it names another, below), and this names the fact's product.
    owner: str = ""
    # For a choice question: its choices, (key, label) in order. Empty for a yes-or-no question.
    choices: tuple = ()
    # The refusals. on_refused_way(way, source) runs when the buyer's own channel refuses one of this
    # gate's ways. For a question, on_answer(value, source) acts on the answer instead of storing it, and yes_reply is
    # its reply to a yes. guide_section names the step's own part of the human guide, for when every way is refused.
    on_refused_way: Callable[[str, str | None], None] | None = None
    on_answer: Callable[[str, str | None], None] | None = None
    yes_reply: str = ""
    guide_section: str = ""
    # For a question: the document in the buyer's store that its answer is recorded in. Discovery's questions keep
    # "discovery". The business plan's choice questions name "business-plan" (cfmcp_buyer.PLAN), which takes only its own
    # keys and choices, so an answer to one is recorded where every product the buyer owns can read it.
    document: str = "discovery"

# His own sentence, approved on 2026-11-03; added
# only the closing period. It goes once on every form, page prompt and terminal prompt that asks a discovery question
# or the stop-Cloud question (a Check marked remembered; on stop-Cloud, approved on 2026-11-03, "Yes, there
# too (Recommended)").
REMEMBERED_LINE = ("This decision will be remembered and impact the quality of the product. Nonsense answers or "
                   "invalid replies will weaken your setup and may result in a substandard experience.")


def asked_as(check: Check) -> str:
    """The words a form, the page or the terminal asks with: the question's own, then his line once if it's marked
    remembered (a discovery question, or stop-Cloud)."""
    return f"{check.buyer_does} {REMEMBERED_LINE}" if check.remembered else check.buyer_does


class GateError(Exception):
    """A gate that can't be built: missing source, missing check, or unobservable fails_on."""

    def __init__(self, gate_step: str, path_name: str, reason: str):
        self.gate_step = gate_step
        self.path_name = path_name
        super().__init__(f"gate {gate_step!r}, path {path_name!r}: {reason}")


class JourneyLockBusy(Exception):
    """Another process held the journey's lock for the full wait."""


# --- Gate declaration self-check ---

_OBSERVABLE_BY_SOURCE: dict[Source, frozenset[str]] = {
    "read": frozenset({
        "ua_id", "unpublished_container", "preview_only", "preview_bleed",
        "wrong_account", "no_events", "missing_permission",
    }),
    # The buyer's own words decide one failure only: a UA- ID they type. The rest need a product read.
    "elicit": frozenset({"ua_id"}),
    "page": frozenset({"ua_id"}),
    "tty": frozenset({"ua_id"}),
}


def register_observable(source: Source, *conditions: str) -> None:
    """Let a product register conditions its source can observe, extending the defaults."""
    current = _OBSERVABLE_BY_SOURCE.get(source, frozenset())
    _OBSERVABLE_BY_SOURCE[source] = current | frozenset(conditions)


def validate_gates(gates: dict[str, Gate]) -> None:
    """Self-check at import: refuse any gate with a missing source, a missing check, or an
    unobservable fails_on. Raises GateError on the first problem found."""
    for step_name, gate in gates.items():
        if not gate.paths:
            raise GateError(step_name, "(none)", "gate has no paths")
        for path_name, check in gate.paths.items():
            if not check.sources:
                raise GateError(step_name, path_name, "path has no sources")
            if check.passes is None and "read" in check.sources:
                raise GateError(step_name, path_name, "read source with no passes function")
            observable = frozenset()
            for src in check.sources:
                observable = observable | _OBSERVABLE_BY_SOURCE.get(src, frozenset())
            for condition in check.fails_on:
                if condition not in observable:
                    raise GateError(
                        step_name, path_name,
                        f"fails_on {condition!r} is not observable by sources {check.sources}",
                    )


# --- Answer reading (loose, no model) ---

_YES_WORDS = frozenset({
    "yes", "yep", "yeah", "y", "ok", "okay", "agreed", "done", "confirm",
    "confirmed", "sure", "right", "correct", "affirmative",
})
_NO_WORDS = frozenset({"no", "nope", "n", "refuse", "refused", "decline", "declined"})
_WAIT_WORDS = frozenset({"not yet", "wait", "waiting", "hold", "later", "not ready"})

import functools
import re
_GA_ID = re.compile(r"\b(G-[A-Z0-9]+)\b")
_GTM_ID = re.compile(r"\b(GTM-[A-Z0-9]+)\b")
_UA_ID = re.compile(r"\b(UA-\d+-\d+)\b")
_NUMBER = re.compile(r"\b(\d+)\b")


def read_yes(text: str) -> tuple[Verdict, str]:
    """Read a yes-shaped answer. Strips trailing punctuation so 'yes.', 'Yes!' and
    'yes, done' match. Multi-word text must start with a yes/no word AND have at most
    three words, so 'ok so where is the button?' stays unclear."""
    raw = text.strip()
    lower = raw.lower()
    if not lower:
        return "not_yet", ""
    bare = re.sub(r"[.,!?;:]+$", "", lower).strip()
    words = re.split(r"[\s,;:]+", bare)
    if lower in _WAIT_WORDS or bare in _WAIT_WORDS:
        return "not_yet", f"You said \"{raw}\", so I'm waiting."
    if bare in _NO_WORDS or (len(words) <= 3 and words[0] in _NO_WORDS):
        return "refuse", f"You said \"{raw}\", so I'm taking that as a no."
    if bare in _YES_WORDS or (len(words) <= 3 and words[0] in _YES_WORDS):
        return "pass", f"You typed '{raw}', so I'm taking that as Done. Tell me if that's wrong."
    return "unclear", f"You typed '{raw}'. Did you mean yes or no?"


def read_id(text: str) -> tuple[Verdict, str]:
    """Read an ID-shaped answer. A UA- ID is a refuse (wrong ID type, not a real error)."""
    ua = _UA_ID.search(text)
    if ua:
        return "refuse", f"That's a Universal Analytics ID ({ua.group(1)}). It needs a GA4 property (G- or GTM-)."
    ga = _GA_ID.search(text)
    if ga:
        return "pass", f"Found {ga.group(1)}."
    gtm = _GTM_ID.search(text)
    if gtm:
        return "pass", f"Found {gtm.group(1)}."
    return "unclear", f"I didn't find a G- or GTM- ID in what you typed. Could you paste it again?"


_ZERO_READ = "That's 0 — not yet."  # with the marker every line the buyer reads carries
_THOUSANDS = re.compile(r"(?<=\d)(?:,\s?|\s)(?=\d{3}\b)")  # "1,000" is 1000
_NEGATIVE_OR_FRACTION = re.compile(r"(?<![\w.])[-\u2010-\u2014\u2212\uFE63\uFF0D]\s*\d|\d[.,]\s?\d")  # "-2" and "3.5" are no count of anything
NOT_A_COUNT_DRAFT = "That isn't a count. How many do you see? Type a whole number (We're just verifying that everything is working even \"0\" works but it has to be a number)."


def read_number(text: str) -> tuple[Verdict, str]:
    """Read a number-shaped answer. Any zero — '0', 'none', 'zero' — anywhere in the
    text means not_yet, because the buyer is reporting a zero count. Otherwise the last
    number is the reading, so 'Last 5 minutes: 3' reads as 3."""
    text = _THOUSANDS.sub("", text)
    lower = text.strip().lower()
    words = re.split(r"[\s,;:]+", lower)
    if "none" in words or "zero" in words:
        return "not_yet", _ZERO_READ
    if re.search(r"\d", lower) and holds_a_negation(text):  # "No, I waited 5 minutes" is never 5 users
        return "not_yet", "That isn't a count of users, we're verifying everything is working and there should be a number (even 0 is okay, but we need a number). If you're putting in commas or other characters, just type in the number without any other special characters."
    if _NEGATIVE_OR_FRACTION.search(text):  # asked again, as a word with no number is
        return "unclear", NOT_A_COUNT_DRAFT
    matches = _NUMBER.findall(_DURATION_OR_STEP.sub(" ", text))  # "5 minutes" and "step 2" are never counts (5d)
    if matches:
        if any(int(m) == 0 for m in matches):
            return "not_yet", _ZERO_READ
        n = int(matches[-1])
        return "pass", f"You said {n}."
    return "unclear", f"I didn't catch a number in '{text.strip()}'. How many do you see?"


# The no-Cloud way asks how many users the buyer sees, so a bare "no" or "nope" most likely
# means none. It reads as not yet, like "0", and a refusal there needs words that clearly refuse. Unsure words, such as
# "I can't", ask again, so being sent to the human guide never comes from a reading of "none".
_CLEAR_REFUSALS = frozenset({  # no bare "refused" or "declined": after the cookie banner they may describe it
    "refuse", "i refuse", "decline", "i decline", "i won't", "i will not", "i won't do it", "i will not do it",
    "skip it", "skip this", "skip this step", "i don't want to", "i'd rather not"})
_BARE_NOS = frozenset({"no", "nope", "n", "nah"})  # the zero a bare no most likely means


def read_refusal(text: str) -> tuple[Verdict, str]:
    """A refusal of a way that otherwise wants a number or an ID, in words that clearly refuse.
    A bare "no" or "nope" reads as not yet, the zero it most likely means. Anything else is unclear, so the way's
    own reader speaks."""
    raw = (text or "").translate(_APOSTROPHES).strip().lower().rstrip(".!")
    if raw in _CLEAR_REFUSALS:
        return "refuse", f"You said \"{text.strip()}\", so I'm taking that as a no."
    if raw in _BARE_NOS:
        return "not_yet", "That's 0 \u2014 not yet."
    return "unclear", ""

_READERS: dict[Shape, Callable[[str], tuple[Verdict, str]]] = {
    "yes": read_yes,
    "id": read_id,
    "number": read_number,
    "refusal": read_refusal,
}


def read_answer(text: str, shapes: tuple[Shape, ...]) -> tuple[Verdict, str]:
    """Read an answer against the declared shapes, trying each in order."""
    for shape in shapes:
        reader = _READERS.get(shape)
        if reader is None:
            continue
        verdict, assumption = reader(text)
        if verdict != "unclear":
            return verdict, assumption
    if shapes:
        reader = _READERS.get(shapes[0])
        if reader:
            return reader(text)
    return "unclear", f"I didn't understand '{text.strip()}'."


# --- Gate wait (the tool the agent calls) ---

# --- A product read never stalls or breaks a gate ---
# A read can fetch the buyer's site and call the KeyRing. It runs off the gateway's event loop, with one deadline for
# the whole read, and a read that raises or runs past it is not yet, so the buyer is asked.
READ_DEADLINE_S = 45.0


def _safe_read(check: "Check", journey_state: dict):
    """The read's verdict, or "not_yet" when it raises."""
    try:
        return check.passes(journey_state)
    except Exception:  # a KeyRing exception, or an odd reply from Google: not yet, never a raise
        return "not_yet"


def _read_within(check: "Check", journey_state: dict):
    """For the terminal, which has no event loop: the read in a daemon thread, or "not_yet" at the deadline."""
    box: dict = {}
    worker = threading.Thread(target=lambda: box.setdefault("verdict", _safe_read(check, journey_state)),
                              name="gate-read", daemon=True)
    worker.start()
    worker.join(READ_DEADLINE_S)
    return box.get("verdict", "not_yet")


async def _read_off_loop(check: "Check", journey_state: dict):
    """The read in a worker thread (asyncio.to_thread), so the gateway's other tools keep running meanwhile, or
    "not_yet" at the deadline."""
    try:
        return await asyncio.wait_for(asyncio.to_thread(_safe_read, check, journey_state), READ_DEADLINE_S)
    except asyncio.TimeoutError:
        return "not_yet"


def gate_wait(gate: Gate, path_name: str, journey_state: dict) -> dict:
    """The agent calls this. It runs the read check and returns the verdict or 'waiting on the
    buyer'. The agent never passes the buyer's answer — that comes through answer_from_buyer.

    Returns {"verdict": Verdict, "assumption": str, "source": Source | None, "waiting": bool}.
    """
    if path_name not in gate.paths:
        return {"verdict": "error", "assumption": f"No path {path_name!r} on gate {gate.step!r}.",
                "source": None, "waiting": False}

    check = gate.paths[path_name]

    for source in check.sources:
        if source == "read" and check.passes is not None:
            verdict = _read_within(check, journey_state)  # with a deadline
            if isinstance(verdict, str) and verdict.startswith("resolved_by:"):  # the buyer's word answered it (1e)
                _, source, why, kind = (verdict.split(":") + ["", "", ""])[:4]
                if source in ("elicit", "page", "tty"):
                    return {"verdict": "pass", "source": source, "waiting": False, "resolved": kind,
                            "assumption": RESOLVED_DRAFT.get(why, RESOLVED_DRAFT["published"])}
                verdict = "not_yet"
            if isinstance(verdict, str) and verdict.startswith("fails_on:"):  # a product read names a failure
                condition, _, detail = verdict.split(":", 1)[1].partition(":")  # and its kind (1d)
                if condition in check.fails_on:
                    return {"verdict": "error", "source": "read", "waiting": False, "fails_on": condition,
                            "assumption": failure_line(check, condition, detail)}
                verdict = "not_yet"
            if isinstance(verdict, str):
                if verdict == "pass":
                    return {"verdict": "pass", "assumption": "The product confirmed it.",
                            "source": "read", "waiting": False}
                if verdict in ("error", "refuse"):
                    assumption = "The product found an error." if verdict == "error" else "I checked, and it isn't showing yet."
                    return {"verdict": verdict, "assumption": assumption,
                            "source": "read", "waiting": False}

    return {"verdict": "not_yet", "assumption": "Waiting on the buyer.",
            "source": None, "waiting": True}


# --- Journey file lock (OS file lock, like docked.json's) ---

@contextlib.contextmanager
def _lock_beside(path: str):
    """Hold the OS lock on the .lock file beside ``path``, waiting up to _LOCK_WAIT seconds.
    Copied from cfmcp_docked.py's pattern: each holder opens the lock file for itself, so the lock
    holds across processes and across threads, and it lets go if its holder dies."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fd = os.open(path + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        deadline = time.monotonic() + _LOCK_WAIT
        while not _try_lock(fd):
            if time.monotonic() >= deadline:
                raise JourneyLockBusy()
            time.sleep(_LOCK_POLL)
        try:
            yield
        finally:
            _unlock(fd)
    finally:
        os.close(fd)


def _try_lock(fd: int) -> bool:
    if os.name == "nt":
        import msvcrt
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    import fcntl
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(fd: int) -> None:
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass


def _replace(source: str, target: str) -> None:
    """Atomic replace: os.replace on Unix, retried on Windows where another reader may hold it."""
    if os.name != "nt":
        os.replace(source, target)
        return
    for _ in range(20):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            time.sleep(_LOCK_POLL)
    os.replace(source, target)


def journey_lock(path: str):
    """Public context manager: hold the OS lock on the journey file. Callers that need
    read-check-write atomicity hold this for the whole sequence."""
    return _lock_beside(path)


def read_journey_unlocked(path: str) -> dict:
    """Read the journey file WITHOUT acquiring the lock — caller must already hold it."""
    return _read_journey_unlocked(path)


def write_journey_unlocked(path: str, data: dict) -> None:
    """Write the journey file WITHOUT acquiring the lock — caller must already hold it."""
    _write_journey_unlocked(path, data)


def read_journey(path: str) -> dict:
    """Read the journey file inside the lock. Returns {} on missing or corrupt, recovering from
    backup if available."""
    with _lock_beside(path):
        return _read_journey_unlocked(path)


def _read_journey_unlocked(path: str) -> dict:
    """Read without acquiring the lock (caller already holds it)."""
    if not os.path.isfile(path):
        bak = path + ".bak"
        if os.path.isfile(bak):
            return _try_load(bak)
        return {}
    data = _try_load(path)
    if data is not None:
        return data
    bak = path + ".bak"
    if os.path.isfile(bak):
        recovered = _try_load(bak)
        if recovered is not None:
            return recovered
    return {}


def _try_load(path: str) -> dict | None:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (json.JSONDecodeError, OSError, ValueError):
        return None


def write_journey(path: str, data: dict) -> None:
    """Write the journey file inside the lock. Backs up the current good state before replacing."""
    with _lock_beside(path):
        _write_journey_unlocked(path, data)


def _write_journey_unlocked(path: str, data: dict) -> None:
    """Write without acquiring the lock (caller already holds it)."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    if os.path.isfile(path):
        existing = _try_load(path)
        if existing is not None:
            shutil.copy2(path, path + ".bak")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    _replace(tmp, path)


def update_journey(path: str, updater: Callable[[dict], dict]) -> dict:
    """Read-modify-write the journey file in one lock hold. Returns the new state."""
    with _lock_beside(path):
        state = _read_journey_unlocked(path)
        new_state = updater(state)
        _write_journey_unlocked(path, new_state)
        return new_state


# --- answer_from_buyer: shared by docks and gates ---

_BUYER_SOURCES: frozenset[str] = frozenset({"elicit", "page", "tty"})


def _record_verdict(journey_path: str, step: str, verdict: str, source: str | None,
                    words: str | None = None) -> None:
    """Write a gate verdict to the journey file. Only final verdicts (pass, refuse, error)
    should be recorded — not_yet is transient.

    ``words`` is the buyer's own answer text, handed over by the channel they typed it in (elicit, page or tty). It is
    kept beside the verdict, under the journey's ``gate_words``, so the verdict entry itself stays {verdict, source}.
    His decision (2026-11-03): the words stay in the buyer's journey file on their own computer, never in a log, a URL, an
    error's message or anything sent, so nothing here logs, raises or returns them. A product's own read has no words,
    so a verdict from any other source keeps none, and each verdict replaces the words of the one before it.
    """
    if verdict not in ("pass", "refuse", "error"):
        return
    said = words.strip() if source in _BUYER_SOURCES and isinstance(words, str) else ""

    def _updater(state: dict) -> dict:
        vd = state.setdefault("gate_verdicts", {})
        vd[step] = {"verdict": verdict, "source": source}
        guide = state.get("human_guide")
        if verdict == "pass" and isinstance(guide, dict) and step in guide:  # done the buyer's own way
            del guide[step]
            if not guide:
                del state["human_guide"]
        kept = state.get("gate_words")
        if said:
            if not isinstance(kept, dict):
                kept = state["gate_words"] = {}
            kept[step] = said
        elif isinstance(kept, dict):
            kept.pop(step, None)
            if not kept:
                del state["gate_words"]
        return state
    update_journey(journey_path, _updater)


# --- Whether a human step counts ---

StepState = Literal["done", "waiting", "pending"]


def human_step_state(state: dict, step: str, gate: Gate | None) -> StepState:
    """Whether ``step`` counts: "done", "waiting" or "pending". It reads ``state`` and changes nothing.

    A step with a gate is done only when the journey holds a recorded pass for it, in gate_verdicts, which only the
    gateway writes, from the buyer's side. The step's status and proof text are the record of what the agent did, never
    the gate: a step marked done with no recorded pass is "waiting" on the buyer, which is how a journey saved before
    the reopen rule shipped reopens. A step that isn't marked done is "pending", with or without a pass. A step with no gate (``gate`` is
    None) is done when its status says so and pending otherwise, and never waiting.

    A gate for another step is a caller's mistake, and raises ValueError.
    """
    if gate is not None and gate.step != step:
        raise ValueError(f"the gate passed in guards step {gate.step!r}, not step {step!r}")
    steps = state.get("steps") if isinstance(state, dict) else None
    record = steps.get(step) if isinstance(steps, dict) else None
    if not (isinstance(record, dict) and record.get("status") == "done"):
        return "pending"
    if gate is None:
        return "done"
    verdicts = state.get("gate_verdicts")
    recorded = verdicts.get(step) if isinstance(verdicts, dict) else None
    if isinstance(recorded, dict) and recorded.get("verdict") == "pass":
        return "done"
    return "waiting"


# --- A journey saved before the reopen rule shipped reopens waiting, and one confirm covers it ---

REOPENED = "reopened"  # the journey's reopen record, and the confirm's name on the gate tool, the page and the terminal

# His words: he approved these four sentences first-hand on 2026-11-03, and a change to their words
# goes back to him. The names keep _DRAFT because tests read them by name.
WAITING_LINE_DRAFT = "This step is marked done. It counts once you answer its question."  # marked (6b)
REOPEN_MESSAGE_DRAFT = ("Steps you finished before this update now need your own yes. "
                        "Confirm once, and each one counts.")
CONFIRM_QUESTION_DRAFT = ("Before this update, you finished: {steps}. Did you do each one yourself? Type yes "
                          "or no.")
NOTHING_TO_CONFIRM_DRAFT = "Nothing is waiting on your confirmation."

# His words, approved first-hand on 2026-11-03 (his ruling on a review finding): an answer given through elicit is
# answered in the AI app, so the reply says only how the answer was read and never quotes the buyer. The page and the
# terminal keep read_yes's quoting lines, on the buyer's own screen. A change to their words goes back to him.
_ELICIT_REPLIES: dict[str, str] = {
    "pass": "I'm taking your answer as Done. Tell me if that's wrong.",
    "refuse": "I'm taking your answer as a no.",
    "not_yet": "I'm taking your answer as not yet, so I'm waiting.",
    "unclear": "I couldn't tell if your answer meant yes or no. Which did you mean?",
}


# His words, approved first-hand on 2026-11-03 ("Ask for the number (Recommended)"): a question that expects a number
# asks for the number when the answer held none. Yes-or-no questions keep the unclear line above.
_ELICIT_NUMBER_UNCLEAR = "I couldn't find a number in your answer. What number do you see?"


# A yes to a discovery question isn't a step done, so the gates' "as Done" line doesn't fit it. Its no, not yet
# and unclear lines are the approved ones above.
_QUESTION_YES_DRAFT = "I'm taking your answer as a yes."


def unclear_line(check: "Check", verdict: str, assumption: str) -> str:
    """The way's own ask-again line for an unclear count, where it has one, on the page and at the terminal as in elicit
    ; otherwise the line the answer was read with."""
    return check.again if verdict == "unclear" and check.again and "number" in check.expects else assumption


def _elicit_reply(verdict: str, expects: tuple = (), question: bool = False, again: str | None = None) -> str:
    """The reply to an answer given through elicit: how it was read, without the buyer's words."""
    if verdict == "unclear" and "number" in expects:
        return again or _ELICIT_NUMBER_UNCLEAR  # the way's own line, where it has one
    if question and verdict == "pass":
        return _QUESTION_YES_DRAFT
    return _ELICIT_REPLIES.get(verdict, _ELICIT_REPLIES["unclear"])


# A role choice read loosely, no model, and failing closed. The harm is storing, as the buyer's
# own answer, a role the answer negates or excludes, or one role when it names two; asking again is the safe outcome.
# The unknown phrases are read whole, with their own subject ("I'm not sure", "I do not know"), and taken out before
# any role is looked for, so the "I'm" or "I do" in them never names Me.
# His word first-hand (2026-11-03): "only known words count". A typed answer reads as a choice only when
# every word in it is one the reader knows. Any other word, or any sign that isn't a word or a clause mark, asks again
# with the numbered choices. The cue test was a list, so it failed closed only on the words it named.
# Now the list holds the words that may pass, and everything else fails closed.
# The known words: the choices' own words; the role words, as before; a few plain fillers and the discovery questions'
# own words; and the cues, which still mark a clause negated, so "not me, our agency" stays outside. No filler negates,
# excludes or points at someone else: "else", "other", "anyone", "everyone" and "you" are never fillers, and
# "someone" is known only inside "someone who works with me". A bare "I" is the buyer, so "My partner and I" names
# two roles and asks again.
_TOKEN = re.compile(r"[a-z0-9]+(?:['-][a-z0-9]+)*")
_BETWEEN = re.compile(r"[\s'\"():]*")  # all that may sit between a clause's words
_FILLERS = frozenset((
    "the a an it it's its was is just yes at did does do and or with who that that's of one my our web "
    "set up website google account accounts has have phone get gets 2-step verification code codes admin "
    "setup money time cloud tools "
    "hired marketing business built site handles really lol probably think"
).split())
_FILLER_PHRASES = ("of course", "i think")  # "I think" is a hedge, so its "I" names no one
# Never known: "we" and "us" name the buyer's side, so "we and our agency" would read as
# one role; "too", "also" and "all" add someone; "years ago", "used to", "former" and "anymore" move a role into
# the past; and "use" and "browser" never name a choice on their own. Each asks again wherever it stands, unless
# a known phrase, such as a choice's own label, holds it.
_NEVER = ("we", "us", "too", "also", "all", "years ago", "used to", "former", "anymore", "use", "browser")
# Words a concern question's labels share with the fillers, and the buyer's own pronouns: they never name a choice.
_NEUTRAL = _FILLERS | frozenset("i i'm i've i'll me my myself mine to them".split())
_ROLE_PHRASES = {
    "staff": ("someone who works with me", "works with me", "work with me", "my team", "staff", "employee",
              "colleague", "co-worker", "coworker", "partner", "family"),
    "outside": ("agency", "designer", "developer", "freelancer", "contractor", "consultant", "web guy", "it company"),
    "me": ("me", "myself", "mine", "i", "i'm", "i am", "i did", "i do"),  # "I do" and "I'm the admin" answer as Me
}
# "I don't know" and its kin, read whole with their own subject, so their "I'm" or "I do" never names Me.
_UNKNOWN_PHRASES = tuple(  # "really" may stand after the subject: "I really don't know"
    [f"{i}{neg} know" for i in ("", "i ", "i really ") for neg in ("don't", "dont", "do not")]
    + [f"{i}{sure}" for i in ("", "i'm ", "i am ", "i'm really ", "i am really ") for sure in ("not sure", "unsure")]
    + [f"{i}{have}no idea" for i in ("", "i ", "i really ") for have in ("", "have ")]
    + [f"{i}dunno" for i in ("", "i ", "i really ")])
# The cues: negations, the n't contractions written without their apostrophe (a word ending in n't is one too), and
# the exclusions. "but" is a cue, not a clause break, so "anyone but me" stays one clause.
_CUE_PHRASES = tuple(
    "not no nope nah never nobody none neither nor but except besides without isnt wasnt didnt doesnt dont arent "
    "werent cant couldnt wont wouldnt hasnt havent hadnt aint shouldnt mustnt".split()
) + ("other than", "apart from", "instead of", "rather than")
_CLAUSES = re.compile(r"[,;.!?\n]+")
_APOSTROPHES = str.maketrans({c: "'" for c in "\u2019\u2018\u02bc\u02b9`\u00b4\u2032\uff07"})
_LONGEST = 5  # the words in the longest known phrase, "someone who works with me"


class ExactOnly(str):
    """A choice's label that reads only by its number or its exact words, never by its key or by its words inside
    another answer: consent that can mean nothing else, such as letting the AI use the buyer's browser."""


def _one_word(word: str, others: list) -> bool:
    """Whether ``word`` is among ``others``, with a plural and its singular read as one word."""
    def stem(w: str) -> str:
        return w[:-1] if w.endswith("s") and len(w) > 3 else w
    return any(other == word or stem(other) == stem(word) for other in others)


@functools.lru_cache(maxsize=32)
def _lexicon(choices: tuple, exact: tuple = ()) -> dict:
    """Every phrase the reader knows for these choices, as a tuple of words, with what it names: a choice's key, a
    cue, the unknown answer, a word that's never known, or nothing (a filler). The keys in exact are the choices whose
    label is ExactOnly, so their labels add no phrase."""
    keys = [key for key, _label in choices]
    known: dict = {}

    def put(phrase: str, meaning: tuple) -> None:
        known[tuple(_TOKEN.findall(phrase))] = meaning

    for phrase in (*_FILLERS, *_FILLER_PHRASES):
        put(phrase, ("filler", None))
    roles = [key for key in keys if key in _ROLE_PHRASES]
    if roles:  # the "who" questions: the role words name the roles
        for key in roles:
            for phrase in _ROLE_PHRASES[key]:
                put(phrase, ("choice", key))
    else:  # any other question: a word only one choice's label has names that choice, and a shared word names none
        labels = {key: _TOKEN.findall(label.translate(_APOSTROPHES).casefold()) for key, label in choices}
        for word in _NEUTRAL:
            put(word, ("filler", None))
        for key, words in labels.items():
            for word in words:  # a word and its plural are one word: "tags" is shared with "tag"
                alone = word not in _NEUTRAL and not any(_one_word(word, other) for k, other in labels.items()
                                                         if k != key)
                put(word, ("choice", key) if alone else ("filler", None))
            put(key, ("choice", key))
        for key, words in labels.items():  # each label whole, and with "it" for "them" ("I'll do it myself")
            if key not in exact:
                put(" ".join(words), ("choice", key))
                put(" ".join("it" if word == "them" else word for word in words), ("choice", key))
    if "unknown" in keys:
        for phrase in _UNKNOWN_PHRASES:
            put(phrase, ("unknown", None))
    for phrase in _CUE_PHRASES:
        put(phrase, ("cue", None))
    for phrase in _NEVER:
        put(phrase, ("never", None))
    return known

def _read_clause(clause: str, known: dict) -> tuple[set, bool, bool, bool] | None:
    """What one clause names, as (choices, cue, unknown, opened by "but" alone), or None when it holds a word or a
    sign the reader doesn't know, a word that's never known, or "not just", which adds a role."""
    if _BETWEEN.fullmatch(_TOKEN.sub(" ", clause)) is None:
        return None
    words = _TOKEN.findall(clause)
    named, cues, unknown, at, after_cue = set(), [], False, 0, -1
    while at < len(words):
        for size in range(min(_LONGEST, len(words) - at), 0, -1):
            meaning = known.get(tuple(words[at:at + size]))
            if meaning is not None:
                break
        else:
            if not words[at].endswith("n't"):
                return None  # a word the reader doesn't know: only known words count
            meaning, size = ("cue", None), 1
        kind, key = meaning
        if kind == "never" or (words[at] == "just" and at == after_cue):
            return None  # never known, or "not just me", which adds a role and doesn't negate one
        if kind == "choice":
            named.add(key)
        elif kind == "cue":
            cues.append(at)
            after_cue = at + size
        unknown = unknown or kind == "unknown"
        at += size
    return named, bool(cues), unknown, cues == [0] and words[0] == "but"


def read_choice(text: str, choices: tuple) -> str | None:
    """The choice's key a typed answer names, or None, which asks again: its number, its label, or, when every word
    in it is one the reader knows, the one choice named by the last clause that names one with no cue (a negation or
    an exclusion), when no clause after it undoes it and none before it names another. A clause that names two reads
    as None, and so does any word the reader doesn't know. "I don't know" and "not sure" read unknown,
    unless the answer also names a role. An ExactOnly choice reads only by its number or its exact label."""
    raw = (text or "").translate(_APOSTROPHES).strip().casefold()
    keys = [key for key, _label in choices]
    exact = tuple(key for key, label in choices if isinstance(label, ExactOnly))
    if not raw:
        return None
    if raw.rstrip(".").isdigit():
        try:
            number = int(raw.rstrip("."))
        except ValueError:  # a digit int() can't read, such as a superscript: it asks again, never raises
            return None
        return keys[number - 1] if 1 <= number <= len(keys) else None
    bare = raw.rstrip(".!")
    for key, label in choices:
        names = {label.casefold(), label.casefold().rstrip(".")} | (set() if key in exact else {key})
        if raw in names or bare in names:
            return key
    known = _lexicon(tuple(choices), exact)
    reads = []
    for clause in _CLAUSES.split(raw):
        if clause.strip():
            read = _read_clause(clause, known)
            if read is None:
                return None
            reads.append(read)
    # A "but" that opens a clause after one that names a role is a contrast, not an exclusion, so "my agency, but I
    # did" names two roles and asks again. "anyone but me" and "Besides me, my staff" read as before.
    named = [(roles, cue and not (but_only and any(earlier[0] for earlier in reads[:i])), unknown)
             for i, (roles, cue, unknown, but_only) in enumerate(reads)]
    if any(unknown for _roles, _cue, unknown in named):
        return None if any(roles for roles, _cue, _unknown in named) else "unknown"
    plain = [i for i, (roles, cue, _unknown) in enumerate(named) if roles and not cue]
    if not plain:
        return None
    at = plain[-1]
    roles = named[at][0]
    if len(roles) != 1:
        return None  # two roles in one clause: which one is the buyer's?
    role = next(iter(roles))
    for i, (other, cue, _unknown) in enumerate(named):
        if i < at and other and not cue and other != {role}:
            return None  # an earlier clause names another role with nothing undoing it
        if i > at and cue and (not other or role in other):
            return None  # a later clause undoes it ("Me? No.") or names it again with a cue
    return None if role in exact else role  # an ExactOnly choice reads only by its number or its exact label

def read_question(gate: "Gate", text: str) -> tuple[Verdict, str | None]:
    """A discovery question's answer as (verdict, value): a choice question reads one of its choices, and a yes-or-no
    question reads yes or no. The value is None unless the verdict is pass, or refuse for a no."""
    if gate.choices:
        value = read_choice(text, gate.choices)
        return ("pass", value) if value else ("unclear", None)
    if _asks_url(gate):  # the site's address
        value = read_url(text)
        return ("pass", value) if value else ("unclear", None)
    if _asks_id(gate):  # the buyer's GA4 measurement ID, read strictly
        return read_measurement_id(text)
    if _asks_number(gate):  # a count the buyer types, read loosely; a zero records nothing
        verdict, said = read_number(text)
        if verdict == "pass":
            return "pass", said.split()[-1].rstrip(".")
        if verdict == "not_yet" and said == _ZERO_READ and _asks_any_number(gate):  # 0 is a number here
            return "pass", "0"
        return verdict, None
    if _asks_clear_yes(gate):  # only a clear yes or no
        plain = (text or "").strip().strip(".!").strip().lower()
        return {"yes": ("pass", "yes"), "no": ("refuse", "no")}.get(plain, ("unclear", None))
    verdict, _quoted = read_yes(text)
    return verdict, {"pass": "yes", "refuse": "no"}.get(verdict)


# A choice question's replies name the choice, in the product's words, never the buyer's.
_CHOICE_READ_DRAFT = "I'm taking your answer as: {label}."
_CHOICE_UNCLEAR_DRAFT = "I couldn't match your answer to one of the choices. Which number fits best?"


def question_reply(gate: "Gate", verdict: str, value: str | None) -> str:
    """The reply to a question's answer: how it was read, without the buyer's words."""
    if gate.choices:
        if value:
            return _CHOICE_READ_DRAFT.format(label=dict(gate.choices)[value])
        numbered = " ".join(f"{i}. {label}" for i, (_key, label) in enumerate(gate.choices, 1))
        return f"{_CHOICE_UNCLEAR_DRAFT} {numbered}"  # the choice line again
    if _asks_url(gate):  # the address read, never quoted back
        return _URL_READ_DRAFT if value else _URL_UNCLEAR_DRAFT
    if _asks_id(gate):  # the ID read, never quoted back; a UA- ID gets its own line
        return _ID_READ_DRAFT if value else (UA_ID_TYPED_DRAFT if verdict == "refuse" else _ID_UNCLEAR_DRAFT)
    if _asks_number(gate):  # a count, never quoted back: a zero gets the question's own line, if it has one
        check = next(iter(gate.paths.values()))
        if value:
            return _COUNT_READ_DRAFT
        return (check.pause_help or _ELICIT_REPLIES["not_yet"]) if verdict == "not_yet" else (
            check.again or _ELICIT_NUMBER_UNCLEAR)
    if verdict == "pass" and gate.yes_reply:
        return gate.yes_reply
    return _elicit_reply(verdict, (), True)


def _record_answer(gate: "Gate", value: str | None, source: str | None) -> None:
    """Record the buyer's answer to a discovery question as a fact in the buyer's own store (cfmcp_buyer, the gate's
    document: "discovery" unless it names another) under the question's name, with the channel it came through and the
    product that asked. No value records nothing, so the question stays asked. No words are kept: the choice is the
    whole answer, and the journey keeps no copy. Only the buyer's channels call this; no tool hands it an answer."""
    if value is None:
        return
    if gate.on_answer is not None:  # a question that acts on its answer, such as stopping Cloud
        gate.on_answer(value, source)
        return
    from coreforged_mcp.cfmcp_buyer import record
    record(gate.document, gate.step, value, source=source, product=gate.owner)


def _record(journey_path: str, gate: "Gate", verdict: str, source: str | None, words: str | None = None,
            value: str | None = None, path: str | None = None) -> None:
    """Record a channel's verdict where the gate keeps it: a question's answer in the buyer's store, a step's verdict
    under the journey's "gate_verdicts". A way the buyer's own channel refuses goes to the gate's on_refused_way."""
    if gate.question:  # a refused ID records nothing, never a "no" in its place
        fallback = None if _asks_id(gate) else {"pass": "yes", "refuse": "no"}.get(verdict)
        _record_answer(gate, value if value is not None else fallback, source)
        return
    _record_verdict(journey_path, gate.step, verdict, source, words=words)
    if verdict == "refuse" and source in _BUYER_SOURCES and path and gate.on_refused_way is not None:
        gate.on_refused_way(path, source)


def _record_on(path: str, journey_path: str, gate: "Gate", verdict: str, source: str | None,
               words: str | None = None) -> None:
    _record(journey_path, gate, verdict, source, words=words, path=path)


def waiting_on_question(gate: "Gate", journey_state: dict) -> dict | None:
    """The waiting result for a gate whose way follows a question the buyer hasn't answered yet, else None.

    It carries the question itself, so the AI app, the page and the terminal all ask it rather than fall back to the
    gate's first way, which for DAM's tag gate is Cloud's."""
    if gate.asks is None or gate.pick_path is None or gate.pick_path(journey_state) in gate.paths:
        return None
    question = next(iter(gate.asks.paths.values())).buyer_does
    return {"verdict": "not_yet", "assumption": question, "source": None, "waiting": True,
            "asking": [gate.asks.step]}


def _reopen_record(state: dict, gates: dict[str, Gate]) -> dict:
    """The reopen record for a journey saved before the reopen rule shipped: the human steps it marks done with no recorded pass."""
    by_step = {g.step: g for g in gates.values()}
    steps = state.get("steps") if isinstance(state.get("steps"), dict) else {}
    return {"steps": [s for s in steps if s in by_step and human_step_state(state, s, by_step[s]) == "waiting"],
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}


def reopen_on_read(path: str, gates: dict[str, Gate]) -> dict:
    """Read a journey, writing its reopen record the first time it's read after the reopen rule shipped, in one hold of the journey lock.

    A journey with no ``reopened`` key was saved before the reopen rule shipped or has never been read since. Its record lists the human
    steps it marks done with no recorded pass, which then show as waiting until the buyer confirms them. The
    record is written once, so a second read writes nothing, and a step marked done later is never added to it. Step
    records and their proof are left as they are. If the write fails, the old file stays whole (the backup and the
    atomic replace see to that), the record is still returned in memory, and a later read writes it.
    """
    with _lock_beside(path):
        state = _read_journey_unlocked(path)
        if not state.get("version") or REOPENED in state:
            return state
        state[REOPENED] = _reopen_record(state, gates)
        try:
            _write_journey_unlocked(path, state)
        except OSError:
            pass
        return state


def _confirmed_steps(record: object) -> list[str]:
    """The steps a reopen record's confirm has already counted."""
    confirmed = record.get("confirmed") if isinstance(record, dict) else None
    steps = confirmed.get("steps") if isinstance(confirmed, dict) else None
    return [s for s in steps if isinstance(s, str)] if isinstance(steps, list) else []


def reopened_waiting(state: dict) -> list[str]:
    """The steps a journey's reopen record lists that are still marked done with no recorded pass: what one confirm
    would count."""
    record = state.get(REOPENED) if isinstance(state, dict) else None
    listed = record.get("steps") if isinstance(record, dict) else None
    if not isinstance(listed, list):
        return []
    # The confirm is asked once: a step it already counted is left out, so a step the buyer later
    # refuses at its own gate waits on that gate, never on a second confirm.
    confirmed = set(_confirmed_steps(record))
    steps = state.get("steps") if isinstance(state.get("steps"), dict) else {}
    verdicts = state.get("gate_verdicts") if isinstance(state.get("gate_verdicts"), dict) else {}
    waiting = []
    for s in listed:
        if not isinstance(s, str) or s in confirmed:
            continue
        marked, recorded = steps.get(s), verdicts.get(s)
        if (isinstance(marked, dict) and marked.get("status") == "done"
                and not (isinstance(recorded, dict) and recorded.get("verdict") == "pass")):
            waiting.append(s)
    return waiting


def confirm_check(steps: list[str], labels: dict | None = None) -> Check:
    """The confirm's question, naming the steps it covers, asked on the buyer's side as a gate's is."""
    named = "; ".join((labels or {}).get(s, f"step {s}") for s in steps)
    return Check(buyer_does=CONFIRM_QUESTION_DRAFT.format(steps=named), sources=("elicit", "page", "tty"),
                 expects=("yes",))


def _record_confirm(journey_path: str, gates: dict[str, Gate], source: str, words: str | None) -> list[str]:
    """Record a pass for every step the reopen record still covers, with the buyer's words under gate_words, in one
    hold of the journey lock. Returns the steps it counted.

    If the reopen record never reached the disk (the read's own write failed), it's written here, in the same write as
    the passes, so the passes land with it. If this write fails, the error is raised and nothing counts.
    """
    said = words.strip() if isinstance(words, str) else ""
    counted: list[str] = []

    def _updater(state: dict) -> dict:
        if state.get("version") and REOPENED not in state:
            state[REOPENED] = _reopen_record(state, gates)
        counted[:] = reopened_waiting(state)
        if not counted:
            return state
        verdicts = state.setdefault("gate_verdicts", {})
        kept = state.get("gate_words")
        if said and not isinstance(kept, dict):
            kept = state["gate_words"] = {}
        for s in counted:
            verdicts[s] = {"verdict": "pass", "source": source}
            if said:
                kept[s] = said
            elif isinstance(kept, dict):
                kept.pop(s, None)
        state[REOPENED]["confirmed"] = {"steps": _confirmed_steps(state[REOPENED]) + list(counted), "source": source}
        return state
    update_journey(journey_path, _updater)
    return counted


async def confirm_reopened(ctx, journey_path: str, gates: dict[str, Gate], labels: dict | None = None, *,
                           page_answer: str | None = None, tty_answer: str | None = None) -> dict:
    """One confirm for all: the buyer says once that they did the human steps they finished before the reopen rule shipped.

    The answer comes from the buyer's side only, as a gate's does. The page route hands over ``page_answer``, the
    terminal command ``tty_answer``, and otherwise the buyer is asked through ``ctx`` if their app elicits. No tool
    takes an answer. On a yes it records a pass for each step the reopen record still covers, with the buyer's words.
    Any other answer records nothing, and the steps stay waiting.
    """
    covered = reopened_waiting(reopen_on_read(journey_path, gates))
    if not covered:
        return {"verdict": "error", "assumption": NOTHING_TO_CONFIRM_DRAFT, "source": None, "waiting": False,
                "steps": []}
    check = confirm_check(covered, labels)
    if page_answer is not None:
        answer, source = page_answer, "page"
    elif tty_answer is not None:
        answer, source = tty_answer, "tty"
    else:
        answer, source = await _try_elicit(ctx, check), "elicit"
    if not isinstance(answer, str) or not answer.strip():
        return {"verdict": "not_yet", "assumption": "Waiting on the buyer.", "source": None, "waiting": True,
                "steps": covered}
    verdict, assumption = read_answer(answer, check.expects)
    if source == "elicit":
        assumption = _elicit_reply(verdict, check.expects, again=check.again)
    if verdict != "pass":
        return {"verdict": verdict, "assumption": assumption, "source": source, "waiting": False, "steps": covered}
    counted = _record_confirm(journey_path, gates, source, answer)
    if not counted:  # nothing was left to count by the time the passes were written
        return {"verdict": "error", "assumption": NOTHING_TO_CONFIRM_DRAFT, "source": None, "waiting": False,
                "steps": []}
    return {"verdict": "pass", "assumption": assumption, "source": source, "waiting": False, "steps": counted}


# --- A way's first prompt ---
# His words, first-hand (2026-11-03): "Separate it with another question. "Do you see the dashboard?" Or a "we are
# almost done" statement to force a pause", and on a count typed straight away, "A number counts too (Recommended)".
# A way with a pause asks it first, on every channel. Its answer reads only yes, no or a number: a number is the count
# itself, a yes moves to the way's own prompt, a bare no is not yet with the help line, and anything else asks again.
# It never reads a refusal; refusals count only at the way's own prompt. Only a yes ends the pause.

def pause_pending(gate: "Gate", path_name: str, journey_state: dict) -> bool:
    """Whether a way's first prompt still stands before its own: the way has one, and the buyer hasn't said yes to
    it."""
    check = gate.paths.get(path_name)
    passed = journey_state.get("pauses") if isinstance(journey_state.get("pauses"), dict) else {}
    return bool(check is not None and check.pause) and gate.step not in passed


# His words first-hand: "only known words count" and "A number counts too (Recommended)". At the first
# prompt a number is the count only when the whole answer is shaped like one: the number alone, or with known count
# words. A no, a not or another negation, a time word or "step" makes the answer not yet, with the help line, and any
# other word asks again ("I waited 5 minutes, no dashboard" read as 5 users).
_COUNT_WORDS = frozenset(
    "users user people person visitors visitor active i i'm see can there are is about around roughly "
    "approximately yes yeah yep ok okay now right currently just in on the realtime ga4 dashboard report".split())
_NEGATIONS = frozenset(
    "no not nope nah never nothing nobody dont didnt doesnt isnt wasnt cant wont havent hasnt arent aint couldnt "
    "wouldnt".split())
_NOT_A_COUNT = _NEGATIONS | frozenset(
    "n minute minutes min mins second seconds hour hours wait waited waiting later yet step steps".split())
# A number that's a duration or a step is never a count, wherever it stands: GA4's own card says "last 30 minutes".
_DURATION_OR_STEP = re.compile(r"\b\d+\s*(?:minutes?|mins?|seconds?|secs?|hours?|hrs?)\b|\bsteps?\s*\d+\b", re.I)


def _count_words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", (text or "").translate(_APOSTROPHES).lower())


def holds_a_negation(text: str) -> bool:
    """Whether an answer holds a no, a not or another negation, so a number in it is never a count."""
    return any(word in _NEGATIONS or word.endswith("n't") for word in _count_words(text))


def holds_a_no(text: str) -> bool:
    """Whether an answer holds a negation, a time word or "step", so a number in it is never a count."""
    return any(word in _NOT_A_COUNT or word.endswith("n't") for word in _count_words(text))


def count_shaped(text: str) -> bool:
    """Whether the whole answer is shaped like a count: one number, alone or with known count words."""
    words = _count_words(text)
    numbers = [word for word in words if word.isdigit() and word.isascii() or word in ("none", "zero")]
    return len(numbers) == 1 and all(word in _COUNT_WORDS for word in words if word not in numbers)


def read_pause(text: str) -> str:
    """An answer at a way's first prompt: "count" for an answer shaped like a count, "yes", "no" for a negation, a
    time word or "step" (not yet, with help), else "unclear", which asks the first prompt again. A refusal asks again
    too: refusals count only at the way's own prompt."""
    if read_refusal(text)[0] == "refuse":
        return "unclear"
    if holds_a_no(text):
        return "no"
    if count_shaped(text):
        return "count"
    if re.search(r"\d", text or ""):
        return "unclear"  # a number in an answer not shaped like a count never reads as one
    return "yes" if read_yes(text)[0] == "pass" else "unclear"


def pause_passed(journey_path: str, gate: "Gate", source: str | None) -> None:
    """A yes at a way's first prompt, so the way's own prompt comes next."""
    def _passed(state: dict) -> dict:
        passed = state.get("pauses") if isinstance(state.get("pauses"), dict) else {}
        passed[gate.step] = {"source": source, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        state["pauses"] = passed
        return state
    update_journey(journey_path, _passed)


def pause_check(check: Check) -> Check:
    """The first prompt as a check to ask with: its own words, through the way's channels."""
    return Check(buyer_does=check.pause, sources=check.sources, expects=("yes", "number"))


# --- The four failures ---
# A product read decides unpublished_container and preview_only, and the site scan or a typed UA- ID decides ua_id. The
# buyer's own words decide nothing else. Each failure stops the gate with its line.
FAILS_ON_DRAFT = {
    "ua_id": ("Your site still uses an old Universal Analytics ID (UA-), and Universal Analytics no longer collects data. "
              "Your GA4 tag, with its G- ID, needs to replace it. Then we'll check again."),
    "unpublished_container": ("Your site loads a Tag Manager container that was never published, so its tags "
                              "don't run for visitors. In Tag Manager, click Submit, then Publish, and we'll check "
                              "again."),
    "preview_only": ("Your Tag Manager container is live, but the GA4 tag isn't in its published version, so it "
                     "only fires in Preview. Publish the container with the tag in it, and we'll check again."),
    # An environment's snippet (gtm_auth and gtm_preview) with no GA4 hit: publishing can't change it.
    "preview_only:environment": ("Your site loads a Tag Manager environment's snippet, but not your live container "
                                 "and I can't see any GA4 tag firing from it. In Tag Manager, open Admin, then \"Install Google Tag "
                                 "Manager\" which will show you both a \"script\" and \"no script\" versions of code to put on your site. If you have access, put that live snippet on your site in place of this one, or have the web developer with access do it and we'll check "
                                 "again."),
}

# The buyer's own word resolving a failure a read saw, worded as theirs and recorded from their channel.
RESOLVED_DRAFT = {
    "published": "You told me you published it, so I'm taking your word and moving on.",
    "swapped": "You told me you put the live snippet on, so I'm taking your word and moving on.",
    "access": "You told me you can see your property in Google Analytics, so I'm moving on.",
    "measurement_id": "Your Measurement ID is on record, so I'm moving on.",
    "consent": "You told me your consent choice works as it should, so I'm moving on.",
    "key_events": "Your count of key events is on record, so I'm moving on.",
    "report_users": "Your number from the reports is on record, so I'm moving on.",
    "dashboard_users": "Your number from the dashboard is on record, so I'm moving on.",
    "dashboard_pages": "You told me your dashboard shows those pages, so I'm moving on.",
    "bigquery_active": "You told me your BigQuery link shows Active, so I'm moving on.",
    "no_consent_tool": "You confirmed your site uses no consent tool, so I'm moving on.",  # his words, 5b
    "cart_adds": "Your count of cart adds is on record, so I'm moving on.",
}


def typed_ua(check: Check, text: str | None) -> bool:
    """Whether the buyer typed a UA- ID at a way that fails on one: the one failure their own words decide."""
    return bool(text) and "ua_id" in check.fails_on and bool(_UA_ID.search(text))


def _typed_failure(path_name: str, journey_path: str, gate: "Gate", check: Check, text: str | None,
                   source: str) -> dict | None:
    """A typed UA- ID fails the way, recorded with the buyer's words like any verdict, else None."""
    if not typed_ua(check, text):
        return None
    _record_on(path_name, journey_path, gate, "error", source, words=text)
    return {"verdict": "error", "assumption": FAILS_ON_DRAFT["ua_id"], "source": source, "waiting": False}


# --- The site's address, typed by the buyer: the only URL the site scan reads ---
_URL_READ_DRAFT = "Thanks. I'll check your site from that address."
_URL_UNCLEAR_DRAFT = "That doesn't look like a web address. Type it starting with https://."


def read_url(text: str | None) -> str | None:
    """A web address: http or https, with a host, no spaces, and no user name or password in it, else None."""
    import urllib.parse
    url = (text or "").strip()
    if not url or any(ch.isspace() for ch in url):
        return None
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or "@" in parts.netloc:
        return None
    return url


def _asks_url(gate: "Gate") -> bool:
    return any("url" in check.expects for check in gate.paths.values())


async def answer_from_buyer(
    ctx,
    gate: Gate,
    path_name: str,
    journey_path: str,
    *,
    page_answer: str | None = None,
) -> dict:
    """Get the buyer's answer through the sources declared on this gate path.

    Tries sources in order: ``read`` runs the check function against journey state,
    ``elicit`` uses MCP elicitation if the client supports it, ``page`` reads the answer
    the welcome page's gate route passes as ``page_answer``, ``tty`` prompts at the
    terminal behind ``_at_a_terminal()``. Records the verdict in the journey file on pass,
    refuse, or error, with the buyer's own words when they typed an answer (elicit or page).

    This is the single entry point for both the gateway's gate tool and the
    welcome page's POST handler. The agent never passes the buyer's answer text:
    ``page_answer`` is for the page route alone, no tool takes it, and a path that
    doesn't declare ``page`` among its sources ignores it.
    """
    if path_name not in gate.paths:
        return {"verdict": "error",
                "assumption": f"No path {path_name!r} on gate {gate.step!r}.",
                "source": None, "waiting": False}

    check = gate.paths[path_name]
    journey_state = read_journey(journey_path)
    paused = not gate.question and pause_pending(gate, path_name, journey_state)  # its first prompt first (5c)

    for source in check.sources:
        if source == "read" and check.passes is not None:
            verdict = await _read_off_loop(check, journey_state)  # off the loop
            if isinstance(verdict, str) and verdict.startswith("resolved_by:"):  # the buyer's word answered it (1e)
                _, source, why, kind = (verdict.split(":") + ["", "", ""])[:4]
                if source in ("elicit", "page", "tty"):
                    _record_on(path_name, journey_path, gate, "pass", source)
                    return {"verdict": "pass", "source": source, "waiting": False, "resolved": kind,
                            "assumption": RESOLVED_DRAFT.get(why, RESOLVED_DRAFT["published"])}
                verdict = "not_yet"
            if isinstance(verdict, str) and verdict.startswith("fails_on:"):  # a product read names a failure
                condition, _, detail = verdict.split(":", 1)[1].partition(":")  # and its kind (1d)
                if condition in check.fails_on:
                    _record_on(path_name, journey_path, gate, "error", "read")
                    return {"verdict": "error", "source": "read", "waiting": False, "fails_on": condition,
                            "assumption": failure_line(check, condition, detail)}
                verdict = "not_yet"
            if isinstance(verdict, str):
                if verdict == "pass":
                    _record_on(path_name, journey_path, gate, "pass", "read")
                    return {"verdict": "pass", "assumption": "The product confirmed it.",
                            "source": "read", "waiting": False}
                if verdict in ("error", "refuse"):
                    assumption = "The product found an error." if verdict == "error" else "I checked, and it isn't showing yet."
                    _record_on(path_name, journey_path, gate, verdict, "read")
                    return {"verdict": verdict, "assumption": assumption,
                            "source": "read", "waiting": False}
                # not_yet falls through to the next source

        if source == "elicit" and paused:  # the first prompt; a yes asks the way's own next, and a number is the count
            answer = await _try_elicit(ctx, pause_check(check))
            failed = _typed_failure(path_name, journey_path, gate, check, answer, "elicit")
            if failed:
                return failed
            reading = read_pause(answer) if answer is not None else None
            if reading in ("no", "unclear"):
                verdict = "not_yet" if reading == "no" else "unclear"
                reply = check.pause_help if reading == "no" else (check.pause_again or check.pause)  # its own ask (5d)
                return {"verdict": verdict, "assumption": reply, "source": "elicit", "waiting": False}
            if reading == "yes":  # a yes ends the pause; a number is read as the count, with no pause record
                pause_passed(journey_path, gate, "elicit")
                answer = await _try_elicit(ctx, check)
            if answer is not None:
                failed = _typed_failure(path_name, journey_path, gate, check, answer, "elicit")
                if failed:
                    return failed
                verdict, _quoted = read_answer(answer, check.expects)
                _record_on(path_name, journey_path, gate, verdict, "elicit", words=answer)
                return {"verdict": verdict, "assumption": _elicit_reply(verdict, check.expects, gate.question, check.again),
                        "source": "elicit", "waiting": False}
            continue
        if source == "elicit":
            answer = await _try_elicit(ctx, check)
            if answer is not None and gate.question:  # a discovery question: its choice, never the buyer's words
                verdict, value = read_question(gate, answer)
                _record_answer(gate, value, "elicit")
                return {"verdict": verdict, "assumption": question_reply(gate, verdict, value),
                        "source": "elicit", "waiting": False}
            if answer is not None:
                failed = _typed_failure(path_name, journey_path, gate, check, answer, "elicit")
                if failed:
                    return failed
                verdict, _quoted = read_answer(answer, check.expects)
                _record_on(path_name, journey_path, gate, verdict, "elicit", words=answer)
                return {"verdict": verdict, "assumption": _elicit_reply(verdict, check.expects, gate.question, check.again),
                        "source": "elicit", "waiting": False}

        if source == "page" and page_answer is not None and (gate.choices or _asks_url(gate) or _asks_id(gate)
                                                            or _asks_clear_yes(gate) or _asks_number(gate)):  # a choice, address or ID
            verdict, value = read_question(gate, page_answer)
            _record_answer(gate, value, "page")
            return {"verdict": verdict, "assumption": question_reply(gate, verdict, value),
                    "source": "page", "waiting": False}

        if source == "page" and page_answer is not None and paused:  # the first prompt, answered on the page (5c)
            failed = _typed_failure(path_name, journey_path, gate, check, page_answer, "page")
            if failed:
                return failed
            reading = read_pause(page_answer)
            if reading == "yes":
                pause_passed(journey_path, gate, "page")
                return {"verdict": "not_yet", "assumption": check.buyer_does, "source": "page", "waiting": True}
            if reading == "no":
                return {"verdict": "not_yet", "assumption": check.pause_help, "source": "page", "waiting": False}
            if reading == "unclear":  # its own question again, never the count's line or a refusal's
                return {"verdict": "unclear", "assumption": check.pause_again or check.pause,
                        "source": "page", "waiting": False}
        if source == "page" and page_answer is not None:
            failed = _typed_failure(path_name, journey_path, gate, check, page_answer, "page")
            if failed:
                return failed
            verdict, assumption = read_answer(page_answer, check.expects)
            assumption = unclear_line(check, verdict, assumption)  # the way's own line
            _record_on(path_name, journey_path, gate, verdict, "page", words=page_answer)
            return {"verdict": verdict, "assumption": assumption,
                    "source": "page", "waiting": False}

        if source == "tty":
            pass

    return {"verdict": "not_yet", "assumption": "Waiting on the buyer.",
            "source": None, "waiting": True}


_ELICIT_TIMEOUT_S = 180.0
_elicit_open = False


async def _try_elicit(ctx, check: Check) -> str | None:
    """Try MCP elicitation if the client declared it. Returns the answer text or None.

    Respects the dock's timeout and the one-open-question rule: only one elicitation
    form at a time, so the buyer is never asked two questions at once."""
    global _elicit_open
    if _elicit_open:
        return None
    if ctx is None:
        return None
    session = getattr(ctx, "session", None)
    if session is None:
        return None
    client_params = getattr(session, "client_params", None)
    capabilities = getattr(client_params, "capabilities", None) if client_params else None
    elicitation = getattr(capabilities, "elicitation", None) if capabilities else None
    if elicitation is None:
        return None
    if getattr(elicitation, "form", None) is None and getattr(elicitation, "url", None) is not None:
        return None
    _elicit_open = True
    try:
        import asyncio
        result = await asyncio.wait_for(session.elicit_form(
            message=asked_as(check),
            requestedSchema={"type": "object", "properties": {
                "answer": {"type": "string", "title": check.buyer_does},
            }},
        ), timeout=_ELICIT_TIMEOUT_S)
        action = getattr(result, "action", None)
        if action != "accept":
            return None
        content = getattr(result, "content", None)
        if content is None:
            return None
        answer = content.get("answer") if isinstance(content, dict) else None
        return answer if isinstance(answer, str) else None
    except (TimeoutError, Exception):
        return None
    finally:
        _elicit_open = False


def resolve_gate_path(gate: Gate, journey_state: dict) -> str:
    """Pick the gate path from the buyer's discovery answers.

    A gate that declares ``pick_path`` is asked first: the path it names, if the gate has it,
    is the one. Otherwise this looks at ``active_paths`` in the journey state and returns the
    first of the gate's declared paths that appears there, or ``"default"`` when nothing
    matches. The caller never picks the path — the journey state does.
    """
    if gate.pick_path is not None:
        picked = gate.pick_path(journey_state)
        if picked in gate.paths:
            return picked
    active = journey_state.get("active_paths", [])
    for path_name in gate.paths:
        if path_name in active:
            return path_name
    return "default"


def resolve_page_path(gate: Gate, journey_state: dict) -> str:
    """Pick the path a page answer is for.

    The journey picks it, as for any gate (``resolve_gate_path``). When the journey names
    none of the gate's paths, it is the first path that takes a page answer, else the
    gate's first path. The page's payload never names it. ``answer_from_buyer`` then
    reads the answer only if that path declares ``page`` among its sources.
    """
    picked = resolve_gate_path(gate, journey_state)
    if picked in gate.paths:
        return picked
    if waiting_on_question(gate, journey_state) is not None:
        return ""  # no way yet: the buyer answers the gate's question first, never the first way by default
    for path_name, check in gate.paths.items():
        if "page" in check.sources:
            return path_name
    return next(iter(gate.paths), picked)


def _load_installed_journey(plugin: str, folder: str, path: str):
    """The journey.py of the copy installed at ``folder``, loaded for this call alone, or None for one that is refused or
    won't load. Once a release key is pinned (cfmcp_kit_signature.enforcing), a CoreForged kit's is read only after its
    folder passes check_installed, and then from its source alone: check_installed lets a timestamp .pyc stand, because
    no kit is loaded from a cache, so the default loader could run bytecode that the signed file never produced. Any
    failure to check counts as a refusal. With no key pinned, or for a name that is not a kit, it loads as it always did."""
    import importlib.util
    from coreforged_mcp import cfmcp_kit_signature as kit_signature

    name = f"_coreforged_gate_journey_{plugin}"
    loader = None
    if kit_signature.is_kit(plugin) and kit_signature.enforcing():
        try:
            kit_signature.check_installed(folder, plugin)
        except Exception:
            return None
        loader = kit_signature.SourceOnlyLoader(name, path)
    try:
        spec = importlib.util.spec_from_file_location(name, path, loader=loader)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    except Exception:
        return None
    return module


def product_journey(plugin: str):
    """The journey module of a product that declares gates, found where this process can reach it, or None.

    The wheel carries neither DAM nor Paid Media, so a buyer's install has no coreforged_mcp.plugins.<plugin>. The
    buyer's copy is in ~/.coreforged/plugins/<plugin>, and the gateway docks it as a package of its own. So, in order:
    the journey the docked product's own server imported (the gateway registers the server as _coreforged_plugin_<plugin>),
    which is the copy its tools use and which passed the kit check when it docked; else the installed folder's
    journey.py, loaded for this call alone and left out of sys.modules, which is how the buyer's own terminal, a process
    with nothing docked, reaches it; else the copy in the source tree, which a source checkout has and the wheel does
    not. Once a release key is pinned (cfmcp_kit_signature.enforcing), the installed folder of a CoreForged kit is held
    first to the record the key signed (check_installed), as the dock holds it, and its journey.py is read from its
    source alone. A folder that fails has no journey, and this goes on to the source tree. With no key pinned, as in a
    development build, the installed journey.py loads as before. ``plugin`` is a plugin's name from the caller's own
    list, never a payload's.
    """
    import importlib
    import sys

    def holds_gates(module) -> bool:
        return (module is not None and isinstance(getattr(module, "GATES", None), dict)
                and isinstance(getattr(module, "JOURNEY_PATH", None), str))

    docked = getattr(sys.modules.get(f"_coreforged_plugin_{plugin}"), "journey", None)
    if holds_gates(docked):
        return docked
    folder = os.path.join(os.path.expanduser("~"), ".coreforged", "plugins", plugin)
    installed = os.path.join(folder, "journey.py")
    if os.path.isfile(installed):
        module = _load_installed_journey(plugin, folder, installed)
        if holds_gates(module):
            return module
    try:
        module = importlib.import_module(f"coreforged_mcp.plugins.{plugin}.journey")
    except ImportError:
        return None
    return module if holds_gates(module) else None


def _serves(journey) -> bool:
    """Whether a journey gives the owner a step to answer: one that declares at least one gate. A journey whose GATES is
    empty has none, so it is not served, and nothing raises."""
    return journey is not None and bool(journey.GATES)


def _table_kit(name: object):
    """The product in the product table (the KeyRing aside) that ``name`` stands for, a kit's plugin name or its principal,
    or None. ``name`` may be a payload's, so one that isn't a string, or that no kit in the table has, is None."""
    if not isinstance(name, str):
        return None
    from coreforged_mcp.cfmcp_product_install import catalog
    products = [product for product in catalog() if not product.bundled]
    return (next((p for p in products if p.plugin == name), None)
            or next((p for p in products if p.principal == name), None))


def gate_kits() -> list:
    """The kits whose steps the buyer answers on the page and at the terminal, as (Product, journey module) pairs in the
    product table's order: each kit in the table (cfmcp_product_install.catalog, the KeyRing aside) whose journey is found
    where the buyer has it (product_journey) and declares at least one gate. A kit whose journey declares none, or that has
    no journey here, is left out and nothing raises. A plugin that isn't in the table is never in it, whatever its journey
    declares. A kit that joins the table later and ships a journey with GATES is served with no change here."""
    from coreforged_mcp.cfmcp_product_install import catalog
    kits = []
    for product in catalog():
        journey = None if product.bundled else product_journey(product.plugin)
        if _serves(journey):
            kits.append((product, journey))
    return kits


def gate_kit(name: object):
    """The (Product, journey module) pair among gate_kits() that ``name`` stands for: a kit's plugin name or its principal
    (digital-analytics or dam), else None. Only that kit's journey is looked for. ``name`` may be a payload's, so one that
    isn't a string, or that no kit in the table has, is None, as is a kit whose journey declares no gate."""
    product = _table_kit(name)
    journey = product_journey(product.plugin) if product is not None else None
    return (product, journey) if _serves(journey) else None


def refused_kit(name: object):
    """The Product ``name`` stands for (a kit's plugin name or its principal) when a journey of it is installed in the
    buyer's home and no journey of it can be used here, because the installed copy was refused at its check or would not
    load; else None. The terminal says so of such a copy, in place of calling a product in the table unknown."""
    product = _table_kit(name)
    if product is None:
        return None
    installed = os.path.join(os.path.expanduser("~"), ".coreforged", "plugins", product.plugin, "journey.py")
    return product if os.path.isfile(installed) and product_journey(product.plugin) is None else None


def copy_failed_its_check(plugin: str) -> bool:
    """Whether the copy of ``plugin`` installed in the buyer's home fails the check product_journey holds a CoreForged kit's
    copy to: once a release key is pinned (cfmcp_kit_signature.enforcing), its folder must pass check_installed, and any
    failure to check counts as a refusal. False with no key pinned, for a name that is not a kit, and for a copy that passes
    the check: such a copy that gives no journey would not load. refused_kit says a copy was refused or would not load; this
    says which, so the terminal can tell the buyer the true one."""
    from coreforged_mcp import cfmcp_kit_signature as kit_signature
    if not (kit_signature.is_kit(plugin) and kit_signature.enforcing()):
        return False
    folder = os.path.join(os.path.expanduser("~"), ".coreforged", "plugins", plugin)
    try:
        kit_signature.check_installed(folder, plugin)
    except Exception:
        return True
    return False


# His approved line for when every way has been tried (2026-10-22).
HUMAN_GUIDE_LINE = "None of the ways worked, so here's how to do this step by hand."


def _route_to_the_guide(journey_path: str, gate: Gate) -> None:
    """Record that a gate's step went to the human guide, with its section. A later pass on the
    gate clears it (_record_verdict), so the walk resumes."""
    def _updater(state: dict) -> dict:
        guide = state.get("human_guide") if isinstance(state.get("human_guide"), dict) else {}
        guide[gate.step] = {"section": gate.guide_section, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        state["human_guide"] = guide
        return state
    update_journey(journey_path, _updater)


async def walk_gate(ctx, gate: Gate, journey_path: str,
                    start_path: str = "") -> dict:
    """Try paths in order. On refuse + next_path, move to the next path. When all paths
    refuse or on_refuse is human_guide, return refuse with routed_to='human_guide'.

    This is the function the MCP gate tools call — it handles the full walk including
    on_refuse routing, stage_after (a stub), and verdict recording.

    When ``start_path`` is empty, the path is resolved from the journey state's
    ``active_paths`` (the buyer's discovery answers). The caller never chooses the path.
    """
    if not start_path:
        journey_state = read_journey(journey_path)
        waiting = waiting_on_question(gate, journey_state)
        if waiting is not None:  # the way follows an answer the buyer hasn't given: ask that, never default
            return waiting
        start_path = resolve_gate_path(gate, journey_state)

    paths = list(gate.paths)
    start_idx = 0
    if start_path and start_path in gate.paths:
        start_idx = paths.index(start_path)

    for i in range(start_idx, len(paths)):
        path_name = paths[i]
        result = await answer_from_buyer(ctx, gate, path_name, journey_path)
        result["path"] = path_name
        if result["verdict"] != "refuse" or gate.question:  # a question's no is an answer, not a refused way
            if result["verdict"] == "pass" and gate.stage_after is not None:
                result["stage_after"] = gate.stage_after
            return result
        if gate.on_refuse != "next_path":
            result["routed_to"] = "human_guide"
            _route_to_the_guide(journey_path, gate)
            return result

    _route_to_the_guide(journey_path, gate)
    return {"verdict": "refuse", "assumption": HUMAN_GUIDE_LINE,
            "source": None, "waiting": False, "routed_to": "human_guide"}


def failure_line(check: Check, condition: str, detail: str = "") -> str:
    """A failure's sentence for the buyer: the way's own line first, then the shared FAILS_ON_DRAFT."""
    own = dict(check.fails_on_lines)
    for key in (f"{condition}:{detail}", condition):
        if key in own:
            return own[key]
    return FAILS_ON_DRAFT.get(f"{condition}:{detail}", FAILS_ON_DRAFT.get(condition, "The product found an error."))



# --- The buyer's GA4 measurement ID, as a discovery question's answer ---
# His decision (the default): IDs read strictly. A G- ID passes; a UA- ID is no GA4 property, so nothing is recorded and
# the buyer hears the plan's sentence 4; anything else, a GTM- container ID included, is asked again.
_MEASUREMENT_ID = re.compile(r"\bG-([A-Z0-9]{4,14})\b", re.I)
UA_ID_TYPED_DRAFT = ("That's a Universal Analytics ID. Universal Analytics no longer collects data, so we "
                     "need your GA4 Measurement ID, which starts with G-.")
_ID_READ_DRAFT = "Thanks, I've noted your Measurement ID."
_ID_UNCLEAR_DRAFT = ("I couldn't find a Measurement ID in your answer. It starts with G-, and it's in Google "
                     "Analytics under Admin (bottom left corner, might look like a picture of a gear), then Data streams (right hand side, usually the top of the list). You might need to click the blue \"Add stream\" button in the upper right if there is no stream. If there is one, click it and the Measurement ID is in the upper right corner.")


_COUNT_READ_DRAFT = "Thanks, I've noted the count."


def _asks_number(gate: "Gate") -> bool:
    """A question that takes a count: read loosely, as the tag gate's count is."""
    return gate.question and any({"number", "any_number"} & set(check.expects) for check in gate.paths.values())


def _asks_any_number(gate: "Gate") -> bool:
    """A count where 0 is an answer too, such as yesterday's users in the reports."""
    return gate.question and any("any_number" in check.expects for check in gate.paths.values())


def _asks_clear_yes(gate: "Gate") -> bool:
    """A question read strictly: only "yes" or "no" counts (his decision for consent)."""
    return any("clear_yes" in check.expects for check in gate.paths.values())


def _asks_id(gate: "Gate") -> bool:
    return any("id" in check.expects for check in gate.paths.values())


def read_measurement_id(text: str) -> tuple[Verdict, str | None]:
    """(verdict, value): a G- ID passes, upper-cased; a UA- ID is refused with nothing recorded; else unclear.

    The shape is GA4's own, G- and ten capital letters or digits. A shorter or longer one passes only with a digit in
    it, so a word such as "G-Suite" or "g-mail" is never read as an ID."""
    text = text or ""
    if _UA_ID.search(text):
        return "refuse", None
    for found in _MEASUREMENT_ID.finditer(text):
        body = found.group(1).upper()
        if len(body) == 10 or any(c.isdigit() for c in body):
            return "pass", f"G-{body}"
    return "unclear", None
