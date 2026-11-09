"""One local retry, at most, on the KeyRing's send path, for a GET whose failure is transient (PRODUCTHARDEN-285 S-11).

A fake transport answers every send. A GET that times out once and then answers is sent once more and says so in
tried. A POST is never sent again, a second failure isn't retried again, and a refusal is never retried.
"""
from __future__ import annotations

import io
import urllib.error

import pytest

from test_s11_keyring_errors import _Reply, home, ring, server  # noqa: F401


@pytest.fixture(autouse=True)
def no_dns(server, monkeypatch):  # noqa: F811
    """The host check resolves names; here a public address answers, so no lookup goes out."""
    monkeypatch.setattr(server, "_resolve_ips", lambda host: ["140.82.112.5"])


def _transport(*answers):
    """safe_urlopen that answers in turn: an exception is raised, anything else is the reply."""
    sent = []

    def urlopen(req, timeout=30):
        sent.append(req.get_method())
        answer = answers[len(sent) - 1]
        if isinstance(answer, BaseException):
            raise answer
        return answer
    return urlopen, sent


def _refusal(code):
    return urllib.error.HTTPError("https://api.github.com/user", code, "refused", {}, io.BytesIO(b"{}"))


def test_a_get_that_times_out_once_and_then_answers_is_sent_once_more_and_says_so(server, monkeypatch):  # noqa: F811
    urlopen, sent = _transport(TimeoutError("slow"), _Reply(200, b'{"login": "s11"}'))
    monkeypatch.setattr(server, "safe_urlopen", urlopen)
    answer = server.keyring_authenticated_request(service="github", secret_name="gh", endpoint="user")
    assert sent == ["GET", "GET"] and answer["status"] == 200 and answer["data"] == {"login": "s11"}
    assert answer["tried"] == [server._TRIED_AGAIN]


@pytest.mark.parametrize("method", ["POST", "HEAD"])
def test_only_a_get_is_sent_again(server, monkeypatch, method):  # noqa: F811
    urlopen, sent = _transport(TimeoutError("slow"), _Reply(200, b"{}"))
    monkeypatch.setattr(server, "safe_urlopen", urlopen)
    answer = server.keyring_authenticated_request(service="github", secret_name="gh", endpoint="user",
                                                  method=method, body={"s11": True} if method == "POST" else None)
    assert sent == [method] and answer["errorCategory"] == "transient" and "tried" not in answer


def test_a_second_failure_isnt_retried_again(server, monkeypatch):  # noqa: F811
    urlopen, sent = _transport(TimeoutError("slow"), TimeoutError("still slow"), _Reply(200, b"{}"))
    monkeypatch.setattr(server, "safe_urlopen", urlopen)
    answer = server.keyring_authenticated_request(service="github", secret_name="gh", endpoint="user")
    assert sent == ["GET", "GET"] and answer["errorCategory"] == "transient"
    assert answer["tried"] == [server._TRIED_AGAIN]


def test_a_refusal_is_never_retried(server, monkeypatch):  # noqa: F811
    for code in (403, 422):
        urlopen, sent = _transport(_refusal(code), _Reply(200, b"{}"))
        monkeypatch.setattr(server, "safe_urlopen", urlopen)
        answer = server.keyring_authenticated_request(service="github", secret_name="gh", endpoint="user")
        assert sent == ["GET"] and answer["errorCategory"] != "transient" and "tried" not in answer
