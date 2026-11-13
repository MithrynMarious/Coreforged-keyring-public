"""Short-value intake at a hidden prompt (KEYRING-220 S-70).

`coreforged-mcp keyring add NAME --prompt --grant CALLER` reads one value from a hidden
prompt in a terminal the person opened themselves, checks it against the name's declaration
when it has one (the Google Ads names in adapters/google_ads.py), binds a declared name to
its host, stores the value encrypted and writes a ledger line without it. The value never
reaches argv, stdout, stderr, the ledger or the manifest.

A test cannot own a real terminal, so the in-process tests stand in for two seams: the
terminal check (intake._stdin_is_terminal) and getpass.getpass. The refusals without a
terminal run the real check, in-process and in a child process with piped and NUL stdin.
Every test runs under a scratch HOME.
"""
import getpass
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import types
import warnings
from pathlib import Path

import pytest

from checkout_fixtures import child_env

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
PLUGIN = SRC / "coreforged_mcp" / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_intake as intake  # noqa: E402

TYPED = "typed-dummy-value-S70-7f3a"
CLIENT_SECRET = "GOCSPX-dummyCLIENTsecretS70x"
CLIENT_JSON = json.dumps({"installed": {
    "client_id": "123456789012-s70dummyclient.apps.googleusercontent.com",
    "client_secret": CLIENT_SECRET,
    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
    "token_uri": "https://oauth2.googleapis.com/token",
    "redirect_uris": ["http://localhost"],
}})


@pytest.fixture
def home(monkeypatch, tmp_path):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    for var in ("COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER", "KEYRING_SECRET_STORE"):
        monkeypatch.delenv(var, raising=False)
    return h


class Keyboard:
    """Stands in for the person at the terminal: getpass returns what they type."""

    def __init__(self):
        self.typed = []
        self.prompts = []

    def type(self, *values):
        self.typed.extend(values)

    def getpass(self, prompt="Password: ", stream=None):
        self.prompts.append(prompt)
        if not self.typed:
            raise AssertionError("getpass was called, but the test typed nothing")
        value = self.typed.pop(0)
        if isinstance(value, BaseException):
            raise value
        return value


@pytest.fixture
def keyboard(monkeypatch):
    kb = Keyboard()
    monkeypatch.setattr(intake, "_stdin_is_terminal", lambda: True)
    monkeypatch.setattr(getpass, "getpass", kb.getpass)
    return kb


def _ring(home):
    return home / ".coreforged" / "keyring"


def _plain_files(home) -> str:
    """Every file intake writes in the ring except the encrypted store."""
    ring = _ring(home)
    if not ring.exists():
        return ""
    return "".join(p.read_text(encoding="utf-8", errors="replace")
                   for p in ring.rglob("*") if p.is_file() and p.name != ".secrets.json")


def _store_text(home) -> str:
    p = _ring(home) / ".secrets.json"
    return p.read_text(encoding="utf-8") if p.exists() else ""


def _ledger(home) -> list[dict]:
    p = _ring(home) / "checkout_ledger.jsonl"
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def _manifest(home) -> dict:
    return json.loads((_ring(home) / "secret_manifest.json").read_text(encoding="utf-8"))["secrets"]


def _server():
    spec = importlib.util.spec_from_file_location("_kr_s70_srv", PLUGIN / "cfkr_server.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _add(name, *extra, grant="pmm"):
    return intake.main(["add", name, "--prompt", "--grant", grant, *extra])


# --- no terminal, no prompt -------------------------------------------------------------------

def test_prompt_refuses_without_a_terminal_and_never_prompts(home, monkeypatch, capsys):
    """The real terminal check, with stdin replaced by piped text."""
    def must_not_prompt(*a, **k):
        raise AssertionError("getpass must not run without a terminal")
    monkeypatch.setattr(getpass, "getpass", must_not_prompt)
    monkeypatch.setattr(sys, "stdin", io.StringIO(TYPED + "\n"))
    assert _add("k1") == 1
    err = capsys.readouterr().err
    assert "needs a person at a real terminal" in err
    assert not _ring(home).exists()


def _child_env(home):
    return child_env(home, drop=("KEYRING_SECRET_STORE", "COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER"))


@pytest.mark.parametrize("stdin_kind", ["piped", "null"])
def test_prompt_refuses_piped_and_null_stdin_in_a_child_process(home, stdin_kind):
    """intake.py run as a script: piped input and NUL are refused. On Windows os.isatty is
    true for NUL, so this also proves the console check behind it."""
    kwargs = ({"input": TYPED + "\n"} if stdin_kind == "piped" else {"stdin": subprocess.DEVNULL})
    proc = subprocess.run([sys.executable, str(PLUGIN / "cfkr_intake.py"), "add", "k1", "--prompt",
                           "--grant", "pmm"], capture_output=True, text=True, env=_child_env(home),
                          timeout=120, **kwargs)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "needs a person at a real terminal" in proc.stderr
    assert TYPED not in proc.stdout + proc.stderr
    assert not (_ring(home) / ".secrets.json").exists()


@pytest.mark.parametrize("stdin_kind", ["piped", "null"])
def test_the_gateway_entrypoint_refuses_without_a_terminal_too(home, stdin_kind):
    """`coreforged-mcp keyring add ... --prompt` from this worktree's src, in a child process."""
    code = ("import sys; sys.path.insert(0, sys.argv[1]); sys.argv = ['coreforged-mcp'] + sys.argv[2:]; "
            "from coreforged_mcp.cfmcp_cli import main; main()")
    kwargs = ({"input": TYPED + "\n"} if stdin_kind == "piped" else {"stdin": subprocess.DEVNULL})
    proc = subprocess.run([sys.executable, "-c", code, str(SRC), "--quiet", "keyring", "add",
                           "cf-gads-customer-id", "--prompt", "--grant", "pmm"],
                          capture_output=True, text=True, env=_child_env(home), timeout=120, **kwargs)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "needs a person at a real terminal" in proc.stderr
    assert TYPED not in proc.stdout + proc.stderr
    assert not (_ring(home) / ".secrets.json").exists()


@pytest.mark.skipif(os.name != "nt", reason="the console check runs only on Windows")
def test_the_windows_console_check_is_false_for_nul_even_though_isatty_is_true(tmp_path):
    with open(os.devnull, "rb") as nul:
        assert os.isatty(nul.fileno()) is True  # why the console check exists
        assert intake._windows_console_input(nul.fileno()) is False
    r, w = os.pipe()
    try:
        assert intake._windows_console_input(r) is False
    finally:
        os.close(r)
        os.close(w)


class _Stdin:
    def __init__(self, fd=0):
        self._fd = fd

    def fileno(self):
        return self._fd


@pytest.mark.parametrize("case,expected", [
    ("the terminal", True),
    ("no stdin", False),
    ("a replaced stdin", False),
    ("not a tty", False),
    ("no fileno", False),
    ("windows, not a console", False),
    ("windows console", True),
])
def test_each_condition_of_the_terminal_check(monkeypatch, case, expected):
    """Every condition decides on its own: each case differs from 'the terminal' in one way."""
    real = _Stdin()
    stdin, isatty, windows, console = real, True, False, False
    if case == "no stdin":
        stdin = None
    elif case == "a replaced stdin":
        stdin = _Stdin()
    elif case == "not a tty":
        isatty = False
    elif case == "no fileno":
        stdin = real = io.StringIO("")
    elif case == "windows, not a console":
        windows = True
    elif case == "windows console":
        windows, console = True, True
    monkeypatch.setattr(sys, "__stdin__", real)
    monkeypatch.setattr(sys, "stdin", stdin)
    monkeypatch.setattr(intake, "_isatty", lambda fd: isatty)
    monkeypatch.setattr(intake, "_IS_WINDOWS", windows)
    monkeypatch.setattr(intake, "_windows_console_input", lambda fd: console)
    assert intake._stdin_is_terminal() is expected


def test_cmd_add_takes_the_value_one_way_when_called_directly(home, tmp_path):
    f = tmp_path / "v.txt"
    f.write_text("x" * 20, encoding="utf-8")
    base = dict(name="k1", grant="pmm", service=None, description=None, replace=False)
    for source in ({"from_file": str(f), "prompt": True}, {"from_file": None, "prompt": False}):
        with pytest.raises(intake.IntakeError, match="one way"):
            intake.cmd_add(types.SimpleNamespace(**base, **source))
    assert not _ring(home).exists()


def test_prompt_and_from_file_are_one_or_the_other(home, tmp_path):
    f = tmp_path / "v.txt"
    f.write_text("x" * 20, encoding="utf-8")
    with pytest.raises(SystemExit) as both:
        intake.main(["add", "k1", "--prompt", "--from-file", str(f), "--grant", "pmm"])
    assert both.value.code == 2
    with pytest.raises(SystemExit) as neither:
        intake.main(["add", "k1", "--grant", "pmm"])
    assert neither.value.code == 2
    assert not _ring(home).exists()


# --- the prompt stores, receipts and ledgers, and never echoes -----------------------------

def test_a_prompted_value_is_stored_encrypted_with_a_receipt_and_a_ledger_line(home, keyboard, capsys):
    keyboard.type(TYPED)
    assert _add("k1") == 0
    out = capsys.readouterr()
    assert TYPED not in out.out + out.err
    assert "added 'k1' in the KeyRing store (encrypted):" in out.out
    assert "granted 'k1' to 'pmm'" in out.out
    assert "delete the source file" not in out.out
    assert keyboard.prompts and TYPED not in "".join(keyboard.prompts)
    assert TYPED not in _plain_files(home) and TYPED not in _store_text(home)
    [line] = _ledger(home)
    assert {k: line[k] for k in ("status", "agent", "secret", "via", "grant")} == {
        "status": "added", "agent": "intake", "secret": "k1", "via": "prompt", "grant": "pmm"}
    assert _server()._get_secret("k1") == TYPED


def test_replace_needs_the_flag_and_is_refused_before_anyone_types(home, keyboard, capsys, monkeypatch):
    monkeypatch.setattr(intake, "_gate_a_replace", lambda *a, **k: None)  # a person at a terminal types the key's name
    monkeypatch.setattr(intake, "_ask_typed", lambda *a, **k: None)  # and the typed answer the other commands ask for
    keyboard.type(TYPED)
    assert _add("k1") == 0
    capsys.readouterr()
    assert _add("k1") == 1  # nothing typed: the refusal must come before the prompt
    assert "--replace" in capsys.readouterr().err
    keyboard.type("second-dummy-value-S70")
    assert _add("k1", "--replace") == 0
    assert "replaced 'k1'" in capsys.readouterr().out
    assert [e["status"] for e in _ledger(home)] == ["added", "replaced"]
    assert _server()._get_secret("k1") == "second-dummy-value-S70"


def test_a_getpass_warning_is_an_error_and_nothing_is_stored(home, monkeypatch, capsys):
    """getpass warns, then reads with echo on, when it cannot hide input. That must refuse."""
    monkeypatch.setattr(intake, "_stdin_is_terminal", lambda: True)

    def echoing_getpass(prompt="Password: ", stream=None):
        warnings.warn("Can not control echo on the terminal.", getpass.GetPassWarning, stacklevel=2)
        return TYPED

    monkeypatch.setattr(getpass, "getpass", echoing_getpass)
    assert _add("k1") == 1
    err = capsys.readouterr().err
    assert "cannot hide what you type" in err
    assert not (_ring(home) / ".secrets.json").exists()
    assert _ledger(home) == []


@pytest.mark.parametrize("interrupt", [EOFError(), KeyboardInterrupt()], ids=["eof", "ctrl-c"])
def test_cancelling_at_the_prompt_stores_nothing(home, keyboard, interrupt, capsys):
    keyboard.type(interrupt)
    assert _add("k1") == 1
    assert "cancelled" in capsys.readouterr().err
    assert not (_ring(home) / ".secrets.json").exists()


@pytest.mark.parametrize("typed", ["", "   ", "bad\x1avalue-with-ctrl-z", "tab\there"],
                         ids=["empty", "blank", "ctrl-z", "tab"])
def test_an_undeclared_prompted_value_is_one_line_of_text(home, keyboard, typed, capsys):
    keyboard.type(typed)
    assert _add("k1") == 1
    err = capsys.readouterr().err
    assert typed.strip() == "" or typed not in err
    assert not (_ring(home) / ".secrets.json").exists()


def test_a_ledger_that_cannot_be_opened_stops_the_intake(home, keyboard, capsys):
    (_ring(home) / "checkout_ledger.jsonl").mkdir(parents=True)  # a directory, not a file
    keyboard.type(TYPED)
    assert _add("k1") == 1
    assert "checkout ledger" in capsys.readouterr().err
    assert not (_ring(home) / ".secrets.json").exists()


# --- declared names: checked, normalised, bound ----------------------------------------------

@pytest.mark.parametrize("typed,stored", [
    ("123-456-7890", "1234567890"),
    ("123 456 7890", "1234567890"),
    (" 1234567890 ", "1234567890"),
    ("123\u2013456\u20137890", "1234567890"),
])
@pytest.mark.parametrize("name", ["cf-gads-customer-id", "cf-gads-login-customer-id"])
def test_customer_ids_are_stored_as_ten_digits(home, keyboard, name, typed, stored):
    keyboard.type(typed)
    assert _add(name) == 0
    assert _server()._get_secret(name) == stored


@pytest.mark.parametrize("typed", ["12345", "987-654-321", "12345678901", "123-456-789a",
                                   "\uff11\uff12\uff13\uff14\uff15\uff16\uff17\uff18\uff19\uff10",
                                   "123.456.7890"])
def test_a_bad_customer_id_is_refused_saying_what_was_expected(home, keyboard, typed, capsys):
    keyboard.type(typed)
    assert _add("cf-gads-customer-id") == 1
    err = capsys.readouterr().err
    assert "10-digit Google Ads customer ID" in err and "Nothing was stored" in err
    assert typed not in err and typed.replace("-", "") not in err
    assert not (_ring(home) / ".secrets.json").exists()


RETIRED_REASON = "Google retired Google Ads developer tokens on 2026-09-09"


@pytest.mark.parametrize("name", ["cf-gads-developer-token", "CF-GADS-Developer-Token"])
def test_the_developer_token_is_retired_and_refused_with_the_reason(home, keyboard, tmp_path, name, capsys):
    """Nothing is typed: the refusal comes before any prompt (the keyboard would fail the test)."""
    assert _add(name) == 1
    err = capsys.readouterr().err
    assert RETIRED_REASON in err and "does not store it" in err
    f = tmp_path / "token.txt"
    f.write_text("AbCdEfGhIjKlMnOpQrStUv", encoding="utf-8")
    assert intake.main(["add", name, "--from-file", str(f), "--grant", "pmm"]) == 1
    assert RETIRED_REASON in capsys.readouterr().err
    assert not _ring(home).exists()
    assert "cf-gads-developer-token" not in intake._google_ads().DECLARED


def test_coreforged_mcp_keyring_add_refuses_the_developer_token(home, keyboard, monkeypatch, capsys):
    spec = importlib.util.spec_from_file_location("_s70_cli_retired", SRC / "coreforged_mcp" / "cfmcp_cli.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    welcome = types.ModuleType("coreforged_mcp.cfmcp_welcome")
    welcome.show_welcome = lambda quiet=False: False
    monkeypatch.setitem(sys.modules, "coreforged_mcp.cfmcp_welcome", welcome)
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "--quiet", "keyring", "add",
                                      "cf-gads-developer-token", "--prompt", "--grant", "pmm"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 1
    assert RETIRED_REASON in capsys.readouterr().err
    assert not _ring(home).exists()


def test_the_oauth_client_must_be_a_desktop_client(home, keyboard, capsys):
    web = json.dumps({"web": {"client_id": "1-x.apps.googleusercontent.com", "client_secret": CLIENT_SECRET}})
    no_secret = json.dumps({"installed": {"client_id": "1-x.apps.googleusercontent.com"}})
    wrong_id = json.dumps({"installed": {"client_id": "not-a-google-client", "client_secret": CLIENT_SECRET}})
    service_account = json.dumps({"type": "service_account", "private_key": "-----BEGIN PRIVATE KEY-----x"})
    cases = [(web, "needs a Desktop app client"), ("{not json", "Desktop app OAuth client's JSON"),
             (no_secret, "Desktop app OAuth client's JSON"), (wrong_id, ".apps.googleusercontent.com"),
             (service_account, "Desktop app OAuth client's JSON")]
    for typed, expected in cases:
        keyboard.type(typed)
        assert _add("cf-gads-oauth-client") == 1
        err = capsys.readouterr().err
        assert expected in err
        assert CLIENT_SECRET not in err and typed not in err
    assert not (_ring(home) / ".secrets.json").exists()
    keyboard.type(CLIENT_JSON)
    assert _add("cf-gads-oauth-client") == 0
    stored = json.loads(_server()._get_secret("cf-gads-oauth-client"))
    assert stored["installed"]["client_secret"] == CLIENT_SECRET
    assert CLIENT_SECRET not in _plain_files(home) + "".join(capsys.readouterr())


def test_each_declared_name_is_bound_to_its_host_by_declaration(home, keyboard, tmp_path):
    ring = _ring(home)
    ring.mkdir(parents=True)
    # A stale entry that says otherwise: the declaration wins, and custom is dropped.
    (ring / "secret_manifest.json").write_text(json.dumps({"secrets": {
        "cf-gads-login-customer-id": {"service": "other", "hosts": ["evil.example"], "custom": True}}}),
        encoding="utf-8")
    expected = {
        "cf-gads-login-customer-id": ("google-ads", ["googleads.googleapis.com"], "111-222-3333"),
        "cf-gads-customer-id": ("google-ads", ["googleads.googleapis.com"], "444-555-6666"),
        "cf-gads-oauth-client": ("google-oauth", ["oauth2.googleapis.com"], CLIENT_JSON),
    }
    for name, (_service, _hosts, typed) in expected.items():
        keyboard.type(typed)
        assert _add(name) == 0, name
    manifest = _manifest(home)
    for name, (service, hosts, _typed) in expected.items():
        assert manifest[name]["service"] == service, name
        assert manifest[name]["hosts"] == hosts, name
        assert "custom" not in manifest[name], name
    srv = _server()
    assert srv._host_binding("cf-gads-customer-id") == ["googleads.googleapis.com"]
    assert srv._host_binding("cf-gads-oauth-client") == ["oauth2.googleapis.com"]


def test_a_declared_name_never_travels_the_generic_path_or_another_host(home, keyboard, monkeypatch):
    for name, typed in (("cf-gads-customer-id", "123-456-7890"), ("cf-gads-oauth-client", CLIENT_JSON)):
        keyboard.type(typed)
        assert _add(name) == 0
    monkeypatch.setenv("COREFORGED_CALLER", "pmm")
    srv = _server()
    sent = []
    monkeypatch.setattr(srv, "safe_urlopen", lambda req, timeout=30: sent.append(req.full_url))
    generic = srv.keyring_authenticated_request(
        service="google-ads", secret_name="cf-gads-customer-id",
        params={"base_url": "https://googleads.googleapis.com"})
    assert "not marked custom" in generic["error"]
    known = srv.keyring_authenticated_request(service="ga4", secret_name="cf-gads-oauth-client")
    assert "excludes" in known["error"]
    assert sent == []


def test_the_refresh_token_is_never_typed_or_read_from_a_file(home, keyboard, tmp_path, capsys):
    assert _add("cf-gads-refresh-token") == 1  # refused before the prompt: nothing was typed
    assert "written only by `coreforged-mcp keyring oauth`" in capsys.readouterr().err
    f = tmp_path / "token.txt"
    f.write_text("1//dummy-refresh-token-from-a-file", encoding="utf-8")
    assert intake.main(["add", "cf-gads-refresh-token", "--from-file", str(f), "--grant", "pmm"]) == 1
    assert "written only by" in capsys.readouterr().err
    assert not (_ring(home) / ".secrets.json").exists()


@pytest.mark.parametrize("name", ["CF-GADS-REFRESH-TOKEN", "Cf-Gads-Customer-Id"])
def test_a_name_differing_from_a_declared_one_only_in_case_is_refused(home, keyboard, name, capsys):
    assert _add(name) == 1
    assert "only in case" in capsys.readouterr().err
    assert not _ring(home).exists()


def test_service_cannot_relabel_a_declared_name(home, keyboard, capsys):
    assert _add("cf-gads-customer-id", "--service", "stripe") == 1
    assert "declared with service 'google-ads'" in capsys.readouterr().err
    keyboard.type("123-456-7890")
    assert _add("cf-gads-customer-id", "--service", "google-ads") == 0


def test_from_file_runs_the_declared_check_too(home, tmp_path, capsys):
    bad = tmp_path / "bad.txt"
    bad.write_text("123-456-789\n", encoding="utf-8")
    assert intake.main(["add", "cf-gads-customer-id", "--from-file", str(bad), "--grant", "pmm"]) == 1
    assert "10-digit" in capsys.readouterr().err
    good = tmp_path / "good.txt"
    good.write_text("123-456-7890\n", encoding="utf-8")
    assert intake.main(["add", "cf-gads-customer-id", "--from-file", str(good), "--grant", "pmm"]) == 0
    out = capsys.readouterr().out
    assert "bound to googleads.googleapis.com" in out and "Then delete the source file" in out
    assert _server()._get_secret("cf-gads-customer-id") == "1234567890"
    assert _ledger(home)[-1]["via"] == "file"


def test_from_file_intake_of_any_name_now_writes_a_ledger_line(home, tmp_path):
    f = tmp_path / "v.txt"
    f.write_text("file-dummy-value-S70\n", encoding="utf-8")
    assert intake.main(["add", "k-file", "--from-file", str(f), "--grant", "ops"]) == 0
    [line] = _ledger(home)
    assert line["status"] == "added" and line["via"] == "file" and line["secret"] == "k-file"
    assert "file-dummy-value-S70" not in json.dumps(line)


# --- through the gateway entrypoint ---------------------------------------------------------

def test_coreforged_mcp_keyring_add_prompt_delegates_to_intake(home, keyboard, monkeypatch, capsys):
    spec = importlib.util.spec_from_file_location("_s70_cli", SRC / "coreforged_mcp" / "cfmcp_cli.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    welcome = types.ModuleType("coreforged_mcp.cfmcp_welcome")
    welcome.show_welcome = lambda quiet=False: False
    monkeypatch.setitem(sys.modules, "coreforged_mcp.cfmcp_welcome", welcome)
    keyboard.type("987-654-3210")
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "--quiet", "keyring", "add",
                                      "cf-gads-customer-id", "--prompt", "--grant", "pmm"])
    cli.main()
    out = capsys.readouterr().out
    shown = re.sub(r"\S*pytest-\d+\S*", "<temp>", out)  # the test's own temp-folder path, whose number can hold 987
    assert "added 'cf-gads-customer-id'" in out and "987" not in shown
    assert _server()._get_secret("cf-gads-customer-id") == "9876543210"
