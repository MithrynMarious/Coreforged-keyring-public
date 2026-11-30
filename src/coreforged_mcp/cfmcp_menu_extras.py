"""The CoreForged menu's two extras: install a kit, and import seeds. Each is "choose a file, see the count, confirm".

Both are the owner's, on the owner's own page only (cfmcp_welcome_page's owner_screen), with the protections the ledger's cards have. A page whose
address went to the AI is answered ANSWERED_ELSEWHERE_DRAFT, and nothing is read, decoded or written for it, and it may not even send a body of a file's size.
Every request carries the page's cookie and its own Origin, and is JSON. A count is named by a salted id and the file's SHA-256, never by a name or a path.
A confirm is taken once: a replay of it is told "You already answered this." and does nothing. The AI's page isn't shown the controls, the counts or a path.

What a count says is what the terminal's own command would do with the same file, from the same code and no second copy:
- Install runs install-plugin (cfmcp_cli.cmd_install_plugin) up to the point where it would first ask or write (args.plan). Its checks are the
  command's: the zip's caps and packing, the manifest, the plugin's name, every path, the kit's signature against the release key, and wb59's
  plan for the skills. The menu takes only a CoreForged kit that the release key signed (args.kits_only): anything else is refused in one sentence, and
  the terminal is where such a file is installed. A skill the owner wrote or changed is never replaced here and never stops the install: it is left as it
  is and named in the count and again in the reply (args.leave_owners_skills). A refusal says why, in the command's own words, and installs nothing.
- Import seeds runs the product's own import (import_seed_file), with the shape checks the terminal loads (cfmcp_terminal._seed_shape_check),
  as a dry run: it reads, checks and compares with the ledger, and writes nothing.
Confirm runs the same two things for real, once the scratch copy's SHA-256 still matches the one the owner was shown. An install is made from the bytes the
count held (args.archive), never from the file again, and a seed import reads a fresh copy made from those bytes, so nothing written to the scratch copy
after its hash was read can change what goes in. The terminal's typed count (import-seeds) is the owner's click on the count they were shown, and
install-plugin's checks all run again.

Before a confirm the only thing written is the scratch copy, in the gateway's own folder (~/.coreforged/menu-scratch). It is removed on cancel, on a
refusal, after the install or the import, when a count waits past PENDING_S (at any request the page takes), and when the page stops. The command's lines
are caught for the thread that runs it alone (_Stream), never printed: the gateway speaks MCP on its stdout, and what another thread writes meanwhile goes
where it was written. Every line the owner reads is scrubbed of the scratch folder's path and the home folder's, written with either slash.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import collections
import contextlib
import hashlib
import hmac
import inspect
import io
import os
import re
import secrets
import shutil
import sys
import threading
import time
import types

COUNT_ROUTE = "/extras/count"
CONFIRM_ROUTE = "/extras/confirm"
CANCEL_ROUTE = "/extras/cancel"
ROUTES = (COUNT_ROUTE, CONFIRM_ROUTE, CANCEL_ROUTE)

MAX_UPLOAD_BYTES = 16 * 1024 * 1024  # the file's size: a bigger kit is put in at the terminal, whose own cap is larger
MAX_UPLOAD_BODY = MAX_UPLOAD_BYTES * 4 // 3 + 4096  # base64 grows a file by a third; the rest is the JSON around it. Only the owner's own page may send this much
PENDING_S = 600  # seconds a count waits for its confirm
STALE_S = 3600  # a scratch folder this old, left by a gateway that stopped before it could clear, goes at the next first use
SEEDS_LISTED_S = 5  # how long the list of products that take seeds is kept, so a status poll doesn't ask each time
KINDS = ("plugin", "seeds")
SCRATCH = ("menu-scratch",)  # under ~/.coreforged
SCRATCH_WORD = "the menu's scratch folder"
NAMED_AT_MOST = 8  # the skills a count line names, the rest counted

_VERSION = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+_-]{0,39}")
_FOLDER = re.compile(r"[0-9a-f]{16}")
_DEVICES = {"CON", "PRN", "AUX", "NUL", *(f"COM{n}" for n in range(1, 10)), *(f"LPT{n}" for n in range(1, 10))}

# Every sentence the owner reads that isn't a count's own line. The page's WORDS carries the static ones; the rest come back in replies.
WORDS_DRAFT = {
    "extras_head": "Install a kit or import seeds",
    "extras_lede": "Choose a file and see what it would do. Nothing changes until you confirm, and a different file needs a new count.",
    "extras_install_label": "Install a kit: choose its .zip file",
    "extras_seeds_label": "Import seeds: choose a seed file",
    "extras_product": "Which product",
    "extras_property": "GA4 property number (only if the product doesn't have yours)",
    "extras_confirm_install": "Install it",
    "extras_confirm_seeds": "Import them",
    "extras_cancel": "Cancel",
    "extras_reading": "Reading the file...",
    "extras_working": "Working...",
    "extras_too_big": "That file is over {mb} MB, which is more than the menu takes. Nothing was changed. Use your terminal instead.",
    "extras_failed": "That didn't go through, and nothing was changed.",
    "extras_fingerprint": "File fingerprint",
}

COUNTED_DRAFT = "Counted. Nothing has changed yet: confirm below, or cancel."
CANCELLED_DRAFT = "Cancelled. Nothing was changed."
TOO_BIG_DRAFT = "That file is over {mb} MB, which is more than the menu takes. Nothing was changed. Use your terminal instead."
BAD_FILE_DRAFT = "The menu couldn't read that file as it was sent, so nothing was changed. Choose it again."
EMPTY_DRAFT = "That file is empty, so nothing was changed."
CLOSED_DRAFT = "That count isn't waiting any more: it was confirmed, cancelled or timed out. Choose the file again to see its count."
ALREADY_DRAFT = "You already answered this."
DIFFERENT_DRAFT = "That isn't the file the count was for, so nothing was changed. Choose the file again to see its count."
CHANGED_DRAFT = "The file changed after it was counted, so nothing was changed. Choose it again to see its count."
LICENSE_DRAFT = ("This plugin needs a licence key, and the menu can't take one. Nothing was installed. "
                 "Run coreforged-mcp install-plugin on the file at your terminal.")
UNREADABLE_DRAFT = "The file couldn't be checked ({kind}), so nothing was installed."
NO_SEED_IMPORT_DRAFT = "{product} has no seed import, so nothing was imported."
SHAPE_DRAFT = "The checks that keep an email address, an ID or a key out of the ledger couldn't be loaded, so nothing was imported."
OLD_KIT_DRAFT = ("The {product} kit installed here is older than this menu's seed count, so the menu can't say what an import would do. "
                 "Update the kit, or run coreforged-mcp import-seeds at your terminal. Nothing was imported.")
BAD_PROPERTY_DRAFT = "The GA4 property is a number. Check it, then choose the file again. Nothing was imported."
IMPORT_CHANGED_DRAFT = "The seeds in the file weren't the ones that were counted, so nothing was imported. Choose the file again to see its count."
NOT_IMPORTED_DRAFT = "Nothing was imported."
AFTER_IMPORT_DRAFT = "Each waits for your own yes, on its own card on this page."

INSTALL_HEAD_DRAFT = "{kit}, from {file}: {files} {noun}."
SIGNED_DRAFT = "CoreForged's release key signed it as it stands."
UNSIGNED_DRAFT = "Its signature wasn't checked, so the menu would not install it."
SKILLS_NONE_DRAFT = "It has no skills to add."
SKILLS_ADDED_DRAFT = "Skills it adds: {names}."
SKILLS_REPLACED_DRAFT = "Skills it replaces, because they are the kit's own and a signed record lists them: {names}."
SKILLS_LEFT_DRAFT = "Skills it leaves alone, because they are yours: {names}."
SKILLS_SAME_DRAFT = "Skills already there and the same: {names}."
INSTALLED_LEFT_DRAFT = "Skills it left in place, because they are yours: {names}."
UNCHANGED_DRAFT = "Nothing has changed yet."
SEEDS_HEAD_DRAFT = "{file} holds {seeds} for property {property} in {product}'s ledger."
SEEDS_NEW_DRAFT = "{new} {are} new: each would go in as a proposal that waits for your own yes."
SEEDS_ALREADY_DRAFT = "{already} {are} already in the ledger and would be left alone."
SEEDS_REFUSED_DRAFT = "{refused} refused."


# --- What the call that runs install-plugin or the import prints is caught for that thread alone ---

_caught = threading.local()  # what the call running in this thread catches: its own stdout and stderr, and an stdin with nothing in it
_swap = threading.Lock()
_depth = 0  # the calls running now: the process's streams hold their stand-ins from the first to the last
_saved: dict[str, tuple] = {}
_REAL_ATTRIBUTES = ("encoding", "errors")  # what a stream says of itself, kept from the real one while a call catches its writes


class _Stream:
    """A stand-in for sys.stdout, sys.stderr or sys.stdin while an extras call runs. A thread that is catching (its own sink in _caught) writes to that sink
    and reads nothing, with no terminal and no file number, as if its stdin were the null device. Every other thread goes through to the stream that was
    there, so what another thread prints during a call never reaches the count, a refusal or the reply."""

    def __init__(self, real, name: str):
        self._real, self._name = real, name

    def _sink(self):
        return getattr(_caught, self._name, None)

    def __getattr__(self, attr):  # only for what the stand-in doesn't have itself: write, flush, read, readline, isatty, fileno, encoding and the rest
        sink = self._sink()
        if sink is None or attr in _REAL_ATTRIBUTES:
            return getattr(self._real, attr)
        return getattr(sink, attr)

    def __iter__(self):
        sink = self._sink()
        return iter(self._real if sink is None else sink)


def _enter() -> None:
    global _depth
    with _swap:
        if _depth == 0:
            for name in ("stdout", "stderr", "stdin"):
                real = getattr(sys, name)
                stand_in = _Stream(real if real is not None else io.StringIO(), name)
                _saved[name] = (real, stand_in)
                setattr(sys, name, stand_in)
        _depth += 1


def _leave() -> None:
    global _depth
    with _swap:
        _depth -= 1
        if _depth == 0:
            for name, (real, stand_in) in _saved.items():
                if getattr(sys, name) is stand_in:  # left alone when something else has replaced it since
                    setattr(sys, name, real)
            _saved.clear()


class _Ran:
    """What a call that prints and may exit did: its value, the lines it printed, how it ended."""

    def __init__(self):
        self.value, self.out, self.err, self.code, self.error = None, [], [], None, None

    @property
    def ok(self) -> bool:
        return self.error is None and self.code in (None, 0)


def _quietly(call, *args, **kwargs) -> _Ran:
    """Run ``call`` with its stdout and stderr caught for this thread alone, its stdin empty, and a sys.exit of its own ended at the call: the gateway's stdout
    carries MCP, so nothing it prints may reach it, and nothing another thread prints meanwhile may reach the call's lines."""
    ran, out, err = _Ran(), io.StringIO(), io.StringIO()
    _enter()
    _caught.stdout, _caught.stderr, _caught.stdin = out, err, io.StringIO()
    try:
        ran.value = call(*args, **kwargs)
    except SystemExit as stopped:
        ran.code = 0 if stopped.code in (None, 0) else 1
    except Exception as error:  # the caller says what kind
        ran.error = error
    finally:
        _caught.stdout = _caught.stderr = _caught.stdin = None
        _leave()
    ran.out, ran.err = out.getvalue().splitlines(), err.getvalue().splitlines()
    return ran


def _log(event: str, outcome: str, detail: str = "the menu page") -> None:
    """The owner's log (cfmcp_gate.log_owner_event), which never holds up the page."""
    try:
        from coreforged_mcp.cfmcp_gate import log_owner_event
        log_owner_event(event, outcome, detail)
    except Exception:
        pass


def _scratch_parent() -> str:
    return os.path.join(os.path.expanduser("~"), ".coreforged", *SCRATCH)


def _path_pattern(path: str):
    """A regular expression for ``path`` as a line may write it: with either slash, and on Windows in any case."""
    parts = [re.escape(part) for part in re.split(r"[\\/]+", path) if part]
    lead = r"[\\/]" if path[:1] in ("/", "\\") else ""
    return re.compile(lead + r"[\\/]+".join(parts), re.IGNORECASE if os.name == "nt" else 0)


def _scrubbed(text: str, *scratch: str | None) -> str:
    """``text`` with the scratch folders' paths and the home folder's taken out, each written with either slash, so no path of the owner's computer is in what they read."""
    for path, word in [(one, SCRATCH_WORD) for one in (*scratch, _scratch_parent())] + [(os.path.expanduser("~"), "~")]:
        if path and len(path) > 3:
            text = _path_pattern(path).sub(lambda _found, word=word: word, text)
    return text.strip()


def _plain(name: object) -> str:
    """A name as a line shown to the buyer gives it: a plain one, else the installer's own word (cfmcp_licensing._shown_name)."""
    from coreforged_mcp.cfmcp_licensing import _shown_name
    return _shown_name(name)


def _named(names: list[str]) -> str:
    """The skills a line names: plain names only, at most NAMED_AT_MOST, the rest counted, so no skill file words the line (the rule _skills_line follows)."""
    from coreforged_mcp.cfmcp_licensing import _UNNAMED_PRODUCT, _shown_name
    plain = [name for name in names if _shown_name(name) == name != _UNNAMED_PRODUCT]
    text = ", ".join(f"'{name}'" for name in plain[:NAMED_AT_MOST])
    if len(plain) > NAMED_AT_MOST:
        text += f" and {len(plain) - NAMED_AT_MOST} more"
    if len(plain) < len(names):
        text += (" and " if text else "") + f"{len(names) - len(plain)} not named here"
    return text


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _sha256_file(path: str) -> str | None:
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as handle:
            while chunk := handle.read(1 << 20):
                digest.update(chunk)
    except OSError:
        return None
    return digest.hexdigest()


def _safe_name(name: object, suffix: str) -> str:
    """The name the scratch copy has: the owner's file name with only plain characters, so a line that names the file names what they chose. No path comes
    from the page, and a name Windows keeps for a device is changed."""
    base = os.path.basename(name.replace("\\", "/")) if isinstance(name, str) else ""
    base = re.sub(r"[^A-Za-z0-9._ -]", "_", base)
    stem = base[: -len(suffix)] if base.lower().endswith(suffix) else base
    stem = stem.strip(" .")[:80] or "file"
    return ("_" if stem.upper() in _DEVICES else "") + stem + suffix


def _count_fields(payload: dict | None):
    """(kind, name, data, product, property) from a body that is {"kind", "name", "data"} and, for seeds, a "product" and perhaps a "property", else None."""
    if payload is None or not {"kind", "name", "data"} <= set(payload) <= {"kind", "name", "data", "product", "property"}:
        return None
    kind, name, data = payload["kind"], payload["name"], payload["data"]
    if kind not in KINDS or not isinstance(name, str) or not isinstance(data, str):
        return None
    product, prop = payload.get("product"), payload.get("property")
    if kind == "plugin":
        return (kind, name, data, None, None) if product is None and prop is None else None
    if not isinstance(product, str) or (prop is not None and not isinstance(prop, str)):
        return None
    return kind, name, data, product, prop


def _install_args(path: str, archive: bytes, plan: dict | None = None) -> argparse.Namespace:
    """The arguments install-plugin gets from the menu: no key, only a kit the release key signed (kits_only), nothing replaced that the owner wrote
    (leave_owners_skills), the zip as the bytes the count held (archive: the file at ``path`` is only its name), and, for a count, the dict its plan comes back in."""
    return argparse.Namespace(path=path, archive=archive, key=None, show=None, no_skills=False, replace_skills=False, in_bundle=False,
                              leave_owners_skills=True, kits_only=True, plan=plan)


def _install_lines(plan: dict, file: str) -> list[str]:
    """What a kit's count says, from the plan install-plugin made and nothing else: the kit and its version, its signature, and its skills: the ones it adds,
    the ones it replaces as the kit's own (and from which record), and the ones it leaves as the owner's."""
    from coreforged_mcp import cfmcp_cli as cli
    version = plan.get("version")
    kit = _plain(plan["plugin"]) + (f" {version}" if isinstance(version, str) and _VERSION.fullmatch(version) else "")
    lines = [INSTALL_HEAD_DRAFT.format(kit=kit, file=file, files=plan["files"], noun="file" if plan["files"] == 1 else "files")]
    lines.append(SIGNED_DRAFT if plan["signed"] else UNSIGNED_DRAFT)
    adds, replaces, same = [], [], []
    for skill, folder, _text, record in plan["skills"]:
        if record is not None:
            where = cli._RECORD_WORDS[record.where].format(fingerprint=record.fingerprint[:12])
            replaces.append((skill, where, record))
        elif os.path.lexists(folder):
            same.append(skill)
        else:
            adds.append(skill)
    if adds:
        lines.append(SKILLS_ADDED_DRAFT.format(names=_named(adds)))
    if replaces:
        lines.append(SKILLS_REPLACED_DRAFT.format(names=_named([name for name, _, _ in replaces])))
        for where, record in dict.fromkeys((where, record) for _, where, record in replaces):  # each record once: where its text is listed, and which record it is
            lines.append(f"Their text is in {where}." + cli._record_named(record))
    if plan["left"]:
        lines.append(SKILLS_LEFT_DRAFT.format(names=_named(plan["left"])))
    if same:
        lines.append(SKILLS_SAME_DRAFT.format(names=_named(same)))
    if not (adds or replaces or plan["left"] or same):
        lines.append(SKILLS_NONE_DRAFT)
    lines.append(UNCHANGED_DRAFT)
    return lines


class Extras:
    """One page's extras: the counts waiting for a confirm, the bytes each was made from, and the scratch copies. Its calls are the owner's page's, and the page
    calls them one at a time (it holds its docking flag for each); the mutex keeps the counts whole beside a status poll."""

    def __init__(self):
        self._salt = secrets.token_bytes(32)  # an id is a keyed hash, so it names a count and nothing about the file
        self._mutex = threading.Lock()
        self._pending: dict[str, types.SimpleNamespace] = {}
        self._answered = collections.deque(maxlen=64)  # the ids confirmed: a replay of one is told so
        self._closed = collections.deque(maxlen=64)  # the ids cancelled, replaced or timed out
        self._made = 0
        self._root: str | None = None  # this page's scratch folder, made when the first file comes
        self._listed = (0.0, [])

    # --- what the page asks ---

    def offer(self) -> dict:
        """What the owner's status carries: the size limit, the products that take seeds, and each count waiting (its id, its file, its fingerprint and its lines)."""
        with self._mutex:
            self._prune()
            if time.monotonic() - self._listed[0] > SEEDS_LISTED_S:
                self._listed = (time.monotonic(), self._seed_products())
            return {"limit_mb": MAX_UPLOAD_BYTES >> 20, "seeds": [dict(one) for one in self._listed[1]],
                    "pending": [{"id": one.id, "kind": one.kind, "file": one.file, "sha256": one.sha256, "lines": list(one.lines)}
                                for one in self._pending.values()]}

    def expire(self) -> None:
        """Drop the counts that waited past PENDING_S, with their scratch copies. The page asks it at every request it takes, so a count goes when its time is up
        and not only at the next poll or confirm."""
        with self._mutex:
            self._prune()

    def take(self, route: str, payload: dict | None) -> tuple[int, dict]:
        """The owner's request, once the page has let it through: a count, a confirm or a cancel."""
        if route == COUNT_ROUTE:
            fields = _count_fields(payload)
            return self._count(*fields) if fields else (400, {"error": "bad_request"})
        want = {"id", "sha256"} if route == CONFIRM_ROUTE else {"id"}
        if payload is None or set(payload) != want or not all(isinstance(value, str) for value in payload.values()):
            return 400, {"error": "bad_request"}
        return self._confirm(payload["id"], payload["sha256"]) if route == CONFIRM_ROUTE else self._cancel(payload["id"])

    def close(self) -> None:
        """The page has stopped: every count goes, and so does every scratch copy."""
        with self._mutex:
            self._pending.clear()
            root, self._root = self._root, None
        if root:
            shutil.rmtree(root, ignore_errors=True)

    # --- counts ---

    def _count(self, kind, name, data, product, prop) -> tuple[int, dict]:
        if len(data) > MAX_UPLOAD_BYTES * 4 // 3 + 8:
            return self._said("refused", TOO_BIG_DRAFT.format(mb=MAX_UPLOAD_BYTES >> 20))
        try:
            raw = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError):
            return self._said("refused", BAD_FILE_DRAFT)
        if not raw:
            return self._said("refused", EMPTY_DRAFT)
        if len(raw) > MAX_UPLOAD_BYTES:
            return self._said("refused", TOO_BIG_DRAFT.format(mb=MAX_UPLOAD_BYTES >> 20))
        return self._count_install(name, raw) if kind == "plugin" else self._count_seeds(name, raw, product, prop)

    def _count_install(self, name, raw: bytes) -> tuple[int, dict]:
        from coreforged_mcp import cfmcp_cli as cli
        folder, path = self._write(name, raw, ".zip")
        plan: dict = {}
        ran = _quietly(cli.cmd_install_plugin, _install_args(path, raw, plan))
        if not ran.ok or not plan:
            why = self._why(ran, folder, UNREADABLE_DRAFT)
            self._remove(folder)
            return self._said("refused", why)
        if plan["license_required"]:
            self._remove(folder)
            return self._said("refused", LICENSE_DRAFT)
        return self._keep("plugin", folder, path, raw, _install_lines(plan, os.path.basename(path)), plugin=plan["plugin"])

    def _count_seeds(self, name, raw: bytes, product, prop) -> tuple[int, dict]:
        from coreforged_mcp import cfmcp_terminal as terminal
        kit = terminal._gate_kit(product)
        importer = getattr(kit[1], "import_seed_file", None) if kit is not None else None
        shown = _plain(product)
        if not callable(importer):
            return self._said("refused", NO_SEED_IMPORT_DRAFT.format(product=shown))
        if prop is not None and not (prop.isascii() and prop.isdigit() and len(prop) <= 20):
            return self._said("refused", BAD_PROPERTY_DRAFT)
        if "dry_run" not in inspect.signature(importer).parameters:
            return self._said("refused", OLD_KIT_DRAFT.format(product=terminal._display_name(product)))
        checked = _quietly(terminal._seed_shape_check, kit[1])
        if checked.value is None:
            return self._said("refused", SHAPE_DRAFT)
        folder, path = self._write(name, raw, ".json")
        ran = _quietly(importer, path, prop or None, check=checked.value, confirm=None, dry_run=True)
        if not ran.ok or not isinstance(ran.value, dict):
            why = self._why(ran, folder, UNREADABLE_DRAFT)
            self._remove(folder)
            return self._said("refused", why + " " + NOT_IMPORTED_DRAFT if ran.error is not None and isinstance(ran.error, (ValueError, OSError)) else why)
        found = ran.value
        new, already = len(found.get("proposed", [])), len(found.get("skipped", []))
        lines = [SEEDS_HEAD_DRAFT.format(file=os.path.basename(path), seeds=_plural(new + already, "seed"), property=found.get("property", prop),
                                         product=terminal._display_name(product)),
                 SEEDS_NEW_DRAFT.format(new=new, are="is" if new == 1 else "are")]
        if already:
            lines.append(SEEDS_ALREADY_DRAFT.format(already=already, are="is" if already == 1 else "are"))
        lines += [SEEDS_REFUSED_DRAFT.format(refused="None are"), UNCHANGED_DRAFT]
        return self._keep("seeds", folder, path, raw, lines, product=product, property=str(found.get("property", prop)), seeds=new + already)

    def _keep(self, kind: str, folder: str, path: str, raw: bytes, lines: list[str], **more) -> tuple[int, dict]:
        """Hold a count and the bytes it was made from: one for each kind, so a new file replaces the old count and its scratch copy."""
        digest = hashlib.sha256(raw).hexdigest()
        with self._mutex:
            for old in [one for one in self._pending.values() if one.kind == kind]:
                self._drop(old)
            self._made += 1
            counted = hmac.new(self._salt, f"{kind}:{digest}:{self._made}".encode("utf-8"), hashlib.sha256).hexdigest()[:32]
            self._pending[counted] = types.SimpleNamespace(id=counted, kind=kind, sha256=digest, folder=folder, path=path, file=os.path.basename(path), raw=raw,
                                                           lines=lines, made=time.monotonic(), **more)
        return 200, {"verdict": "counted", "id": counted, "kind": kind, "message": COUNTED_DRAFT}

    # --- confirm and cancel ---

    def _confirm(self, counted: str, digest: str) -> tuple[int, dict]:
        with self._mutex:
            self._prune()
            held = self._pending.pop(counted, None)  # taken out first: one confirm, whatever follows
            if held is None:
                if counted in self._answered:
                    _log("a replay of an answer already given", "refused")
                    return self._said("already", ALREADY_DRAFT)
                _log("an answer for no open ask", "refused")
                return self._said("closed", CLOSED_DRAFT)
            self._answered.append(counted)
        try:
            if not hmac.compare_digest(digest.encode("utf-8"), held.sha256.encode("ascii")):
                _log("a confirm for another file", "refused")
                return self._said("refused", DIFFERENT_DRAFT)
            if _sha256_file(held.path) != held.sha256:  # the scratch copy was touched: said, though what goes in never comes from it
                _log("a confirm for a file that changed", "refused")
                return self._said("refused", CHANGED_DRAFT)
            return self._install(held) if held.kind == "plugin" else self._import(held)
        finally:
            self._remove(held.folder)

    def _install(self, held) -> tuple[int, dict]:
        from coreforged_mcp import cfmcp_cli as cli
        args = _install_args(held.path, held.raw)  # from the bytes the count held: a rewrite of the scratch copy after its hash can't change what is installed
        ran = _quietly(cli.cmd_install_plugin, args)
        if not ran.ok:
            _log("a kit install", "refused", _plain(held.plugin))
            return self._said("refused", self._why(ran, held.folder, UNREADABLE_DRAFT))
        _log("a kit install", "answered", _plain(held.plugin))
        lines = [self._scrub(line, held.folder) for line in ran.out if line.strip()]
        left = list(getattr(args, "left_skills", []))
        if left:  # as the count named them: the skills the install left in place because they are the owner's
            lines.append(INSTALLED_LEFT_DRAFT.format(names=_named(left)))
        # then what install-plugin warned: the copy that now docks in place of the gateway's own, a skill that wasn't installed
        lines += [self._scrub(line, held.folder) for line in ran.err if line.strip()]
        return self._said("installed", "\n".join(lines))

    def _import(self, held) -> tuple[int, dict]:
        from coreforged_mcp import cfmcp_terminal as terminal
        kit = terminal._gate_kit(held.product)
        importer = getattr(kit[1], "import_seed_file", None) if kit is not None else None
        checked = _quietly(terminal._seed_shape_check, kit[1]) if callable(importer) else None
        if checked is None or checked.value is None:
            return self._said("refused", SHAPE_DRAFT)
        try:
            fresh, path = self._write(held.file, held.raw, ".json")  # a copy made now from the counted bytes: the scratch copy is never read for the import
        except OSError as error:
            return self._said("refused", UNREADABLE_DRAFT.format(kind=type(error).__name__) + " " + NOT_IMPORTED_DRAFT)
        try:
            ran = _quietly(importer, path, held.property, check=checked.value, confirm=lambda _name, seeds: seeds == held.seeds)
        finally:
            self._remove(fresh)
        if not ran.ok or not isinstance(ran.value, dict):
            _log("a seed import", "refused")
            return self._said("refused", self._why(ran, held.folder, UNREADABLE_DRAFT) + " " + NOT_IMPORTED_DRAFT)
        if ran.value.get("declined"):
            _log("a seed import", "refused")
            return self._said("refused", IMPORT_CHANGED_DRAFT)
        _log("a seed import", "answered", f"{len(ran.value.get('proposed', []))} entries")
        from coreforged_mcp.cfmcp_terminal import imported_line
        return self._said("imported", imported_line(ran.value) + (" " + AFTER_IMPORT_DRAFT if ran.value.get("proposed") else ""))

    def _cancel(self, counted: str) -> tuple[int, dict]:
        with self._mutex:
            held = self._pending.get(counted)
            if held is None:
                return self._said("closed", CLOSED_DRAFT)
            self._drop(held)
        return self._said("cancelled", CANCELLED_DRAFT)

    # --- scratch, and what the owner reads ---

    def _write(self, name, raw: bytes, suffix: str) -> tuple[str, str]:
        """A copy of ``raw`` in a folder of its own under the page's scratch folder, private to the owner's account where the system lets it be."""
        with self._mutex:
            if self._root is None:
                parent = _scratch_parent()
                os.makedirs(parent, exist_ok=True)
                self._sweep(parent)
                self._root = os.path.join(parent, secrets.token_hex(8))
                os.makedirs(self._root, exist_ok=True)
            folder = os.path.join(self._root, secrets.token_hex(8))
        os.makedirs(folder)
        path = os.path.join(folder, _safe_name(name, suffix))
        with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600), "wb") as handle:
            handle.write(raw)
        return folder, path

    @staticmethod
    def _sweep(parent: str) -> None:
        """Scratch left by a gateway that stopped before it could clear: a folder this module made, and old."""
        now = time.time()
        with contextlib.suppress(OSError):
            for entry in os.scandir(parent):
                if _FOLDER.fullmatch(entry.name) and entry.is_dir(follow_symlinks=False) and now - entry.stat().st_mtime > STALE_S:
                    shutil.rmtree(entry.path, ignore_errors=True)

    @staticmethod
    def _remove(folder: str | None) -> None:
        if folder:
            shutil.rmtree(folder, ignore_errors=True)

    def _drop(self, held) -> None:
        """A count that is no more: cancelled, replaced by another file's, or timed out. Under the mutex."""
        self._pending.pop(held.id, None)
        self._closed.append(held.id)
        self._remove(held.folder)

    def _prune(self) -> None:
        """Counts that waited past PENDING_S. Under the mutex."""
        for held in [one for one in self._pending.values() if time.monotonic() - one.made > PENDING_S]:
            self._drop(held)

    @staticmethod
    def _seed_products() -> list[dict]:
        try:
            from coreforged_mcp import cfmcp_terminal as terminal
            from coreforged_mcp.cfmcp_gate import gate_kits
            return [{"product": product.plugin, "name": terminal._display_name(product.plugin)} for product, journey in gate_kits()
                    if callable(getattr(journey, "import_seed_file", None))]
        except Exception:
            return []

    def _scrub(self, text: str, folder: str | None) -> str:
        """A line with the scratch folders' paths and the home folder's taken out (_scrubbed)."""
        return _scrubbed(text, folder, self._root)

    def _why(self, ran: _Ran, folder: str | None, unreadable: str) -> str:
        """Why a call stopped, in its own words: its stderr's first lines, or, for a refusal with words of its own (a ValueError), those. Never a trace."""
        if ran.error is not None:
            if isinstance(ran.error, (ValueError, OSError)) and str(ran.error).strip() and not isinstance(ran.error, FileNotFoundError):
                return self._scrub(str(ran.error), folder)[:600]
            return unreadable.format(kind=type(ran.error).__name__)
        kept = [self._scrub(line, folder) for line in ran.err if line.strip()]
        text = " ".join(kept[:3])[:600] or "The kit was refused."
        return text if "nothing was installed" in text.lower() else text + " Nothing was installed."

    @staticmethod
    def _said(verdict: str, message: str) -> tuple[int, dict]:
        return 200, {"verdict": verdict, "message": message}
