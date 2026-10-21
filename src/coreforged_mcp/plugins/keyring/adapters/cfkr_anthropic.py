"""Anthropic on the KeyRing: the API key, and the one route that may send it.

The name is declared here once, the way adapters/cfkr_google_ads.py declares the Google Ads names: its
service label, the one host it may be sent to, where on that request it travels, and the check its value
must pass before it is stored. Intake binds the name by this table, never by how the name is spelled.

The key goes only by the KeyRing's Anthropic proxy, which runs as its own principal (PROXY_PRINCIPAL),
builds each request to HOST itself and puts the key in that request's x-api-key header. No other route
sends it: keyring_authenticated_request and keyring_run_cli refuse it whoever asks, no CLI adapter may
receive it (cfkr_declarations.py), and no principal but the proxy's may use it, whatever it is granted
(cfkr_server._may_use). A ring that already holds a value under this name, as consolidate stores
ANTHROPIC_API_KEY, is taken over as it stands: no grant but the proxy principal's own reaches it from then
on, a "*" included, and the generic route stops sending it; the stored value, its manifest entry and its
grants are left as they are.

This module holds the name, the host and the check. It never reads, prints or sends a value, and a
check's refusal says what was expected, never what was received.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

SERVICE = "anthropic"
HOST = "api.anthropic.com"
KEY_NAME = "anthropic-api-key"
# The principal the KeyRing's Anthropic proxy runs as: the key's route is this principal's
# (cfkr_declarations.route_principal), and the key is granted to it.
PROXY_PRINCIPAL = "anthropic-proxy"


class ValueRejected(ValueError):
    """A value failed its check. The message says what was expected, never what was received."""


@dataclass(frozen=True)
class Declared:
    name: str
    service: str
    host: str
    destination: str  # where on a request to `host` the value travels
    validate: Callable[[str], str]  # returns the value to store, or raises ValueRejected
    typed: bool  # False: only a KeyRing flow writes it; intake refuses it from a prompt or a file
    label: str  # what the person at the prompt is asked for

    @property
    def hosts(self) -> list[str]:
        return [self.host]


# An API key is one word of letters, digits, '-' and '_' that starts sk-ant-api, 40 to 256 characters
# in all. Only that is stored; an Admin key and a login token each get a refusal of their own.
_API_KEY = re.compile(r"sk-ant-api[A-Za-z0-9_-]{30,246}")
_ANOTHER_KIND = (
    ("sk-ant-admin", "this is an Admin API key (it starts sk-ant-admin), and the KeyRing's Anthropic "
                     "proxy never holds one. Add an API key instead: it starts sk-ant-api."),
    ("sk-ant-oat", "this is a Claude login token (it starts sk-ant-oat), not an API key. Add an API key "
                   "instead: it starts sk-ant-api."),
)


def _api_key(value: str) -> str:
    key = value.strip() if isinstance(value, str) else ""
    for prefix, refusal in _ANOTHER_KIND:
        if key.startswith(prefix):
            raise ValueRejected(refusal)
    if not _API_KEY.fullmatch(key):
        raise ValueRejected("expected an Anthropic API key: one word of letters, digits, '-' and '_', "
                            "40 to 256 characters long, that starts sk-ant-api.")
    return key


DECLARED: dict[str, Declared] = {d.name: d for d in (
    Declared(KEY_NAME, SERVICE, HOST, "the x-api-key header of an Anthropic API request",
             _api_key, True, "your Anthropic API key (it starts sk-ant-api)"),
)}

RETIRED: dict[str, str] = {}


def declared(name: str) -> Declared | None:
    """The declaration for ``name``, exactly as spelled; None for any other name."""
    return DECLARED.get(name)
