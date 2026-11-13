"""The KeyRing's send path flags the method urllib really sends, leaves a 429 to the agent, and cuts a service's escaped
echoes of a secret (PRODUCTHARDEN-285 S-11, round 5). A fake transport answers every send.
"""
from __future__ import annotations

import io
import json
import urllib.error

import pytest

from test_s11_keyring_errors import _Reply, home, ring, server  # noqa: F401

SLASHED = "FAKE/s11r5&<needle>-VALUE-0000"  # pragma: allowlist secret
ACCENTED = "FAKE-s11r5-été-VALUE-1111"  # pragma: allowlist secret


@pytest.fixture(autouse=True)
def no_dns(server, monkeypatch):  # noqa: F811
    """The host check resolves names; here a public address answers, so no lookup goes out."""
    monkeypatch.setattr(server, "_resolve_ips", lambda host: ["140.82.112.5"])


def _transport(*answers):
    sent = []

    def urlopen(req, timeout=30):
        sent.append(req.get_method())
        answer = answers[len(sent) - 1]
        if isinstance(answer, BaseException):
            raise answer
        return answer
    return urlopen, sent


def _answer(code):
    return urllib.error.HTTPError("https://api.github.com/user", code, "answer", {}, io.BytesIO(b"{}"))


@pytest.mark.parametrize("failure", ["timeout", 503])
def test_an_empty_method_with_a_body_goes_once_as_a_post_flagged_not_retryable(server, monkeypatch, failure):  # noqa: F811
    first = TimeoutError("slow") if failure == "timeout" else _answer(503)
    urlopen, sent = _transport(first, _Reply(200, b"{}"))
    monkeypatch.setattr(server, "safe_urlopen", urlopen)
    answer = server.keyring_authenticated_request(service="github", secret_name="gh", endpoint="user", method="",
                                                  body={"s11": True})
    assert sent == ["POST"] and answer["errorCategory"] == "transient" and answer["isRetryable"] is False
    assert "tried" not in answer


def test_a_429_isnt_sent_again_at_once_and_stays_the_agents_to_retry(server, monkeypatch):  # noqa: F811
    urlopen, sent = _transport(_answer(429), _Reply(200, b"{}"))
    monkeypatch.setattr(server, "safe_urlopen", urlopen)
    answer = server.keyring_authenticated_request(service="github", secret_name="gh", endpoint="user")
    assert sent == ["GET"] and answer["errorCategory"] == "transient" and answer["isRetryable"] is True
    assert "tried" not in answer


def test_a_services_escaped_echoes_of_the_secret_are_cut(server):  # noqa: F811
    go = SLASHED.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    echoes = [SLASHED.replace("/", "\\/"), go, go.replace("/", "\\/"), json.dumps(ACCENTED)[1:-1]]
    for echo in echoes:
        scrubbed = server._scrubbed({"error": f"bad value {echo} here"}, server._ads_needles(SLASHED, ACCENTED))
        text = json.dumps(scrubbed, ensure_ascii=False)
        assert "needle" not in text and "VALUE-0000" not in text and "VALUE-1111" not in text, echoes.index(echo)
