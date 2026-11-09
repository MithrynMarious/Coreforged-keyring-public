"""A differential guard: wherever R5j's scrub cuts a fake key from a line, today's scrub cuts it too. R5j's scrub is
frozen beside this file as tests/frozen_scrub_r5j_33f3f00.py, byte for byte the errors module at 33f3f00, and only
this test loads it. The corpus crosses names, separators, what follows the key and wrappers, and adds every said-line
repro from CipherWard's R5g to R5k reviews (PRODUCTHARDEN-285 S-11, round 5l).
"""
from __future__ import annotations

import importlib.util
import itertools
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
FROZEN = HERE / "frozen_scrub_r5j_33f3f00.py"
CURRENT = HERE.parent / "src" / "coreforged_mcp" / "cfmcp_errors.py"
FAKE = "Fk" + "7q" * 10  # a 22-character fake, built so no whole key sits in this file. pragma: allowlist secret
MIN_R5J_CUTS = 1100  # R5j cuts 1147 of the corpus; fewer than this, and the guard compares too little to guard anything

NAMES = ["api_key", "apiKey", "X-Api-Key", "token", "access_token", "password", "client_secret", "db.password", "_token",
         "'api_key'", '"token"']
SEPARATORS = [": ", "=", ":", " = ", "\t"]
AFTER = ["", ": invalid format", ": expired", " is invalid", ", retrying", "}"]
WRAPPERS = [
    lambda line: line,
    lambda line: "Error: " + line,
    lambda line: "ValueError: " + line,
    lambda line: "ERROR: " + line,
    lambda line: "> " + line,  # a header line, as curl -v prints one
    lambda line: json.dumps({"detail": line}),  # a JSON pair
    lambda line: "GET https://api.example.com/v1?" + line,  # a URL
]
REPROS = [
    # R5g's review
    "auth failed: --key " + FAKE + " was refused", json.dumps({"name": "key", "value": FAKE}), json.dumps(["key", FAKE]),
    "failed with DB_PASSWORD=x$" + FAKE + " set", "failed with DB_PASSWORD=MyPassword" + FAKE + " set",
    "GET /v1?api_key=%2B" + FAKE + "&limit=3",
    "Command '['mysql', '--password', '" + FAKE + "']' returned non-zero exit status 1.", "{'api_key': '" + FAKE + "'}",
    'API_TOKEN="' + FAKE + '"', 'run --token "' + FAKE + '" now', "run --token:" + FAKE + " now",
    "Authorization: Token " + FAKE, "Authorization: Basic " + FAKE, "curl --user admin:" + FAKE + " https://x.io",
    "run --pass " + FAKE, "run --pw " + FAKE, "openssl rsa -passin pass:" + FAKE + " -in k.pem",
    json.dumps({"dbtoken": FAKE}), "masterkey=" + FAKE, json.dumps({"accountkey": FAKE}), "run --dbpass " + FAKE,
    # R5h's review
    'api_key: "' + FAKE + '"', "token: '" + FAKE + "'", 'api_key = "' + FAKE + '"', "api_key = " + FAKE,
    "Authorization: Bot " + FAKE, "Authorization: SSWS " + FAKE, "Authorization: Api-Key " + FAKE,
    "https:\\/\\/user:" + FAKE + "@db.example.com", "dial failed: root:" + FAKE + "@tcp(127.0.0.1:3306)/app",
    json.dumps({"body": json.dumps({"api_key": FAKE})}), "DB_PASSWORD=$ecret" + FAKE, json.dumps({"api_key": "$ecret" + FAKE}),
    "url=https://api.x.io/v1?api_key=" + FAKE, "query=api_key=" + FAKE, "curl --user 'admin:" + FAKE + "' https://x.io",
    'curl -u "admin:' + FAKE + '" https://x.io', "curl --proxy-user admin:" + FAKE, "curl -U admin:" + FAKE,
    "curl -uadmin:" + FAKE, "http -a admin:" + FAKE + " x.io", "dbpw=" + FAKE, "openssl enc -k " + FAKE + " -in a",
    # R5i's review
    "X-Api-Key:-" + FAKE, "curl -u admin:/" + FAKE + " https://x.io", "DB_PASSWORD=changeme" + FAKE,
    "TOKEN=${" + FAKE + "}", "token: <" + FAKE + ">", "redis-cli -h cache -a " + FAKE + " ping",
    "openssl enc -aes-128-cbc -K " + FAKE + " -iv 00",
    # R5j's review
    "${API_KEY:-" + FAKE + "}", "${API_KEY:?" + FAKE + "}", "API_KEY=${API_KEY:-" + FAKE + "}",
    "ValueError: api_key: " + FAKE, "Error: X-Api-Key: " + FAKE, "ERROR: token: " + FAKE + " is invalid",
    "warning: password: " + FAKE, "sshpass -p " + FAKE + " ssh host", "mongosh mongodb://db.example.com -p " + FAKE,
    "smbclient //srv/share -U user%" + FAKE,
    # R5k's review
    "api_key: " + FAKE + ": invalid format", "invalid token: " + FAKE + ": expired", "X-Api-Key: " + FAKE + ":",
    "Error: db.password: " + FAKE, "Error: _token: " + FAKE, "Error: 'api_key': " + FAKE, "X-Api-Key: -" + FAKE,
    "${API_KEY:=" + FAKE + "}", "${API_KEY:+" + FAKE + "}",
]


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def corpus() -> list[str]:
    crossed = [wrap(name + separator + FAKE + after)
               for name, separator, after, wrap in itertools.product(NAMES, SEPARATORS, AFTER, WRAPPERS)]
    return crossed + REPROS


def test_today_cuts_every_key_r5j_cut():
    frozen, current = _load(FROZEN, "frozen_scrub_r5j"), _load(CURRENT, "current_scrub_for_guard")
    lines = corpus()
    cut_by_r5j = [line for line in lines if FAKE not in frozen.scrub(line)]
    kept_now = [line for line in cut_by_r5j if FAKE in current.scrub(line)]
    cut_only_now = [line for line in lines if FAKE in frozen.scrub(line) and FAKE not in current.scrub(line)]
    print(f"GUARD corpus={len(lines)} r5j_cuts={len(cut_by_r5j)} kept_now={len(kept_now)}")
    assert len(cut_by_r5j) >= MIN_R5J_CUTS, f"the guard compared only {len(cut_by_r5j)} lines R5j cut"
    # R5k cut ValueError: api_key: <key> and its kind, which R5j kept, so R5j's own scrub always leaves some here.
    assert cut_only_now, "the frozen scrub cuts every key today's scrub cuts, so it isn't R5j's"
    shown = "; ".join(line.replace(FAKE, "<FAKE>") for line in kept_now[:15])
    assert not kept_now, f"{len(kept_now)} lines R5j cut keep the key now: {shown}"
