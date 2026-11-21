"""Paid Media Manager's Google Ads writes, as the KeyRing keeps them: the batches it has offered
and the buyer's approvals of them, the ledger of what each real write made, and the switch that
turns writes off.

An approval lives in this process's memory only: never on disk, in a log or in a tool's result.
It is made in this process from the buyer's own answer (Paid Media Manager's approval form, or the
command the buyer runs in their own terminal), and it binds to one batch: the hash of its exact
operations and the account it was offered for. It goes once, within APPROVAL_SECONDS, and a restart
forgets it. No tool takes an approval.

The ledger is ads_ledger.jsonl, beside the KeyRing's own ledger: one line for each real write, each
with an HMAC over the line before it and itself. The HMAC's key, the chain's head (its count and
last MAC) and the switch sit in ads_settings.json, encrypted with the ring's key and written only
here. A line added by hand, an edited line, a trimmed tail or a deleted ledger breaks the chain, and
a broken chain, like settings that can't be read, refuses every write until the buyer looks.

ads_pending.json keeps the batches offered and not yet sent, for the buyer's own terminal: each one's
operations, API version and list, never an approval. The terminal validates a pending batch with
Google again in its own process, shows its list and takes the buyer's yes there, so whoever wrote
the file, the buyer approves only what the terminal showed them.
"""
from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass

import cfkr_crypto

APPROVAL_SECONDS = 600.0  # an approved batch goes within ten minutes, or not at all
OFFER_SECONDS = 3600.0  # an offered batch waits an hour for the buyer
SOURCES = frozenset({"elicit", "tty", "page"})  # where the buyer's answer may come from
LEDGER_NAME = "ads_ledger.jsonl"
SETTINGS_NAME = "ads_settings.json"
PENDING_NAME = "ads_pending.json"
PENDING_MAX = 20  # the most batches kept for the buyer's terminal, the newest
LOCK_WAIT = 10.0  # seconds a write waits for another to finish with the ledger
_GENESIS = "0" * 64


class Broken(Exception):
    """The ledger or its settings can't be trusted, so no write goes."""


@dataclass
class Batch:
    digest: str  # the hash of its operations (cfkr_google_ads.batch_hash)
    account: str  # a hash of the customer ID it was offered for
    changes: tuple  # the approval list the buyer saw
    offered: float
    approved: float | None = None
    source: str | None = None


class Batches:
    """The offered batches, by ID: the first 12 characters of the batch's hash. Each method takes
    the time from the caller's clock."""

    def __init__(self):
        self._lock = threading.Lock()
        self._by_id: dict[str, Batch] = {}

    def offer(self, digest: str, account: str, changes, now: float) -> str:
        """Offer a batch Google has validated, and return its ID. Offering it again keeps an
        approval it already has."""
        batch_id = digest[:12]
        with self._lock:
            self._forget_stale(now)
            held = self._by_id.get(batch_id)
            if held is None or held.digest != digest or held.account != account or held.approved is None:
                self._by_id[batch_id] = Batch(digest, account, tuple(changes), now)
        return batch_id

    def approve(self, batch_id, source: str, now: float) -> bool:
        """The buyer's yes to an offered batch. False for a batch that wasn't offered, has gone
        stale or is approved already."""
        with self._lock:
            self._forget_stale(now)
            batch = self._by_id.get(batch_id) if isinstance(batch_id, str) else None
            if batch is None or batch.approved is not None:
                return False
            batch.approved, batch.source = now, source
            return True

    def _good(self, digest: str, now: float) -> Batch | None:
        batch = self._by_id.get(digest[:12])
        if batch and batch.digest == digest and batch.approved is not None \
                and now - batch.approved <= APPROVAL_SECONDS:
            return batch
        return None

    def approved(self, digest: str, now: float) -> Batch | None:
        """The approval for exactly this batch, while it is unused and in time; None otherwise."""
        with self._lock:
            return self._good(digest, now)

    def take(self, digest: str, now: float) -> Batch | None:
        """Use the approval for exactly this batch. It goes once."""
        with self._lock:
            batch = self._good(digest, now)
            if batch is not None:
                del self._by_id[digest[:12]]
            return batch

    def _forget_stale(self, now: float) -> None:
        for batch_id, batch in list(self._by_id.items()):
            if now - (batch.offered if batch.approved is None else batch.approved) > \
                    (OFFER_SECONDS if batch.approved is None else APPROVAL_SECONDS):
                del self._by_id[batch_id]


# --- the lock, the settings and the chain --------------------------------------------------------

@contextlib.contextmanager
def lock(folder: str):
    """One writer at a time, across processes (the gateway, and the buyer's terminal), from the
    first check against the ledger to the last line. Raises cfkr_crypto.StoreWriteRefused when
    another holds it for LOCK_WAIT seconds."""
    with cfkr_crypto.store_lock(os.path.join(folder, LEDGER_NAME), wait=LOCK_WAIT):
        yield


def read_settings(folder: str) -> dict:
    """The settings: {} before the first write. Raises Broken when they aren't the ring's: not
    encrypted with its key, or unreadable."""
    path = os.path.join(folder, SETTINGS_NAME)
    if not os.path.exists(path):
        return {}
    try:
        if not cfkr_crypto.is_encrypted(path):
            raise Broken("the Google Ads write settings aren't encrypted with the ring's key")
        with open(path, encoding="utf-8") as f:
            data = cfkr_crypto.decrypt_store(f.read())
    except Broken:
        raise
    except Exception:
        raise Broken("the KeyRing can't read its Google Ads write settings") from None
    return data


def write_settings(folder: str, data: dict) -> None:
    """Replace the settings whole. The caller holds lock(folder)."""
    path = os.path.join(folder, SETTINGS_NAME)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(cfkr_crypto.encrypt_store(data))
    for _ in range(40):  # on Windows a reader may hold the file a moment
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.05)
    os.replace(tmp, path)


def switch(folder: str, on: bool, by: str) -> None:
    """Turn writes on or off. The caller holds lock(folder) and has checked who may."""
    data = read_settings(folder)
    data["writes"], data["writes_by"] = bool(on), by
    write_settings(folder, data)


def _canonical(record: dict) -> bytes:
    return json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _mac(key: str, prev: str, record: dict) -> str:
    return hmac.new(bytes.fromhex(key), prev.encode("ascii") + b"\n" + _canonical(record), hashlib.sha256).hexdigest()


def verified(folder: str, settings: dict) -> list[dict]:
    """The ledger's lines, each checked against the chain, and the chain against its head. Raises
    Broken on a line added, edited or removed, or a ledger deleted."""
    head = settings.get("head") or {"count": 0, "mac": _GENESIS}
    path = os.path.join(folder, LEDGER_NAME)
    raw = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            raw = [text for text in f.read().splitlines() if text.strip()]
    key = settings.get("key")
    if raw and not isinstance(key, str):
        raise Broken("the ledger has lines but no key to check them with")
    prev, lines = _GENESIS, []
    for text in raw:
        try:
            line = json.loads(text)
            record = {k: v for k, v in line.items() if k != "mac"}
            good = hmac.compare_digest(str(line["mac"]), _mac(key, prev, record))
        except (ValueError, KeyError, TypeError, AttributeError):
            good = False
        if not good:
            raise Broken("a line of the ledger isn't the one the KeyRing wrote")
        prev = line["mac"]
        lines.append(line)
    if len(lines) != head.get("count") or prev != head.get("mac"):
        raise Broken("the ledger doesn't end where the KeyRing left it")
    return lines


def append(folder: str, settings: dict, record: dict) -> dict:
    """Add one line for a real write, and move the head. The caller holds lock(folder) and has
    verified the chain. The settings are saved with the new head."""
    if not isinstance(settings.get("key"), str):
        settings["key"] = secrets.token_hex(32)
    head = settings.get("head") or {"count": 0, "mac": _GENESIS}
    line = {**record, "seq": head["count"] + 1}
    line["mac"] = _mac(settings["key"], head["mac"], line)
    with open(os.path.join(folder, LEDGER_NAME), "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(line, sort_keys=True, ensure_ascii=False) + "\n")
    settings["head"] = {"count": head["count"] + 1, "mac": line["mac"]}
    write_settings(folder, settings)
    return line


def live_made(lines: list[dict], account: str | None = None) -> dict:
    """What the ledger made and hasn't removed, as {resource name: title}, for ``account`` (any
    account when None)."""
    made = {}
    for line in lines:
        if account is not None and line.get("account") != account:
            continue
        for item in line.get("made", []):
            made[item["name"]] = item["title"]
        for name in line.get("removed", []):
            made.pop(name, None)
    return made


def live_funds(lines: list[dict], account: str | None = None) -> dict:
    """{campaign: budget} for each campaign the ledger made and holds live whose budget it holds live too, for
    ``account`` (any account when None). Paid Media's budgets aren't shared, so each funds its one campaign and
    leaves with it."""
    live, funds = live_made(lines, account), {}
    for line in lines:
        if account is None or line.get("account") == account:
            funds.update(line.get("funds") or {})
    return {campaign: budget for campaign, budget in funds.items() if campaign in live and budget in live}


def built_daily(lines: list[dict], account: str) -> int:
    """The daily micros of the budgets the ledger made in ``account`` and hasn't removed: what Paid
    Media has built, for the approval list's running total before the buyer sets a daily total."""
    live = live_made(lines, account)
    return sum(int(micros) for line in lines if line.get("account") == account
               for name, micros in (line.get("daily") or {}).items() if name in live)


# --- batches waiting for the buyer's terminal ---------------------------------------------------

def _pending_path(folder: str) -> str:
    return os.path.join(folder, PENDING_NAME)


def pending(folder: str, now: float) -> dict:
    """The batches offered within OFFER_SECONDS and not yet sent, by ID: each one's operations,
    API version, list and offer time. Empty when there is no file or it can't be read."""
    try:
        with open(_pending_path(folder), encoding="utf-8") as f:
            held = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(held, dict):
        return {}
    return {batch_id: record for batch_id, record in held.items()
            if isinstance(record, dict) and isinstance(record.get("offered"), (int, float))
            and not isinstance(record["offered"], bool) and now - record["offered"] <= OFFER_SECONDS}


def _write_pending(folder: str, held: dict) -> None:
    path = _pending_path(folder)
    part = f"{path}.{os.getpid()}.part"
    with open(part, "w", encoding="utf-8") as f:
        json.dump(held, f, sort_keys=True, ensure_ascii=False)
    os.replace(part, path)


def remember(folder: str, batch_id: str, record: dict, now: float) -> None:
    """Keep an offered batch for the buyer's terminal, beside the newest others (PENDING_MAX)."""
    held = pending(folder, now)
    held[batch_id] = record
    _write_pending(folder, dict(sorted(held.items(), key=lambda item: item[1]["offered"])[-PENDING_MAX:]))


def forget(folder: str, batch_id: str, now: float) -> None:
    """Drop a batch that was sent."""
    held = pending(folder, now)
    if held.pop(batch_id, None) is not None:
        _write_pending(folder, held)
