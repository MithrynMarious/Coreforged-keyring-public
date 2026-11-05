"""A host lookup that failed for now is told apart from a host that isn't public: it's transient, and still nothing is
sent (PRODUCTHARDEN-285 S-11, round 5). No lookup goes out: getaddrinfo is a stand-in.
"""
from __future__ import annotations

import socket

import pytest

from test_s11_keyring_errors import home, ring, server  # noqa: F401

HOST = "api.s11-r5.example"


def _lookup_failing_with(errno):
    def lookup(host, *args, **kwargs):
        raise socket.gaierror(errno, "s11 r5: made up")
    return lookup


def test_a_lookup_that_failed_for_now_is_transient_and_still_refused(server, monkeypatch):  # noqa: F811
    monkeypatch.setattr(socket, "getaddrinfo", _lookup_failing_with(socket.EAI_AGAIN))
    with pytest.raises(server._LookupLater):
        server._ssrf_error(HOST)
    refused = server._refusal("lookup_later", server._LOOKUP_LATER.format(host=HOST))
    assert refused["errorCategory"] == "transient" and refused["isRetryable"] is True


def test_a_host_that_doesnt_resolve_still_reads_as_not_public(server, monkeypatch):  # noqa: F811
    monkeypatch.setattr(socket, "getaddrinfo", _lookup_failing_with(socket.EAI_NONAME))
    assert server._resolve_ips(HOST) == []
    assert server._ssrf_error(HOST) == f"'{HOST}' does not resolve to a public address."
