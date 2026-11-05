"""The send path's needles cut a secret as JavaScript and Go echo it, and as PHP echoes it with only its first slash
escaped (PRODUCTHARDEN-285 S-11, round 5b). Nothing is sent: the needles are built and applied directly.
"""
from __future__ import annotations

import json

from test_s11_keyring_errors import home, ring, server  # noqa: F401

QUOTED = 'FAKE"s11r5b\\é<x>-VALUE-2222'  # pragma: allowlist secret
SLASHES = "FAKE/s11/r5b-VALUE-3333"  # pragma: allowlist secret


def test_javascripts_and_gos_echoes_and_a_half_escaped_php_one_are_cut(server):  # noqa: F811
    javascript = json.dumps(QUOTED, ensure_ascii=False)[1:-1]
    go = javascript.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    php_first = SLASHES.replace("/", "\\/", 1)
    needles = server._ads_needles(QUOTED, SLASHES)
    for which, echo in (("javascript", javascript), ("go", go), ("php first slash", php_first)):
        text = json.dumps(server._scrubbed({"error": f"bad value {echo} here"}, needles), ensure_ascii=False)
        assert "VALUE-2222" not in text and "VALUE-3333" not in text, which
