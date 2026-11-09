"""A GET whose reply broke off is never sent again (PRODUCTHARDEN-285 S-11, round 5b). A fake transport answers every
send, and a public address answers the host check, so nothing goes out.
"""
from __future__ import annotations

import pytest

from test_s11_keyring_errors import _Reply, home, ring, server  # noqa: F401


@pytest.fixture(autouse=True)
def no_dns(server, monkeypatch):  # noqa: F811
    monkeypatch.setattr(server, "_resolve_ips", lambda host: ["140.82.112.5"])


class _BrokenReply(_Reply):
    """A delivered request whose reply breaks off as it's read."""

    def read(self, *args):
        raise ConnectionResetError("s11 r5b: the reply broke off")


def test_a_get_whose_reply_broke_off_is_never_sent_again(server, monkeypatch):  # noqa: F811
    sent = []
    answers = [_BrokenReply(200, b""), _Reply(200, b"{}")]

    def urlopen(req, timeout=30):
        sent.append(req.get_method())
        return answers[len(sent) - 1]
    monkeypatch.setattr(server, "safe_urlopen", urlopen)
    answer = server.keyring_authenticated_request(service="github", secret_name="gh", endpoint="user")
    assert sent == ["GET"] and answer["errorCategory"] == "transient" and answer["isRetryable"] is False
    assert "tried" not in answer
