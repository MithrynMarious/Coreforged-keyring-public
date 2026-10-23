"""Google Ads write batches the KeyRing has offered, and the buyer's approvals of them.

An approval lives in this process's memory only: never on disk, in a log or in a tool's result.
It is made in this process from the buyer's own answer (Paid Media Manager's approval form, or the
command the buyer runs in their own terminal), and it binds to one batch: the hash of its exact
operations and the account it was offered for. It goes once, within APPROVAL_SECONDS, and a restart
forgets it. No tool takes an approval.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass

APPROVAL_SECONDS = 600.0  # an approved batch goes within ten minutes, or not at all
OFFER_SECONDS = 3600.0  # an offered batch waits an hour for the buyer
SOURCES = frozenset({"elicit", "tty", "page"})  # where an approval may come from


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
