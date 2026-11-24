"""Take a secret off the KeyRing on purpose.

A store shrinks only by names someone gave it, and this is the door for that: `coreforged-mcp
keyring remove <name>` (cfkr_intake.cmd_remove) and the keyring_remove_secret tool each come here, each
naming one key exactly. A name is never a pattern. Removal is not gated by cfkr_intake_gate: taking
a key off the ring lowers exposure, so it works while an out-of-date DAM is installed and adding
does not.

A secret is on the ring in three places, and a product's setup check reads the manifest, not the
store, so all three go together: its value in the store, its manifest entry and its grants. A name
found in any of them is removed from each, so a removal that stopped part-way finishes when it is
run again. Nothing here prints, logs or returns a value.

The names a claim writes (identity-shard-<product> and its companions) are the buyer's license
record, not ordinary secrets: `coreforged-mcp unclaim` removes them together, so both doors refuse
them and name it.

A caller whose last key this was is dropped from the grants in the same write, because no command
removes a caller and an empty entry would stay for good (_drop_emptied_callers).
"""
from __future__ import annotations

import datetime
import json
import os
import re

import cfkr_crypto as crypto
from cfkr_keyring_paths import user_keyring_dir
import cfkr_control_signing as control_signing  # sign what remove writes
import cfkr_held_names as held_names  # the names the ring lets go of: putting one back takes a terminal

# A secret name has no whitespace, control characters or wildcards. Anything with one is refused
# outright, so a pattern typed by mistake or sent by a caller is never read as one.
_EXACT = re.compile(r"[^\s*?\[\]\x00-\x1f\x7f]{1,256}")

# The entries of the grants that are not a caller: 'default' is what a launch with no COREFORGED_CALLER runs as,
# '_default' is where an unlisted caller falls back to, and the two admin names are never served by the tools. A grant
# can't go to any of them (cfkr_intake._NOT_A_CALLER, the same four), so a removal leaves none behind as an empty caller.
_RESERVED = frozenset({"default", "_default", "admin", "_admin"})


class RemoveRefused(Exception):
    """The removal was refused, or stopped part-way. Its message says which and never carries a value, and its
    category says what a caller can do next: validation, transient, business or internal."""

    def __init__(self, message: str, category: str = "internal", reply: str | None = None):
        super().__init__(message)
        self.category = category
        self.reply = reply or message  # the words for the AI's tool, with no path that names the buyer's account


class RemoveIncomplete(RemoveRefused):
    """The removal stopped part-way: something is already off the ring and a later step failed. What
    was taken off is in the checkout ledger as a 'partial' line, so a caller writes no line of its own;
    the message says what is left, and says so when the ledger could not be written either. The same call
    finishes it, so it is transient, and ``partial`` names what is already off the ring, never a value."""

    def __init__(self, message: str, partial: dict | None = None):
        super().__init__(message, "transient")
        self.partial = partial or {}


def is_exact_name(name) -> bool:
    return isinstance(name, str) and _EXACT.fullmatch(name) is not None


# The four names identity.py's claim writes into the store: the shard and the product, once under the
# product's own name and once as the legacy pair that points at the latest claim.
_LICENSE_RECORD = re.compile(r"identity-(?:shard|product)(?:-(?P<product>.+))?")


# A product's slug as `unclaim --product` takes it. Only a value that looks like one is ever put in a command.
_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")


def _pointed_at(store: str) -> str | None:
    """The product the two legacy license keys point at (the latest claim), or None if the store can't say.
    Failing to read it never changes a refusal: the sentence just stays general."""
    try:
        with open(store, encoding="utf-8") as f:
            held = crypto.decrypt_store(f.read())
    except Exception:
        return None
    product = held.get("identity-product") if isinstance(held, dict) else None
    return product if isinstance(product, str) and _SLUG.fullmatch(product) else None


def license_record_refusal(name, store: str | None = None) -> str | None:
    """The refusal for a name that belongs to a license record, which names the `coreforged-mcp unclaim` that
    removes it; None for any other name.

    A product's own names name that product. The two legacy names hold the latest claim and name no product, and
    a bare `unclaim` removes every product's record, so the sentence says what each form reaches. Given the
    ``store`` to read (the command's door), it also names the product the legacy keys point at. The tool's door
    passes none, so a caller it refuses learns nothing from the ring. The product of a product's own names is whatever the name
    that was given says, so it goes into a command only when it is a slug (_SLUG); any other gets a sentence with no command."""
    found = _LICENSE_RECORD.fullmatch(name) if isinstance(name, str) else None
    if found is None:
        return None
    product = found.group("product")
    head = f"'{name}' is part of a license record, which `keyring remove` does not change."
    if product and not _SLUG.fullmatch(product):
        return (f"{head} Its product's name isn't plain letters, digits, dots and dashes, so no command is given for it: "
                "`coreforged-mcp unclaim --product <product>` removes that one product's record, and `coreforged-mcp unclaim` "
                "with no product removes every product's license record; nothing was removed.")
    if product:
        return f"{head} Run `coreforged-mcp unclaim --product {product}` to remove it; nothing was removed."
    pointed = _pointed_at(store) if store else None
    if pointed:
        return (f"{head} It points at the product claimed most recently, '{pointed}': run `coreforged-mcp unclaim "
                f"--product {pointed}` to remove that product's record and leave the others (`coreforged-mcp unclaim` "
                "with no product removes every product's license record); nothing was removed.")
    return (f"{head} It belongs to the product claimed most recently: `coreforged-mcp unclaim --product <product>` "
            "removes that one product's record, and `coreforged-mcp unclaim` with no product removes every "
            "product's license record; nothing was removed.")


def _unusable(e: Exception) -> RemoveRefused:
    """The refusal for a store that can't be used. A store a newer KeyRing wrote needs the gateway
    updated and is never reported as a lost key. Anything else names only the exception's type."""
    if isinstance(e, crypto.StoreVersionError):
        return RemoveRefused(f"the KeyRing store cannot be used: {e}.")
    if isinstance(e, crypto.StoreDecryptError):
        return RemoveRefused(f"the KeyRing store could not be decrypted ({type(e).__name__}); nothing was "
                             "removed. Its master key could not be loaded.")
    return RemoveRefused(f"the KeyRing store could not be read ({type(e).__name__}); nothing was removed.")


def _in_store(path: str, name: str) -> bool:
    """Is ``name`` in the store at ``path``? A store that exists but can't be read refuses."""
    if not os.path.exists(path):
        return False
    try:
        with open(path, encoding="utf-8") as f:
            data = crypto.decrypt_store(f.read())
    except (OSError, crypto.StoreDecryptError) as e:
        raise _unusable(e) from None
    if not isinstance(data, dict):
        raise RemoveRefused("the KeyRing store is not a JSON object; nothing was removed.")
    return name in data


def _remove_from_store(path: str, name: str) -> None:
    """Remove ``name`` from the store through crypto.update_store: under its lock, on what the store
    holds now, so a key another writer added meanwhile stays."""
    try:
        crypto.update_store(path, remove=[name])
    except crypto.StoreWriteRefused as e:
        raise RemoveRefused(f"{e}.", "transient") from None
    except crypto.StoreDecryptError as e:
        raise _unusable(e) from None
    except OSError as e:
        # A replace still refused after update_store's retries (on Windows a program that has the store open holds
        # it), or a folder that can't be written. `keyring add`, claim and consolidate say the same, in the same words.
        raise RemoveRefused(crypto.not_written_message(path, e), "transient",
                            crypto.not_written_message(os.path.basename(path), e)) from None


def _read_json(path: str) -> dict:
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise RemoveRefused(f"{os.path.basename(path)} could not be read ({type(e).__name__}); "
                            "nothing was removed.") from None
    if not isinstance(data, dict):
        raise RemoveRefused(f"{os.path.basename(path)} is not a JSON object; nothing was removed.")
    return data


def _write_json(path: str, doc: dict) -> None:
    control_signing.check_before_write(path)  # a control file edited on disk is refused, never blessed
    tmp = path + ".tmp"
    try:
        data = (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").replace("\n", os.linesep).encode("utf-8")
        with open(tmp, "wb") as f:  # the text file's bytes, and the only bytes signed
            f.write(data)
        crypto._replace(tmp, path)
        control_signing.record_write(path, data)  # the change a person just made reads back
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _take_entry(doc: dict, name: str) -> tuple[bool, object]:
    """Remove the manifest entry for ``name`` from ``doc``. Returns (there was one, the entry)."""
    secrets = doc.get("secrets")
    if isinstance(secrets, dict):
        return (True, secrets.pop(name)) if name in secrets else (False, None)
    if isinstance(secrets, list):
        found, entry, kept = False, None, []
        for item in secrets:
            if isinstance(item, dict) and item.get("name") == name:
                found, entry = True, item
            else:
                kept.append(item)
        doc["secrets"] = kept
        return found, entry
    return False, None


def _drop_grants(doc: dict, name: str) -> list[str]:
    """Remove ``name`` from every principal's grants in ``doc``. Returns the principals that held it.
    A wildcard grant is not a grant of this name and stays."""
    held = []
    for principal, grants in list(doc.items()):
        if isinstance(grants, list) and name in grants:
            doc[principal] = [g for g in grants if g != name]
            held.append(str(principal))
    return sorted(held)


def _drop_emptied_callers(doc: dict, held: list[str]) -> list[str]:
    """Drop from ``doc`` each caller in ``held`` (the principals that held the removed name) that the removal left with
    no key, and return them, sorted. A caller that was already empty, or still has a key, is not touched.

    A caller listed with no keys has none, and so has an unlisted one, but only while ``_default`` grants nothing: an
    unlisted caller reads _default (cfkr_server._check_permission) and a listed one reads its own entry. With anything
    else in _default, or a _default that is not a list, dropping the entry would give the caller keys it does not have,
    so nothing is dropped. A reserved principal is not a caller and stays."""
    if doc.get("_default", []) != []:
        return []
    dropped = sorted(p for p in held if p not in _RESERVED and doc.get(p) == [])
    for principal in dropped:
        del doc[principal]
    return dropped


def _service_of(entry) -> str:
    service = entry.get("service") if isinstance(entry, dict) else None
    return service if isinstance(service, str) else ""


def _remove_entry(path: str, name: str) -> tuple[bool, str]:
    """Take ``name``'s entry out of the manifest at ``path``. Returns (it had one, its service)."""
    doc = _read_json(path)
    found, entry = _take_entry(doc, name)
    if not found:
        return False, ""
    _write_json(path, doc)
    return True, _service_of(entry)


def _remove_grants(path: str, name: str) -> tuple[list[str], list[str]]:
    """Take ``name`` out of the grants at ``path``, and drop each caller that leaves with no key, in the one write.
    Returns (the principals that held it, the callers dropped)."""
    doc = _read_json(path)
    held = _drop_grants(doc, name)
    if not held:
        return held, []
    dropped = _drop_emptied_callers(doc, held)
    _write_json(path, doc)
    return held, dropped


def _open_ledger(path: str):
    """Open the checkout ledger before anything changes: no ledger line, no removal."""
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        return open(path, "a", encoding="utf-8")
    except OSError as e:
        raise RemoveRefused(f"the checkout ledger could not be opened ({type(e).__name__}), so nothing "
                            "was removed.", "transient") from None


def _ledger_write(handle, entry: dict) -> bool:
    import coreforged_mcp
    line = {"ts": datetime.datetime.now(datetime.timezone.utc).isoformat(), "route": coreforged_mcp._route, **entry}
    try:
        with handle:
            handle.write(json.dumps(line) + "\n")
        return True
    except OSError:
        return False


def _rotation_copies() -> str | None:
    """The KeyRing's backups/ folder if a master key rotation left copies of the store in it, else None.
    rotate-key backs the old store up there with the old master key beside it, so a key removed from
    the live store stays readable in them until they are deleted."""
    folder = os.path.join(user_keyring_dir(), "backups")
    try:
        names = os.listdir(folder)
    except OSError:
        return None
    return folder if any(n.startswith("secrets_") and n.endswith(".bak") for n in names) else None


def remove_secret(name: str, *, store: str, manifest: str, permissions: str, ledger: str,
                  agent: str, via: str) -> dict:
    """Take ``name`` off the ring: its value, its manifest entry and its grants.

    ``store``, ``manifest`` and ``permissions`` are the files the ring is served from, edited in place
    so no copy of them keeps the key. ``ledger`` is the checkout ledger; ``agent`` and ``via`` are
    what its line says: who asked, and how (the command or the tool).

    Returns {"secret", "store", "manifest_entry", "grants", "callers_removed", "ledgered", "backups"}: what
    was removed, as a name and flags, never a value; "callers_removed" are the callers the removal left with
    no key, which went from the grants too; "backups" is the folder of rotation copies that may still hold
    the key, or None. Raises RemoveRefused for a name that isn't exact, belongs to a license record or
    isn't on the ring, a store that can't be used, or a ledger that can't be opened, and changes
    nothing in any of those. For a removal that stopped part-way it raises RemoveIncomplete: the
    message says what is left, running the same removal again finishes it, and the ledger already
    holds a 'partial' line with what was taken off (the message says so when that line could not be written).
    The whole removal holds the records' lock (crypto.records_lock), so no other writer restores what it takes off.
    """
    # A removal that would be refused is refused before the lock, which makes the user's keyring folder; the checks
    # run again under the lock.
    if not is_exact_name(name):
        raise RemoveRefused("name the secret exactly: a secret name has no spaces or wildcards, and "
                            "patterns are never accepted; nothing was removed.", "validation")
    record = license_record_refusal(name, store)
    if record:
        raise RemoveRefused(record, "business")
    if not (_in_store(store, name) or _take_entry(_read_json(manifest), name)[0]
            or _drop_grants(_read_json(permissions), name)):
        return _finish_the_record(name, ledger)  # a name already off the ring: refused, unless its record is unfinished
    with crypto.records_lock():
        return _remove_secret_held(name, store=store, manifest=manifest, permissions=permissions, ledger=ledger,
                                   agent=agent, via=via)


def _ledger_shows_a_removal(ledger: str, name: str) -> bool:
    """Whether the checkout ledger holds a line saying ``name`` was taken off the ring, in full or part-way. A name
    typed wrong, or one the ring never held, has no such line."""
    try:
        with open(ledger, encoding="utf-8") as f:
            for line in f:
                if name not in line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and row.get("secret") == name and row.get("status") in ("removed", "partial"):
                    return True
    except OSError:
        return False
    return False


def _finish_the_record(name: str, ledger: str) -> dict:
    """``name`` is not on the ring. When the ledger shows the ring took it off and the KeyRing's list of removed keys
    does not hold it, the first removal could not write the list: this run writes it, and putting the name back then
    takes a terminal. Any other name is refused as before, and so is a name the list already holds."""
    not_there = RemoveRefused(f"'{name}' is not on the KeyRing; nothing was removed.", "validation")
    if not _ledger_shows_a_removal(ledger, name):
        raise not_there
    try:
        if name in held_names.removed():
            raise not_there
        held_names.record_removed(name)
    except held_names.HeldNamesRefused as e:
        if not e.again:  # running it again can't finish this: the list has to be put right first, and its message says how
            raise RemoveRefused(f"'{name}' was already removed, but the KeyRing's list of removed keys can't be "
                                f"updated yet: {e}{held_names.then_remove_again(name)}", "business") from None
        again = held_names.remove_command(name)  # a name that isn't a plain word gets no command in the text
        raise RemoveRefused(f"'{name}' was already removed, but the KeyRing's list of removed keys could not be "
                            f"updated: {e.why}\nTo finish, run the same command again" + (f":\n    {again}" if again else "."),
                            "transient") from None
    return {"secret": name, "store": False, "manifest_entry": False, "grants": [], "callers_removed": [],
            "ledgered": True, "backups": None, "record_finished": True}


def _remove_secret_held(name: str, *, store: str, manifest: str, permissions: str, ledger: str,
                        agent: str, via: str) -> dict:
    """remove_secret's work, done while it holds the records' lock."""
    if not is_exact_name(name):
        raise RemoveRefused("name the secret exactly: a secret name has no spaces or wildcards, and "
                            "patterns are never accepted; nothing was removed.", "validation")
    record = license_record_refusal(name, store)
    if record:
        raise RemoveRefused(record, "business")
    in_store = _in_store(store, name)
    listed, entry = _take_entry(_read_json(manifest), name)
    granted = bool(_drop_grants(_read_json(permissions), name))
    if not (in_store or listed or granted):
        raise RemoveRefused(f"'{name}' is not on the KeyRing; nothing was removed.", "validation")
    for path in (manifest, permissions):  # refuse before anything is taken off, never part-way
        try:
            control_signing.check_before_write(path)
        except control_signing.ControlFileRefused as e:
            raise RemoveRefused(f"nothing was removed: {e}") from None

    handle = _open_ledger(ledger)
    # The name goes in the record of names the ring let go before anything is taken off, so a removal that stops
    # part-way is recorded too. A record that can't be updated never stops a removal, which lowers exposure; the
    # caller is told, since putting the name back would then ask for no terminal.
    held_record = held_steps = None
    try:
        held_names.record_removed(name)
    except held_names.HeldNamesRefused as e:
        held_record = e.why
        held_steps = None if e.again else str(e)  # what running the command again can't mend, and how to mend it
    removed_store = had_entry = False  # what is actually off the ring so far
    principals: list[str] = []
    callers: list[str] = []
    try:
        if in_store:
            _remove_from_store(store, name)
            removed_store = True
        try:
            had_entry, service = _remove_entry(manifest, name)
            principals, callers = _remove_grants(permissions, name)
        except (OSError, RemoveRefused, control_signing.ControlFileRefused) as e:
            first = "its value is out of the store, but " if in_store else ""
            if isinstance(e, control_signing.ControlFileRefused):  # a file changed on disk after the check
                message = f"{first}{e}, then run this removal again to finish."
            else:
                why = type(e).__name__ if isinstance(e, OSError) else "unreadable"
                message = (f"{first}its manifest entry or its grants could not be updated "
                           f"({why}); run the same command again to finish.")
            if not (removed_store or had_entry):
                raise RemoveRefused(message, "transient") from None
            # Part of it is gone and part is not: the ledger says exactly that, not "denied" and not "removed".
            left = [part for part, there in (("manifest", listed and not had_entry), ("grants", granted)) if there]
            ledgered = _ledger_write(handle, {
                "status": "partial", "agent": agent, "secret": name, "service": _service_of(entry), "via": via,
                "store": removed_store, "manifest": had_entry, "grants": principals, "left": left})
            if not ledgered:
                # The ledger was opened before anything changed and has stopped being writable since. Part of the
                # removal is done and nothing records it, so the caller is told, as a finished removal's is.
                message += (" The checkout ledger could not be written either, so what is already gone is not "
                            "recorded there.")
            raise RemoveIncomplete(message, {"value_removed": removed_store, "manifest_entry_removed": had_entry,
                                             "grants_removed": principals, "left": left}) from None
    except BaseException:
        handle.close()
        raise
    ledgered = _ledger_write(handle, {
        "status": "removed", "agent": agent, "secret": name, "service": service, "via": via,
        "store": in_store, "manifest": had_entry, "grants": principals})
    done = {"secret": name, "store": in_store, "manifest_entry": had_entry, "grants": principals,
            "callers_removed": callers, "ledgered": ledgered, "backups": _rotation_copies()}
    if held_record:
        done["held_record"] = held_record  # only when the record could not be updated
        if held_steps:
            done["held_record_steps"] = held_steps  # and only when running the command again would not finish it
    return done
