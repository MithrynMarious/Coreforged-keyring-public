"""The KeyRing's walk over a response is cheap, and its scrub is the one it was.

INTENT: code does make the needles' bytes ready once for a whole walk (cli_bridge._Scrubber) and skips what can't hold a needle, so a 10,000-row page is walked in about a tenth of a second and not ten;
check expects the walk's output equal, string for string, to the earlier walk's (a copy of it is below) on generated responses with made-up values planted in every form the scrub catches;
spec says (the team lead's wb38 brief, on the judge's LOW-1 of wb20): make the walk cheap without weakening the scrub: a response that held a secret before has it removed now, in every form the walk caught.
Tests named guard pass before the change too; the cost tests are red on the earlier code. Every value here is made up.
"""
import base64
import importlib.util
import json
import random
import re
import sys
import urllib.parse
from pathlib import Path

import pytest

from s45_fixtures import scratch_ring

PLUGIN = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"
ALPHA = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
B64 = ALPHA + "+/"
REDACTED = "***REDACTED***"


# --- the walk as it was, copied from the code before the change: the reference every output is held to ---

_OLD_RUN = re.compile(r"[A-Za-z0-9+/_-]{8,}={0,2}")


def _old_cut_encoded(text, needles):
    wanted = [n.encode("utf-8") for n in needles if isinstance(n, str) and len(n) >= 4]
    wanted += [n.encode("utf-16-le") for n in needles if isinstance(n, str) and len(n) >= 4]
    if not wanted:
        return text

    def cut(match):
        run = match.group(0)
        standard = run.replace("-", "+").replace("_", "/").rstrip("=")
        for start in range(4):
            body = standard[start:]
            try:
                decoded = base64.b64decode(body + "=" * (-len(body) % 4))
            except ValueError:
                continue
            if any(n in decoded for n in wanted):
                return "***REDACTED***"
        return run

    return _OLD_RUN.sub(cut, text)


def _old_scrub(text, needles):
    for needle in needles:
        text = text.replace(needle, "***REDACTED***")
    return _old_cut_encoded(text, needles)


def _old_walk(obj, needles):
    if isinstance(obj, str):
        return _old_scrub(obj, needles)
    if isinstance(obj, dict):
        return {_old_walk(k, needles): _old_walk(v, needles) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_old_walk(v, needles) for v in obj]
    return obj


# --- made-up values, and the needles the routes build from them ---

def _junk(rnd, n, alphabet=B64):
    return "".join(rnd.choice(alphabet) for _ in range(n))


_R = random.Random(38)
MADE_UP = ["made-up-literal-value-0f3a9c71",  # pragma: allowlist secret
           'made/up+literal"with=odd&chars<>',  # pragma: allowlist secret
           "made-up-long-" + _junk(_R, 150, ALPHA)]  # pragma: allowlist secret
PEM = "-----BEGIN" + " PRIVATE KEY-----\n" + "\n".join(_junk(_R, 64) for _ in range(12)) + "\n-----END" + " PRIVATE KEY-----\n"  # pragma: allowlist secret
DOC = json.dumps({"type": "service_account", "pass" + "word": "pw12", "client_" + "secret": "abcd7", "private" + "_key": PEM,  # pragma: allowlist secret
                  "client_email": "made-up@made-up-project.iam.gserviceaccount.com"})
THREE = ".".join(base64.urlsafe_b64encode(_junk(_R, n).encode()).decode().rstrip("=") for n in (40, 120, 340))  # pragma: allowlist secret
LONG_ONLY = "made-up-only-" + _junk(_R, 40, ALPHA)  # pragma: allowlist secret


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    """The KeyRing server, loaded under a scratch home as the other keyring tests load it."""
    with pytest.MonkeyPatch.context() as mp:
        scratch_ring(mp, tmp_path_factory.mktemp("wb38home"))
        mp.syspath_prepend(str(PLUGIN))
        spec = importlib.util.spec_from_file_location("_kr_wb38_srv", PLUGIN / "cfkr_server.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def needle_sets(server):
    base = server._ads_needles(LONG_ONLY)
    return {
        "the DAM route's: a service-account document, two keys and a three-part assertion": server._ads_needles(DOC, MADE_UP[0], MADE_UP[2], THREE),
        "one long value, every needle 9 characters or more": base,
        "two values with odd characters": server._ads_needles(MADE_UP[0], MADE_UP[1]),
        "a short sensitive field, so needles of 4 and 5 characters": server._ads_needles(DOC),
        "tiny needles and one that matches inside the redaction": sorted(["REDA", "ACTE", "xx", "ab", "***R"] + base, key=len, reverse=True),
        "no needles": [],
    }


def _forms(value):
    """A made-up value as a host might send it back: as it is, JSON-escaped, URL-encoded, and in base64 whole, after a prefix, and as UTF-16 text."""
    raw = value.encode("utf-8")
    out = [value, json.dumps(value)[1:-1], urllib.parse.quote(value, safe=""), urllib.parse.quote_plus(value), value.replace("/", "\\/")]
    for encode in (base64.b64encode, base64.urlsafe_b64encode):
        whole = encode(raw).decode()
        out += [whole, whole.rstrip("=")]
        for prefix in (b"Bearer ", b"Basic user:", b"x", b"xy"):
            out += [encode(prefix + raw).decode(), encode(prefix + raw + b"!!").decode().rstrip("=")]
        out += [encode(value.encode("utf-16-le")).decode(), encode(b"Bearer " + value.encode("utf-16-le")).decode()]
    out += [value[:len(value) // 2], value[len(value) // 2:]]
    return out


def _planted(needles):
    planted = list(needles)
    for value in (MADE_UP[0], MADE_UP[1], MADE_UP[2], LONG_ONLY, "pw12", "abcd7"):
        planted += _forms(value)
    planted += [line for line in PEM.splitlines() if line]
    return planted or ["nothing planted"]


PLAIN = ["", " ", "US", "2026-11-24", "20261124", "/resources/tools/", "Organic Search", "(not set)", "12345678", "0.123456789", "3.14159265358979", "REDACTED", "***REDACTED***",
         "YWJjZGVmZ2hpamtsbW5vcA==", "naïve café ☕ 日本語 🙂", "\u0000\u0001 control", "a" * 7, "a" * 8, "a" * 9, "/" * 8, "-" * 9, "=" * 5, "AAAAAAAAAAAA", "Zm9vYmFy", "\ud800 lone"]
UNICODE = list("é日本語🙂☕ñ́‏ abc XYZ 019")


def _word(rnd):
    return "".join(rnd.choice(ALPHA + " /._-+=:&?%") for _ in range(rnd.randint(0, 30)))


def _text(rnd, planted):
    r = rnd.random()
    if r < 0.28:
        s = rnd.choice(PLAIN)
    elif r < 0.42:
        s = _word(rnd)
    elif r < 0.50:
        s = "".join(rnd.choice(UNICODE) for _ in range(rnd.randint(0, 12)))
    elif r < 0.55:
        middle = rnd.choice(planted)
        s = " ".join(_word(rnd) for _ in range(rnd.randint(100, 400))) + " " + middle + " " + " ".join(_word(rnd) for _ in range(rnd.randint(100, 400)))
    else:
        s = rnd.choice(planted)
    if rnd.random() < 0.4:
        s = _word(rnd)[:rnd.randint(0, 6)] + s + _word(rnd)[:rnd.randint(0, 6)]
    return s


def _value(rnd, planted, depth=0):
    r = rnd.random()
    if depth >= 4 or r < 0.45:
        return _text(rnd, planted)
    if r < 0.55:
        return rnd.choice([0, 1, -5, 10 ** 15, 3.5, 0.0, True, False, None, 1e-9])
    if r < 0.78:
        return [_value(rnd, planted, depth + 1) for _ in range(rnd.randint(0, 6))]
    return {_text(rnd, planted): _value(rnd, planted, depth + 1) for _ in range(rnd.randint(0, 6))}


def _response(rnd, planted):
    return {"rows": [_value(rnd, planted) for _ in range(40)], "rowCount": 40, "kind": _text(rnd, planted), _text(rnd, planted): [_text(rnd, planted)]}


# --- the scrub is the one it was ---

@pytest.mark.parametrize("seed", range(20))
@pytest.mark.parametrize("which", range(6))
def test_the_walk_returns_what_the_earlier_walk_returned(server, needle_sets, which, seed):
    name = list(needle_sets)[which]
    needles = needle_sets[name]
    response = _response(random.Random(seed * 100 + which), _planted(needles))
    assert server._scrubbed(response, needles) == _old_walk(response, needles), name


def test_the_generated_responses_hold_values_the_walk_removes(server, needle_sets):
    changed = 0
    for seed in range(20):
        for name in ("one long value, every needle 9 characters or more", "the DAM route's: a service-account document, two keys and a three-part assertion"):
            needles = needle_sets[name]
            response = _response(random.Random(seed), _planted(needles))
            changed += server._scrubbed(response, needles) != response
    assert changed >= 30, changed  # of 40: the equality above isn't two walks that both did nothing


def test_every_form_the_walk_caught_it_still_catches(server, needle_sets):
    needles = needle_sets["one long value, every needle 9 characters or more"]
    for form in _forms(LONG_ONLY):
        if form in (LONG_ONLY[:len(LONG_ONLY) // 2], LONG_ONLY[len(LONG_ONLY) // 2:]):
            continue  # a half of a value is no form of it
        out = server._scrubbed({"a": [form], form: "k"}, needles)
        assert out == _old_walk({"a": [form], form: "k"}, needles), form
        assert LONG_ONLY not in json.dumps(out) and form not in json.dumps(out), form  # the walk removes the value and its form, as it did


def test_the_decoded_size_a_run_can_have_is_bounded_by_its_length():
    rnd = random.Random(1)
    for length in range(0, 300):
        for _ in range(8):
            body = "".join(rnd.choice(B64) for _ in range(length))
            for start in range(4):
                part = body[start:]
                try:
                    decoded = base64.b64decode(part + "=" * (-len(part) % 4))
                except ValueError:
                    continue
                assert len(decoded) <= (3 * length) // 4, (length, start)


def test_a_run_is_cut_at_every_alignment_and_needle_length_the_earlier_walk_cut_it(server):
    rnd = random.Random(5)
    for size in list(range(4, 40)) + [64, 200]:
        needle = "".join(rnd.choice(ALPHA) for _ in range(size))
        for prefix in (b"", b"x", b"xy", b"xyz", b"Bearer "):
            for encode in (base64.b64encode, base64.urlsafe_b64encode):
                for text_form in (needle.encode("utf-8"), needle.encode("utf-16-le")):
                    coded = encode(prefix + text_form).decode()
                    for shown in (coded, coded.rstrip("="), "q" + coded, coded + "q", " " + coded + " ", "a-" + coded[3:]):
                        scrub = server.cli_bridge._Scrubber([needle])
                        assert scrub(shown) == _old_scrub(shown, [needle]), (size, prefix, shown)
    # the same, with the shortest needle at the floor and a long one beside it
    needles = sorted(["wxyz", "made-up-long-needle-0123456789"], key=len, reverse=True)
    for shown in ("d3h5eg==", "AAAAd3h5egAA", "xxxxxxxxxxd3h5eg==", "bWFkZS11cC1sb25nLW5lZWRsZS0wMTIzNDU2Nzg5"):
        assert server.cli_bridge._Scrubber(needles)(shown) == _old_scrub(shown, needles), shown


def test_texts_shorter_than_every_needle_and_every_run_come_back_as_they_were(server, needle_sets):
    needles = needle_sets["one long value, every needle 9 characters or more"]
    for text in ["", "a", "1234567", "abcdefg", "(not set)", "US", "2026-1-1"]:
        assert server._scrubbed(text, needles) == _old_scrub(text, needles) == text


def test_values_that_are_not_text_or_lists_or_dicts_come_back_as_they_were(server, needle_sets):
    needles = needle_sets["one long value, every needle 9 characters or more"]
    for value in (0, 7, -3.5, True, False, None, (1, "a"), b"bytes", {1, 2}):
        assert server._scrubbed(value, needles) is value
    assert server._scrubbed({"a": (LONG_ONLY,)}, needles) == _old_walk({"a": (LONG_ONLY,)}, needles)  # as before, a tuple isn't opened


def test_a_str_subclass_is_scrubbed_as_it_was(server, needle_sets):
    class Text(str):
        pass
    needles = needle_sets["one long value, every needle 9 characters or more"]
    value = Text("x " + LONG_ONLY + " y")
    assert server._scrubbed([value], needles) == _old_walk([value], needles) == ["x " + REDACTED + " y"]


def test_needles_that_are_not_all_text_are_scrubbed_as_the_earlier_function_did(server):
    odd = ["", "abcdefghij"]
    data = {"k": ["xabcdefghijx", "abc", ""]}
    assert server._scrubbed(data, odd) == _old_walk(data, odd)
    for bad in ([5], ["abcdefghij", None]):
        with pytest.raises(TypeError):
            _old_walk(["abcdefghij text"], bad)
        with pytest.raises(TypeError):
            server._scrubbed(["abcdefghij text"], bad)


def test_the_live_function_still_agrees_with_the_copy_of_the_earlier_one(server, needle_sets):
    """The routes' own _scrub (run_cli uses it) is what the copy above was taken from: if it changes, this says so before the walk drifts from it."""
    needles = needle_sets["the DAM route's: a service-account document, two keys and a three-part assertion"]
    rnd = random.Random(11)
    planted = _planted(needles)
    for _ in range(300):
        text = _text(rnd, planted)
        assert server.cli_bridge._scrub(text, needles) == _old_scrub(text, needles)


def test_guard_a_walk_carries_nothing_to_the_next_one(server):
    first, second = server._ads_needles(MADE_UP[0]), server._ads_needles(MADE_UP[2])
    data = {"a": "x " + MADE_UP[0] + " y"}
    assert server._scrubbed(data, first) == {"a": "x " + REDACTED + " y"}
    assert server._scrubbed(data, second) == data  # the second walk knows only its own needles


# --- the cost: the needles are made ready once, not once per string ---

def test_a_walk_works_the_needles_out_once_and_not_once_for_each_string(server):
    class Counted(str):
        calls = 0

        def encode(self, *args, **kwargs):
            Counted.calls += 1
            return str.encode(self, *args, **kwargs)
    needles = [Counted(n) for n in server._ads_needles(LONG_ONLY)]
    page = [{"value": f"/resources/tools/page-{i}"} for i in range(3000)]
    server._scrubbed(page, needles)
    assert Counted.calls == 2 * sum(1 for n in needles if len(n) >= 4), Counted.calls  # the UTF-8 and the UTF-16 form of each, and no more however many strings


def test_a_text_the_walk_has_scrubbed_is_not_scrubbed_again(server, monkeypatch):
    class Spy:
        calls = 0

        def __init__(self, real):
            self.real = real

        def sub(self, function, text):
            Spy.calls += 1
            return self.real.sub(function, text)
    monkeypatch.setattr(server.cli_bridge, "_BASE64_RUN", Spy(server.cli_bridge._BASE64_RUN))
    server._scrubbed(["/resources/tools/the-same-page"] * 1000 + [{"/resources/tools/the-same-page": "/resources/tools/the-same-page"}], server._ads_needles(LONG_ONLY))
    assert Spy.calls == 1, Spy.calls


def test_a_walk_remembers_a_bounded_number_of_texts(server):
    scrub = server.cli_bridge._Scrubber(server._ads_needles(LONG_ONLY))
    for i in range(server.cli_bridge._WALK_MEMORY + 25):
        scrub(f"text number {i}")
    assert len(scrub._seen) == server.cli_bridge._WALK_MEMORY
    assert scrub(f"text number {server.cli_bridge._WALK_MEMORY + 10}") == f"text number {server.cli_bridge._WALK_MEMORY + 10}"  # past the memory, still scrubbed


def test_the_routes_walk_builds_its_scrubber_once_for_a_whole_response(server, monkeypatch):
    built = []
    real = server.cli_bridge._Scrubber
    monkeypatch.setattr(server.cli_bridge, "_Scrubber", lambda needles: built.append(1) or real(needles))
    server._scrubbed({"rows": [{"v": [str(i) for i in range(50)]} for _ in range(200)]}, server._ads_needles(LONG_ONLY))
    assert built == [1]
