"""The KeyRing's first run: the first key works with no restart and no second command, and a Google sign-in can finish on
another computer, asks which account, and stops after one failure (KR-01, KR-02, KR-10, KR-11, KR-12).

Every test runs under a scratch HOME with invented values only; nothing here reaches Google, a keychain or the network.
The token endpoint is a stand-in, and the "pasted address" is built from the consent address the flow itself showed.
"""
import argparse
import json
import sys
import urllib.parse
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_control_signing as control_signing  # noqa: E402
import cfkr_intake as intake  # noqa: E402
import cfkr_oauth_loopback as loopback  # noqa: E402
import cfkr_server as server  # noqa: E402
from test_keyring_gates_harden import _file, at_a_console, file_backend, home  # noqa: E402,F401

CLIENT_ID = "1234567890-fakeclient.apps.googleusercontent.com"
CLIENT_PHRASE = "fake-client-phrase-0001"  # pragma: allowlist secret
GRANT_STAND_IN = "fake-grant-stand-in-0001"  # pragma: allowlist secret
CODE_STAND_IN = "fake-code-0001"  # pragma: allowlist secret
PROVIDER = loopback.Provider(
    name="google-ads", auth_endpoint="https://accounts.google.com/o/oauth2/v2/auth",
    token_endpoint="https://oauth2.googleapis.com/token", token_host="oauth2.googleapis.com",
    scope="https://www.googleapis.com/auth/adwords")
BASE = ["oauth", "google-ads", "--grant", "my-agent", "--account", "owner@example.com"]
LATE = "no answer came back from the browser in time"


def _add_first_key(tmp_path, name="first-key"):
    value = _file(tmp_path, name + ".txt", "fake-value-" + name)
    return intake.main(["add", name, "--from-file", str(value), "--grant", "my-agent"])


# --- KR-01: the first key shows with no restart -------------------------------------------------------------------

def test_the_first_key_is_listed_with_no_restart(home, file_backend, tmp_path, at_a_console, monkeypatch):
    monkeypatch.setenv("COREFORGED_CALLER", "my-agent")
    control_signing.resign(require_terminal=False)  # signing is set up, as after the gateway's first run
    at_a_console(["my-agent"])
    assert intake.standing_at_init("my-agent") == "standing"
    user = home / ".coreforged" / "keyring"
    assert server._manifest_path() != str(user / "secret_manifest.json")  # running, with no key yet: the template
    assert "first-key" not in json.dumps(server.keyring_list_available(), default=str)
    assert _add_first_key(tmp_path) == 0  # the buyer's terminal, while the gateway keeps running
    assert server._manifest_path() == str(user / "secret_manifest.json")
    assert server._permissions_path() == str(user / "permissions.json")
    assert server.MANIFEST_PATH == server._manifest_path()  # the module's own names follow
    assert "first-key" in json.dumps(server.keyring_list_available(), default=str)


def test_a_path_something_else_set_is_left_alone(home, monkeypatch, tmp_path):
    mine = str(tmp_path / "elsewhere.json")
    monkeypatch.setattr(server, "MANIFEST_PATH", mine)
    assert server._manifest_path() == mine


# --- KR-02: init makes the caller standing; removing a key never takes it away -----------------------------------

def test_init_makes_the_caller_standing_so_the_first_key_works(home, file_backend, tmp_path, at_a_console, monkeypatch):
    monkeypatch.setenv("COREFORGED_CALLER", "my-agent")  # the launch names it, as init wrote the entry
    control_signing.resign(require_terminal=False)
    shown = at_a_console(["my-agent"])
    assert intake.standing_at_init("my-agent") == "standing"
    assert len(shown) == 1 and "my-agent" in shown[0]  # one question, the allow-caller one, typed by a person
    assert server.signed_callers()["standing"] == ["my-agent"]
    assert _add_first_key(tmp_path) == 0
    assert server.caller_refusal("my-agent") is None  # the first request is served: no set-caller
    assert "first-key" in json.dumps(server.keyring_list_available(), default=str)  # and listed, with no restart


def test_removing_the_last_key_leaves_the_standing_yes(home, file_backend, tmp_path, at_a_console, monkeypatch):
    monkeypatch.setenv("COREFORGED_CALLER", "my-agent")
    control_signing.resign(require_terminal=False)
    at_a_console(["my-agent"])
    assert intake.standing_at_init("my-agent") == "standing"
    assert _add_first_key(tmp_path) == 0
    assert intake.main(["remove", "first-key"]) == 0
    assert server.signed_callers()["standing"] == ["my-agent"]
    assert _add_first_key(tmp_path, "second-key") == 0
    assert server.caller_refusal("my-agent") is None


def test_without_it_the_first_key_is_still_refused(home, file_backend, tmp_path, monkeypatch):
    monkeypatch.setenv("COREFORGED_CALLER", "my-agent")
    control_signing.resign(require_terminal=False)
    assert _add_first_key(tmp_path) == 0
    assert "not a standing caller" in server.caller_refusal("my-agent")  # the gate this fix goes through is still there


def test_no_terminal_means_nothing_is_asked_and_nothing_changes(home, tmp_path):
    assert intake.standing_at_init("my-agent") == "not asked"
    assert server.signed_callers()["standing"] == []


@pytest.mark.parametrize("answer", ["somebody-else", "", None])
def test_an_answer_that_is_not_the_name_leaves_it_unstanding(home, at_a_console, answer):
    at_a_console([answer] if answer is not None else [])
    assert intake.standing_at_init("my-agent") == "declined"
    assert server.signed_callers()["standing"] == []


def test_cmd_init_asks_once_after_the_entry_is_written(monkeypatch, capsys):
    from coreforged_mcp import cfmcp_cli as cli
    asked = []
    monkeypatch.setattr(cli, "_cmd_init_files", lambda args: None)
    monkeypatch.setattr(intake, "_stdin_is_terminal", lambda: True)
    monkeypatch.setattr(intake, "standing_at_init", lambda caller: asked.append(caller) or "declined")
    assert cli.cmd_init(argparse.Namespace(caller="my-agent", print_only=False)) is None
    assert asked == ["my-agent"]
    assert "allow-caller my-agent" in capsys.readouterr().out  # told plainly what is left, in one line
    for args in (argparse.Namespace(caller=None, print_only=False), argparse.Namespace(caller="my-agent", print_only=True)):
        assert cli.cmd_init(args) is None
    monkeypatch.setattr(cli, "_cmd_init_files", lambda args: 1)  # an init that failed asks nothing
    assert cli.cmd_init(argparse.Namespace(caller="my-agent", print_only=False)) == 1
    assert asked == ["my-agent"]


# --- KR-11: the answer can come back by paste ---------------------------------------------------------------------

def _consent_state(url):
    return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))["state"]


def _token_endpoint(monkeypatch, sent):
    class Answer:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return json.dumps({"refresh_token": GRANT_STAND_IN, "scope": PROVIDER.scope,
                               "refresh_token_expires_in": 604800}).encode()

    def fake(req, timeout=None):
        sent.append(req.data)
        return Answer()
    monkeypatch.setattr(loopback, "safe_urlopen", fake)


def _paste_of(shown, **params):
    def read_paste():
        url, port = shown[0]
        query = {"state": _consent_state(url), "code": CODE_STAND_IN, **params}
        return f"http://127.0.0.1:{port}/?{urllib.parse.urlencode({k: v for k, v in query.items() if v is not None})}"
    return read_paste


def test_a_pasted_address_lands_the_token_for_a_browser_on_another_computer(monkeypatch):
    sent, shown = [], []
    _token_endpoint(monkeypatch, sent)
    grant = loopback.run(PROVIDER, CLIENT_ID, CLIENT_PHRASE, timeout=5, paste_only=True,
                         present=lambda url, port: shown.append((url, port)), read_paste=_paste_of(shown))
    assert grant.refresh_token == GRANT_STAND_IN
    body = urllib.parse.parse_qs(sent[0].decode())
    assert body["code"] == [CODE_STAND_IN] and "code_verifier" in body
    assert body["redirect_uri"] == [f"http://127.0.0.1:{shown[0][1]}/"]  # the one the consent address named


def test_no_answer_in_time_offers_the_paste_instead_of_ending(monkeypatch):
    sent, shown = [], []
    _token_endpoint(monkeypatch, sent)
    grant = loopback.run(PROVIDER, CLIENT_ID, CLIENT_PHRASE, timeout=0.2,
                         present=lambda url, port: shown.append((url, port)), read_paste=_paste_of(shown))
    assert grant.refresh_token == GRANT_STAND_IN


def test_nothing_pasted_ends_as_it_always_did():
    with pytest.raises(loopback.NoAnswer):
        loopback.run(PROVIDER, CLIENT_ID, CLIENT_PHRASE, timeout=0.2, present=lambda url, port: None,
                     read_paste=lambda: None)
    with pytest.raises(loopback.NoAnswer):  # and with no reader at all
        loopback.run(PROVIDER, CLIENT_ID, CLIENT_PHRASE, timeout=0.2, present=lambda url, port: None)


@pytest.mark.parametrize("change", [
    {"state": "another-run"}, {"error": "access_denied", "code": None}, {"code": None},
])
def test_a_pasted_address_that_is_not_this_sign_ins_answer_is_refused_without_echo(monkeypatch, change):
    sent, shown = [], []
    _token_endpoint(monkeypatch, sent)
    with pytest.raises(loopback.FlowError) as refused:
        loopback.run(PROVIDER, CLIENT_ID, CLIENT_PHRASE, timeout=5, paste_only=True,
                     present=lambda url, port: shown.append((url, port)), read_paste=_paste_of(shown, **change))
    assert CODE_STAND_IN not in str(refused.value) and sent == []  # nothing echoed, nothing sent


def test_an_address_on_another_host_is_refused():
    with pytest.raises(loopback.FlowError):
        loopback.run(PROVIDER, CLIENT_ID, CLIENT_PHRASE, timeout=5, paste_only=True, present=lambda url, port: None,
                     read_paste=lambda: "https://example.org/?code=x&state=y")


def test_the_consent_address_names_the_account():
    shown = []
    with pytest.raises(loopback.FlowError):
        loopback.run(PROVIDER, CLIENT_ID, CLIENT_PHRASE, timeout=5, paste_only=True, login_hint="owner@example.com",
                     present=lambda url, port: shown.append((url, port)), read_paste=lambda: None)
    assert dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(shown[0][0]).query))["login_hint"] == "owner@example.com"


# --- KR-12: one plain question first, and a stop after one failed sign-in -----------------------------------------

def _client_on_the_ring(tmp_path):
    doc = {"installed": {"client_id": CLIENT_ID, "client_secret": CLIENT_PHRASE}}
    path = _file(tmp_path, "client.json", json.dumps(doc))
    assert intake.main(["add", "cf-gads-oauth-client", "--from-file", str(path), "--grant", "my-agent"]) == 0


def _flow_that(monkeypatch, outcomes, calls):
    def fake(provider, client_id, client_secret, *, timeout, present, login_hint=None, paste_only=False,
             read_paste=None):
        calls.append({"login_hint": login_hint, "paste_only": paste_only, "paste": read_paste})
        outcome = outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome
    monkeypatch.setattr(intake.oauth_loopback, "run", fake)


def test_a_failed_sign_in_stops_the_next_until_a_diagnosis(home, file_backend, tmp_path, at_a_console, monkeypatch,
                                                           capsys):
    _client_on_the_ring(tmp_path)
    at_a_console([])
    calls = []
    _flow_that(monkeypatch, [loopback.NoAnswer(LATE), loopback.NoAnswer(LATE), loopback.Grant(refresh_token=GRANT_STAND_IN)],
               calls)
    assert intake.main(BASE) == 1  # the first sign-in does not finish
    err = capsys.readouterr().err
    assert len(calls) == 1 and "nothing was stored" in err and "Stop here" in err
    assert intake.main(BASE) == 1  # a second one never starts
    assert len(calls) == 1 and "--diagnosis" in capsys.readouterr().err
    assert intake.main(BASE + ["--diagnosis", "too short"]) == 1  # two words are not a diagnosis
    assert len(calls) == 1
    cause = "the browser was on another computer so the answer never arrived"
    assert intake.main(BASE + ["--diagnosis", cause]) == 1  # given one, it goes ahead (and fails again here)
    assert len(calls) == 2
    shown = capsys.readouterr()
    assert cause not in shown.out + shown.err  # the diagnosis is the assistant's work: never printed back
    assert cause not in (home / ".coreforged" / "keyring" / "oauth_attempts.json").read_text(encoding="utf-8")
    assert intake.main(BASE) == 1 and len(calls) == 2  # and it stops again
    assert intake.main(BASE + ["--diagnosis", cause]) == 0  # this one finishes
    assert len(calls) == 3
    out = capsys.readouterr().out
    assert "Sign-in finished" in out and GRANT_STAND_IN not in out  # a success line, with no secret in it
    assert intake._read_attempts() == {}  # a finished sign-in clears the stop


def test_which_account_is_asked_once_before_any_sign_in(home, file_backend, tmp_path, at_a_console, monkeypatch, capsys):
    _client_on_the_ring(tmp_path)
    shown = at_a_console(["owner@example.com"])
    calls = []
    _flow_that(monkeypatch, [loopback.Grant(refresh_token=GRANT_STAND_IN)], calls)
    assert intake.main(["oauth", "google-ads", "--grant", "my-agent"]) == 0
    assert shown == [intake.OAUTH_ASK_ACCOUNT_DRAFT]  # one question
    assert calls[0]["login_hint"] == "owner@example.com" and calls[0]["paste"] is not None
    assert "Signing in as owner@example.com" in capsys.readouterr().out


@pytest.mark.parametrize("answer", ["", "not an address"])
def test_no_account_means_no_sign_in(home, file_backend, tmp_path, at_a_console, monkeypatch, answer):
    _client_on_the_ring(tmp_path)
    at_a_console([answer])
    calls = []
    _flow_that(monkeypatch, [loopback.Grant(refresh_token=GRANT_STAND_IN)], calls)
    assert intake.main(["oauth", "google-ads", "--grant", "my-agent"]) == 1
    assert calls == []  # nothing was started, and no failure is on record
    assert intake._read_attempts() == {}


def test_the_paste_flag_goes_straight_to_the_pasted_address(home, file_backend, tmp_path, at_a_console, monkeypatch):
    _client_on_the_ring(tmp_path)
    at_a_console([])
    calls = []
    _flow_that(monkeypatch, [loopback.Grant(refresh_token=GRANT_STAND_IN)], calls)
    assert intake.main(BASE + ["--paste"]) == 0
    assert calls[0]["paste_only"] is True


# --- KR-10: the OAuth client from its ID and a hidden secret ------------------------------------------------------

def test_the_oauth_client_is_added_from_its_id_and_a_hidden_secret(home, file_backend, at_a_console, monkeypatch, capsys):
    at_a_console([])
    asked = []
    monkeypatch.setattr(intake, "_prompt_hidden", lambda name, declared, what=None: asked.append(what) or CLIENT_PHRASE)
    assert intake.main(["add", "cf-gads-oauth-client", "--client-id", CLIENT_ID, "--prompt-secret",
                        "--grant", "my-agent"]) == 0
    stored = json.loads(intake._load_store(intake._store_path()[0])["cf-gads-oauth-client"])
    assert stored["installed"]["client_id"] == CLIENT_ID
    assert stored["installed"]["client_secret"] == CLIENT_PHRASE
    shown = capsys.readouterr()
    assert CLIENT_PHRASE not in shown.out + shown.err and "secret" in asked[0]


@pytest.mark.parametrize("extra", [["--client-id", CLIENT_ID], ["--prompt-secret"]])
def test_the_client_id_and_the_hidden_secret_go_together(home, file_backend, at_a_console, extra, tmp_path):
    at_a_console([])
    args = ["add", "cf-gads-oauth-client", *extra, "--grant", "my-agent"]
    if "--prompt-secret" not in extra:
        args += ["--from-file", str(_file(tmp_path, "c.json", "{}"))]
    assert intake.main(args) == 1


def test_the_client_id_is_only_for_the_oauth_client(home, file_backend, at_a_console):
    at_a_console([])
    assert intake.main(["add", "some-other-key", "--client-id", CLIENT_ID, "--prompt-secret", "--grant", "my-agent"]) == 1


def test_the_paste_route_does_not_tell_the_person_to_finish_on_this_computer(capsys):
    intake._present_consent(True, True)("https://accounts.example/consent?x=1", 51234)
    out = capsys.readouterr().out
    assert "THIS computer" not in out and "Waiting for Google" not in out
    assert "another computer" in out and "Try another way" in out and "https://accounts.example/consent?x=1" in out
    intake._present_consent(True, False)("https://accounts.example/consent?x=1", 51234)
    out = capsys.readouterr().out
    assert "THIS computer" in out and "Try another way" in out  # the loopback route says where to finish, and the passkey hint


# --- a cancel at Google is not a failed sign-in; a timeout or Ctrl+C still stops the next try; the port must match ---

CANCEL = "Google answered 'access_denied' instead of a code"


def test_a_cancel_google_reports_sets_no_stop_and_says_how_to_start_again(home, file_backend, tmp_path, at_a_console,
                                                                          monkeypatch, capsys):
    _client_on_the_ring(tmp_path)
    at_a_console([])
    calls = []
    _flow_that(monkeypatch, [loopback.ConsentRefused(CANCEL, "access_denied"),
                             loopback.Grant(refresh_token=GRANT_STAND_IN)], calls)
    assert intake.main(BASE) == 1
    err = capsys.readouterr().err
    assert "nothing was stored" in err and "run the same command" in err and "Cancel" in err
    assert "Stop here" not in err and "--diagnosis" not in err  # a cancel is not a failed sign-in
    assert intake._read_attempts() == {}
    assert intake.main(BASE) == 0 and len(calls) == 2  # the next try needs no diagnosis


@pytest.mark.parametrize("outcome", [
    pytest.param(loopback.ConsentRefused("Google answered 'invalid_scope' instead of a code", "invalid_scope"),
                 id="another google error"),
    pytest.param(loopback.NoAnswer(LATE), id="a timeout"),
    pytest.param(KeyboardInterrupt(), id="ctrl+c"),
])
def test_a_timeout_ctrl_c_or_another_google_error_keeps_the_stop_and_says_why(
        home, file_backend, tmp_path, at_a_console, monkeypatch, capsys, outcome):
    _client_on_the_ring(tmp_path)
    at_a_console([])
    calls = []
    _flow_that(monkeypatch, [outcome, loopback.Grant(refresh_token=GRANT_STAND_IN)], calls)
    assert intake.main(BASE) == 1
    err = capsys.readouterr().err
    assert "stuck at Google's sign-in" in err and "--diagnosis" in err  # the reason is said plainly
    assert "google-ads" in intake._read_attempts()
    assert intake.main(BASE) == 1 and len(calls) == 1  # and the next try waits for a diagnosis


def test_a_cancel_after_a_diagnosed_retry_clears_the_earlier_stop(home, file_backend, tmp_path, at_a_console,
                                                                  monkeypatch):
    _client_on_the_ring(tmp_path)
    at_a_console([])
    calls = []
    _flow_that(monkeypatch, [loopback.NoAnswer(LATE), loopback.ConsentRefused(CANCEL, "access_denied"),
                             loopback.Grant(refresh_token=GRANT_STAND_IN)], calls)
    assert intake.main(BASE) == 1 and "google-ads" in intake._read_attempts()
    cause = "the browser was on another computer so the answer never arrived"
    assert intake.main(BASE + ["--diagnosis", cause]) == 1  # the retry reached Google's page, and the owner cancelled
    assert intake._read_attempts() == {}  # a sign-in that reached the consent page worked, so the stop is gone
    assert intake.main(BASE) == 0 and len(calls) == 3


@pytest.mark.parametrize("code,cancelled", [("access_denied", True), ("invalid_scope", False)])
def test_an_error_answer_on_the_pasted_route_is_a_refusal_that_knows_a_cancel(code, cancelled):
    shown = []
    with pytest.raises(loopback.ConsentRefused) as refused:
        loopback.run(PROVIDER, CLIENT_ID, CLIENT_PHRASE, timeout=5, paste_only=True,
                     present=lambda url, port: shown.append((url, port)),
                     read_paste=_paste_of(shown, error=code, code=None))
    assert refused.value.error == code and refused.value.owner_cancelled is cancelled


def test_an_error_answer_to_the_listener_is_a_refusal_that_knows_a_cancel():
    import http.client
    import threading

    def present(url, port):
        state = _consent_state(url)

        def knock():  # what the browser does when Google sends it back to this computer
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("GET", f"/?state={state}&error=access_denied")
                conn.getresponse().read()
                conn.close()
            except OSError:
                pass
        threading.Thread(target=knock, daemon=True).start()
    with pytest.raises(loopback.ConsentRefused) as refused:
        loopback.run(PROVIDER, CLIENT_ID, CLIENT_PHRASE, timeout=5, present=present)
    assert refused.value.owner_cancelled is True and refused.value.error == "access_denied"


def test_a_pasted_address_on_another_port_is_refused_and_the_right_one_lands(monkeypatch):
    sent, shown = [], []
    _token_endpoint(monkeypatch, sent)

    def at(port_text, host="127.0.0.1"):
        def read_paste():
            url, port = shown[0]
            return f"http://{host}{port_text(port)}/?state={_consent_state(url)}&code={CODE_STAND_IN}"
        return read_paste
    for other in (lambda p: f":{p + 1}", lambda p: ""):  # another port, and no port at all
        shown.clear()
        with pytest.raises(loopback.FlowError) as refused:
            loopback.run(PROVIDER, CLIENT_ID, CLIENT_PHRASE, timeout=5, paste_only=True,
                         present=lambda url, port: shown.append((url, port)), read_paste=at(other))
        assert "port" in str(refused.value) and CODE_STAND_IN not in str(refused.value)
    assert sent == []  # nothing was sent for either
    shown.clear()
    grant = loopback.run(PROVIDER, CLIENT_ID, CLIENT_PHRASE, timeout=5, paste_only=True,
                         present=lambda url, port: shown.append((url, port)),
                         read_paste=at(lambda p: f":{p}", "localhost"))
    assert grant.refresh_token == GRANT_STAND_IN  # the redirect's own port, on localhost, lands

from remove_console import a_person_at_the_terminal_for_remove  # noqa: E402,F401  (autouse: stands in for the person `keyring remove` asks)
