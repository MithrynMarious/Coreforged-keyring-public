"""The KeyRing's record of the names it has held before: a name that was on the ring and was taken off it.

Taking a key off the ring is not gated (cfkr_remove.py): it lowers exposure. Putting a name back is another matter.
A new name goes on without a terminal, but a name the ring held before is not new: `keyring remove NAME`, then
`keyring add NAME` with someone else's value, swaps the key the way `--replace` does. So the ring keeps this
record, and `add`, `oauth`, the Anthropic proxy and consolidate treat a name in it as a replace
(cfkr_intake._gate_a_replace).

The record is held_names.json in the KeyRing's folder, one of the signed control files (cfkr_control_signing): it is
refused when it is edited on disk, and `keyring sign-control` signs it with the others. A record that is refused, or
that is missing while the KeyRing holds its signature, stops every writer that reads it; that is the fail-closed
answer, and the way back is the re-sign. The record is made by the first removal, so a ring that never lost a key
has none. A name is taken out of it when the key is stored again. The registry that holds its signature is checked too
(cfkr_control_signing), so taking the record's line out of the registry and deleting the record is refused, never read as
a ring that never lost a key.

Every function here reads and writes under a lock of its own (held_names.lock), taken inside the records' lock
where a caller holds that one, never the other way round.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import cfkr_control_signing as control_signing  # noqa: E402
import cfkr_crypto as crypto  # noqa: E402
from cfkr_keyring_paths import user_keyring_dir  # noqa: E402

IDENTITY = "held_names.json"

# What re-signing does to a list that is gone, said once for every place that tells a person (the list's refusals, the
# registry's, and sign-control's question).
STARTS_EMPTY = ("Re-signing starts the list again, empty, so any key removed earlier can then be added back without the "
                "KeyRing asking you.")


_PLAIN_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")  # the gateway's check for a word of a terminal line (cfmcp_gate._command)


def plain_word(value) -> bool:
    """Whether ``value`` is a plain word: letters, digits, dots, dashes and underscores, and never first a dash or a dot. A plain
    word goes into a command as one word and can't read as an option or break out of a code block. Every text that puts a name
    from outside into a command (a key's name, a host) asks this first."""
    return isinstance(value, str) and _PLAIN_NAME.fullmatch(value) is not None


def remove_command(name) -> str | None:
    """``coreforged-mcp keyring remove NAME`` as a line to run, or None when NAME isn't a plain word (plain_word), so no command is
    built from a name that could read as an option, or as more than one word, or break out of a code block. Every text here that
    puts a key's name in a command asks this first."""
    return f"coreforged-mcp keyring remove {name}" if plain_word(name) else None


def then_remove_again(name: str) -> str:
    """The lines that follow a refusal whose way back is the re-sign: a re-sign leaves the key just removed off the list, so
    the removal is run again once it is done. A name that isn't a plain word gets no command (remove_command)."""
    again = remove_command(name)
    head = "\nAfter you re-sign, run the remove command again so the list records it"
    return f"{head}:\n    {again}" if again else head + "."


class HeldNamesRefused(Exception):
    """The record could not be read, is not validly signed, or could not be written. The message never carries a
    key's value; it names the record by its path and, where there is one, the way back. ``why`` is the reason alone,
    for a warning that already says the list could not be updated."""

    def __init__(self, message: str, why: str | None = None, *, again: bool = False):
        super().__init__(message)
        self.why = why or message
        self.again = again  # True only for a write that failed, which running the command again can finish


def path() -> str:
    return os.path.join(user_keyring_dir(), IDENTITY)


def _load(p: str) -> set:
    """The names in the record at ``p``, once it verifies. A record edited on disk, or missing while the KeyRing
    holds its signature, is refused: an absent record would read as a ring that never lost a key."""
    try:
        control_signing.verify(p, IDENTITY)
    except control_signing.ControlFileRefused as e:
        raise HeldNamesRefused(str(e)) from None
    if not os.path.exists(p):  # an absent record reads as one that never was only while the signatures are whole
        try:
            registry = control_signing.require_whole()
        except control_signing.ControlFileRefused:
            raise HeldNamesRefused(
                f"the KeyRing's list of removed keys ({p}) is missing, and the KeyRing's signatures can't be checked, so "
                f"it can't tell which keys were removed. {STARTS_EMPTY} If you didn't delete it, close your AI apps "
                f"first. Then run this yourself at a terminal:\n    {control_signing.RESIGN_COMMAND}",
                "it is missing") from None
        if registry is not None and IDENTITY in registry["sigs"]:
            raise HeldNamesRefused(
                f"the KeyRing's list of removed keys ({p}) is missing, so it can't tell which keys were removed. "
                f"{STARTS_EMPTY} If you didn't delete it, close your AI apps first. Then run "
                f"this yourself at a terminal:\n    {control_signing.RESIGN_COMMAND}", "it is missing")
        return set()
    try:
        with open(p, encoding="utf-8") as f:
            names = json.load(f)["removed"]
        if not isinstance(names, list) or not all(isinstance(n, str) and n for n in names):
            raise ValueError("not a list of names")
    except (OSError, ValueError, KeyError, TypeError):
        raise HeldNamesRefused(
            f"the KeyRing's list of removed keys ({p}) could not be read, so it can't tell which keys were removed. If "
            f"you edited it, undo the edit, then run this yourself at a terminal:\n    {control_signing.RESIGN_COMMAND}",
            "it could not be read") from None
    return set(names)


def is_lost() -> bool:
    """Whether the list is missing in a way a re-sign would forget what it held: the file is not there, and the
    KeyRing can't say it was never written (the registry names it, or the registry or the key can't be checked). A ring
    that never lost a key has no list and is not lost."""
    p = path()
    if os.path.exists(p):
        return False
    try:
        _load(p)
    except HeldNamesRefused:
        return True
    return False


def removed() -> frozenset:
    """The names the ring held and let go of. Raises HeldNamesRefused for a record that does not verify."""
    return frozenset(_load(path()))


def _write(p: str, names: set) -> None:
    control_signing.check_before_write(p)  # a record edited on disk is refused, never blessed
    os.makedirs(os.path.dirname(os.path.abspath(p)), exist_ok=True)
    tmp = p + ".tmp"
    data = (json.dumps({"removed": sorted(names)}, indent=2, ensure_ascii=False) + "\n").replace(
        "\n", os.linesep).encode("utf-8")
    try:
        with open(tmp, "wb") as f:  # the text file's bytes, and the only bytes signed
            f.write(data)
        crypto._replace(tmp, p)
        control_signing.record_write(p, data)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise


def _update(change) -> None:
    p = path()
    try:
        with crypto.store_lock(os.path.join(user_keyring_dir(), "held_names")):
            names = _load(p)
            changed = change(set(names))
            if changed != names:
                _write(p, changed)
    except HeldNamesRefused:
        raise
    except (control_signing.ControlFileRefused, crypto.StoreWriteRefused) as e:
        raise HeldNamesRefused(str(e), again=isinstance(e, crypto.StoreWriteRefused)) from None
    except OSError as e:
        raise HeldNamesRefused(f"the KeyRing's list of removed keys ({p}) could not be written ({type(e).__name__}).",
                               type(e).__name__, again=True) from None


def record_removed(name: str) -> None:
    """Put ``name`` in the record: the ring held it and has let it go. Raises HeldNamesRefused."""
    _update(lambda names: names | {name})


def record_back(names) -> None:
    """Take each of ``names`` out of the record: the key is stored again. Nothing is written when none was in it.
    Raises HeldNamesRefused."""
    gone = set(names)
    _update(lambda held: held - gone)
