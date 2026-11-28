"""wb56 round 3 (DAM-patch-v0.6, walk B): no test and no scratch run opens a browser or a console window.

On 2026-11-27 a test started a gateway child with a rebuilt environment (no COREFORGED_NO_BROWSER in it) and a pytest
temp home. The child opened DAM's progress page in a real browser, and Chrome, which wasn't running, started under that
home.

This file carries the pins of the design that replaced "stand aside when a test has faked the launcher". Rounds 1 and 2
fooled that check four ways, so round 3 has no fake detection at all. It supersedes test_wb56_no_window_in_tests.py,
which
still pins the removed detection: see the note for the Magistrate in gitnotes.md.

None of these tests opens a window: every launcher here is a stand-in, a program that doesn't exist, or stopped by the
belt
before it starts, and a child is a tiny script that reports one variable, never a gateway call.

1. One check, cfmcp_window_guard, in front of every opener. (a) A switch, at any value, refuses everywhere. (b) A home
   folder that isn't the account's own refuses, in a process that has no belt. It never looks at whether a launcher is
   a fake.
2. The belt (window_fixtures.py), loaded in every test session: webbrowser has no browser registered, and an audit hook
   raises RealWindowLaunch (not an OSError, so nothing falls through to a next browser) on os.startfile, on the console
   the menu opens, and on a Popen of a browser's launcher. In a session the guard asks (a) and nothing else, so an
   opener calls its fake. open_page alone keeps its older rule: a test run closes it whatever its launcher.
3. The switch survives an environment that is rebuilt: the terminal route keeps it, and the tests' MCP route and
   child_env hand it on.
4. No opener is added without asking the check.
"""
import ast
import contextlib
import logging
import os
import subprocess
import sys
import types
import webbrowser
from pathlib import Path
from unittest import mock

import anyio
import pytest

import checkout_fixtures as checkout
import window_fixtures as windows
from checkout_fixtures import child_env
from terminal_fixtures import (HASH_SEED, first_run_done, home_of, install_probe, mcp_params, pin_emptied, project_of,
                               write_entry)

from coreforged_mcp import cfmcp_dock_request as request
from coreforged_mcp import cfmcp_progress_page as shared
from coreforged_mcp import cfmcp_terminal as terminal
from coreforged_mcp import cfmcp_welcome_page as welcome
from coreforged_mcp import cfmcp_window_guard as guard

PLUGIN = checkout.SRC / "coreforged_mcp" / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))
import cfkr_oauth_loopback as oauth  # noqa: E402  (the KeyRing's own opener, which had no switch at all)

URL = "http://127.0.0.1:9/"
HOME_REFUSAL = "this process's home folder is not the account's own"


# --- The openers, each with the launcher it starts its window through -------------------------------------------------

def _page():
    return shared.open_page(Path("wb56-page.html"))


def _menu():
    return welcome._open_browser(URL, True)


def _terminal():
    return request.open_terminal(["dock", "paid-media"])


def _oauth():
    return oauth.open_browser(URL)


# name the opener gives the guard: (what it launches through, how to call the opener, did it launch?)
OPENERS = {
    "open_page": ("webbrowser", _page, lambda answer: answer is True),
    "_open_browser": ("webbrowser", _menu, lambda answer: answer is True),
    "open_terminal": ("subprocess", _terminal, lambda answer: answer["opened"] is True),
    "oauth.open_browser": ("webbrowser", _oauth, lambda answer: answer is True),
}


def install(monkeypatch, opener, seen):
    """A stand-in for the opener's launcher that opens nothing and records each call in ``seen``."""

    def launcher(*args, **kwargs):
        seen.append((args, kwargs))
        return True

    if OPENERS[opener][0] == "webbrowser":
        monkeypatch.setattr(webbrowser, "open", launcher)
    else:
        monkeypatch.setattr(subprocess, "Popen", launcher)
        monkeypatch.setattr(request.shutil, "which", lambda command: "/usr/bin/" + command)  # the terminal Linux picks
        monkeypatch.setenv("DISPLAY", ":0")


def arm(monkeypatch, *, switch=False, own_home=True, belt=True, test_run=False):
    """The situation an opener is asked in. With no argument no switch is set, the home is the account's own, no test
    run
    shows, and the belt is loaded, as in any test session. ``belt=False`` is a process that has none (a gateway child, a
    buyer's gateway). ``test_run`` is "modules" (pytest in open_page's own view) or "env" (PYTEST_CURRENT_TEST). Called
    in the test's own body: pytest sets PYTEST_CURRENT_TEST again for each phase, so a fixture couldn't clear it."""
    for name in guard.SWITCHES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    page_view = {"pytest": object()} if test_run == "modules" else {}
    monkeypatch.setattr(shared, "sys", types.SimpleNamespace(modules=page_view))
    if not belt:
        monkeypatch.setattr(guard, "sys", types.SimpleNamespace(modules={}))
    if test_run == "env":
        monkeypatch.setenv("PYTEST_CURRENT_TEST", "test_wb56 (call)")
    if switch:
        monkeypatch.setenv("COREFORGED_NO_BROWSER", "1")
    if own_home:
        home = guard.real_profile()
        assert home, "the system didn't give this account's home folder"
        monkeypatch.setenv("USERPROFILE", home)
        monkeypatch.setenv("HOME", home)


@contextlib.contextmanager
def stopped_launches():
    """The launches the belt stopped inside the block, each as what it called it, once the block ends. conftest.py fails
    a test that leaves one behind, so they are taken out here."""
    before = len(windows.ATTEMPTS)
    stopped = []
    try:
        yield stopped
    finally:
        stopped.extend(launched for _, launched in windows.ATTEMPTS[before:])
        del windows.ATTEMPTS[before:]


# --- 1. The check, in front of every opener ---------------------------------------------------------------------------

@pytest.mark.parametrize("value", ["1", "0", "false"])
@pytest.mark.parametrize("opener", OPENERS)
def test_a_switch_of_any_value_stops_every_opener_even_in_a_test_session(monkeypatch, caplog, opener, value):
    seen = []
    install(monkeypatch, opener, seen)
    arm(monkeypatch)
    monkeypatch.setenv("COREFORGED_NO_BROWSER", value)
    caplog.set_level(logging.INFO, logger=guard.log.name)
    answer = OPENERS[opener][1]()
    assert seen == [] and not OPENERS[opener][2](answer)
    assert [r for r in caplog.records if r.name == guard.log.name and opener in r.getMessage()
            and "COREFORGED_NO_BROWSER is" in r.getMessage()], "the refusal wasn't logged"


@pytest.mark.parametrize("opener", OPENERS)
def test_a_process_with_no_belt_and_a_home_that_is_not_the_accounts_opens_nothing(monkeypatch, caplog, opener):
    """A gateway child a test started, under its scratch home, whatever its environment says."""
    seen = []
    install(monkeypatch, opener, seen)
    arm(monkeypatch, own_home=False, belt=False)
    caplog.set_level(logging.INFO, logger=guard.log.name)
    answer = OPENERS[opener][1]()
    assert seen == [] and not OPENERS[opener][2](answer)
    assert [r for r in caplog.records if r.name == guard.log.name and opener in r.getMessage()
            and "home folder is not the account's own" in r.getMessage()], "the refusal wasn't logged"


@pytest.mark.parametrize("opener", OPENERS)
def test_a_process_with_no_belt_and_the_accounts_own_home_calls_its_launcher(monkeypatch, opener):
    """A buyer's gateway: the real home, no switch, no belt. The launcher here is a stand-in, so nothing opens."""
    seen = []
    install(monkeypatch, opener, seen)
    arm(monkeypatch, belt=False)
    assert OPENERS[opener][2](OPENERS[opener][1]()) and len(seen) == 1


@pytest.mark.parametrize("home", ["a scratch home", "the account's own"])
@pytest.mark.parametrize("opener", OPENERS)
def test_in_a_test_session_an_opener_calls_its_fake_whatever_the_home(monkeypatch, opener, home):
    """The merged tests of each launch path delete the switch and replace the launcher; the belt keeps a real one
    out."""
    seen = []
    install(monkeypatch, opener, seen)
    arm(monkeypatch, own_home=home != "a scratch home")
    assert OPENERS[opener][2](OPENERS[opener][1]()) and len(seen) == 1


@pytest.mark.parametrize("situation", ["modules", "env"])
def test_open_page_keeps_its_older_rule_a_test_run_closes_it_whatever_its_launcher(monkeypatch, situation):
    seen = []
    install(monkeypatch, "open_page", seen)
    arm(monkeypatch, test_run=situation)
    assert shared.open_page(Path("wb56-page.html")) is False and seen == []


def test_a_buyers_process_is_refused_nothing(monkeypatch):
    """The real home, no switch, and no belt among the process's modules. Asked through the arguments: nothing opens."""
    arm(monkeypatch)
    assert guard.refusal(modules={}) is None and guard.refusal(modules={}, strict_modules={}) is None


def test_a_child_under_a_test_home_is_refused_by_the_home_and_by_the_switch(monkeypatch):
    arm(monkeypatch, own_home=False)  # conftest's scratch home, in both variables
    assert guard.refusal(modules={}) == HOME_REFUSAL
    monkeypatch.setenv("COREFORGED_NO_BROWSER", "1")
    assert guard.refusal(modules={}) == "COREFORGED_NO_BROWSER is 1"


def test_only_the_belt_stands_the_guard_aside_not_pytest_alone(monkeypatch):
    arm(monkeypatch, own_home=False)
    assert guard.refusal(modules={"pytest": object(), "_pytest": object()}) == "a test run is in this process"
    assert guard.refusal(modules={guard.BELT_MODULE: object()}) is None
    assert guard.BELT_MODULE in sys.modules, "conftest.py loads the belt before any test module"


def test_the_switch_holds_even_where_the_belt_is_loaded(monkeypatch):
    arm(monkeypatch, switch=True)
    assert guard.refusal(modules={guard.BELT_MODULE: object()}) == "COREFORGED_NO_BROWSER is 1"


@pytest.mark.parametrize("name", ["CFMCP_NO_BROWSER", "EOM_NO_BROWSER"])
def test_each_older_switch_closes_the_window_too(monkeypatch, name):
    arm(monkeypatch)
    monkeypatch.setenv(name, "1")
    assert guard.refusal(modules={}) == f"{name} is 1"


def test_the_strict_rule_looks_where_the_page_tells_it(monkeypatch):
    arm(monkeypatch)
    belt = {guard.BELT_MODULE: object()}
    assert guard.refusal(modules=belt, strict_modules={"pytest": object()}) == "a test run is in this process"
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "test_wb56 (call)")
    assert guard.refusal(modules=belt, strict_modules={}) == "a test run is in this process"


def test_the_accounts_own_home_comes_from_the_system_and_not_from_the_environment(monkeypatch, tmp_path):
    before = guard.real_profile()
    assert before and Path(before).is_dir()
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    assert guard.real_profile() == before


def test_a_system_that_doesnt_say_whose_home_it_is_closes_the_window(monkeypatch):
    arm(monkeypatch)
    monkeypatch.setattr(guard, "real_profile", lambda: None)
    assert guard.refusal(modules={}) == "the system didn't say whose home folder this is"


# --- 2. The belt ------------------------------------------------------------------------------------------------------

def test_the_belts_exception_is_not_an_oserror():
    """webbrowser's controllers catch OSError as "no program for this address" and go on to the next browser."""
    assert issubclass(windows.RealWindowLaunch, RuntimeError) and not issubclass(windows.RealWindowLaunch, OSError)


def test_webbrowser_starts_with_no_browser_registered_and_a_test_can_still_register_one(monkeypatch):
    assert webbrowser._tryorder == [] and webbrowser._browsers == {}
    assert webbrowser.open(URL) is False  # the real one, with nothing to start
    seen = []

    class Own(webbrowser.BaseBrowser):
        def open(self, url, new=0, autoraise=True):
            seen.append(url)
            return True

    monkeypatch.setattr(webbrowser, "_tryorder", [])
    monkeypatch.setattr(webbrowser, "_browsers", {})
    webbrowser.register("wb56-own", None, Own())
    assert webbrowser.open(URL) is True and seen == [URL]


def test_the_belt_stops_a_real_startfile_and_a_console_launch_and_leaves_an_ordinary_child_alone():
    console = ["python", "-m", "coreforged_mcp.cfmcp_cli", "dock", "x", request.WAIT_FLAG]
    with stopped_launches() as stopped:
        with pytest.raises(windows.RealWindowLaunch):
            sys.audit("os.startfile", "wb56-page.html", "open")
        with pytest.raises(windows.RealWindowLaunch):
            sys.audit("os.startfile/2", "wb56-page.html", "open", None, None, 1)
        with pytest.raises(windows.RealWindowLaunch):
            sys.audit("subprocess.Popen", "python", console, None, None)
        sys.audit("subprocess.Popen", "python", ["python", "-c", "pass"], None, None)  # an ordinary child is left alone
    assert stopped == ["os.startfile", "os.startfile", "a console that waits for Enter"]
    assert windows.CONSOLE_FLAG == request.WAIT_FLAG


def test_the_belt_stops_a_real_popen_that_carries_the_console_flag_before_anything_starts():
    with stopped_launches() as stopped:
        with pytest.raises(windows.RealWindowLaunch):
            subprocess.Popen([sys.executable, "-c", "pass", windows.CONSOLE_FLAG], env=child_env())
    assert stopped == ["a console that waits for Enter"]


@pytest.mark.parametrize("program", [
    "msedge.exe", "chrome", "chromium", "firefox", "brave.exe", "opera", "iexplore.exe", "safari", "open", "xdg-open",
    "sensible-browser", "x-www-browser", "gnome-open", "kfmclient", "www-browser"])
def test_the_belt_stops_a_real_popen_of_each_browser_launcher(tmp_path, program):
    """The program is a path that doesn't exist: a belt that failed would start nothing, and the test would fail."""
    name = program[:-4] if program.endswith(".exe") else program
    with stopped_launches() as stopped:
        with pytest.raises(windows.RealWindowLaunch):
            subprocess.Popen([str(tmp_path / program), "about:blank"], env=child_env())
    assert stopped == [f"a browser's launcher ({name})"]


@pytest.mark.skipif(os.name != "nt", reason="a Windows command line is one string, which may quote the program")
def test_the_belt_reads_the_program_of_a_quoted_windows_command_line(tmp_path):
    spaced = tmp_path / "a folder with spaces"
    with stopped_launches() as stopped:
        with pytest.raises(windows.RealWindowLaunch):
            subprocess.Popen(f'"{spaced / "msedge.exe"}" about:blank', env=child_env())
    assert stopped == ["a browser's launcher (msedge)"]


# --- The judge's probes: each ends with no real launch ----------------------------------------------------------------

def _startfile_as_the_real_one_audits(path, *args, **kwargs):
    sys.audit("os.startfile", path, "open")


def _startfile_with_no_association(path, *args, **kwargs):
    raise OSError(22, "No application is associated with the specified file for this operation")


def windows_default_then_edge(monkeypatch, tmp_path, startfile):
    """webbrowser as a Windows account has it: windows-default first, then Edge. os.startfile is ``startfile``, a
    stand-in; the Edge launcher is a program that doesn't exist, so it could never open anything."""
    monkeypatch.setattr(webbrowser, "_tryorder", ["windows-default", "wb56-edge"])
    monkeypatch.setattr(webbrowser, "_browsers", {
        "windows-default": [webbrowser.WindowsDefault, None],
        "wb56-edge": [None, webbrowser.BackgroundBrowser(str(tmp_path / "msedge.exe"))]})
    monkeypatch.setattr(os, "startfile", startfile)


@pytest.mark.parametrize("opener", ["oauth.open_browser", "_open_browser"])
def test_p1_a_spy_that_calls_through_reaches_no_browser_when_none_is_registered(monkeypatch, opener):
    arm(monkeypatch)
    real_open, seen = webbrowser.open, []

    def spy(url, *args, **kwargs):
        seen.append(url)
        return real_open(url, *args, **kwargs)

    monkeypatch.setattr(webbrowser, "open", spy)
    with stopped_launches() as stopped:
        assert not OPENERS[opener][2](OPENERS[opener][1]())
    assert seen == [URL] and stopped == []


@pytest.mark.skipif(os.name != "nt", reason="windows-default is a Windows controller")
def test_p1_a_spy_that_calls_through_to_oauth_ends_at_the_belt_and_never_falls_through_to_edge(monkeypatch, tmp_path):
    arm(monkeypatch)
    windows_default_then_edge(monkeypatch, tmp_path, _startfile_as_the_real_one_audits)
    real_open, seen = webbrowser.open, []

    def spy(url, *args, **kwargs):
        seen.append(url)
        return real_open(url, *args, **kwargs)

    monkeypatch.setattr(webbrowser, "open", spy)
    with stopped_launches() as stopped:
        assert oauth.open_browser(URL) is False
    assert seen == [URL] and stopped == ["os.startfile"], "one launch, stopped: the next browser was never tried"


@pytest.mark.skipif(os.name != "nt", reason="windows-default is a Windows controller")
def test_p1b_a_mock_that_wraps_the_real_open_in_the_menu_ends_at_the_belt(monkeypatch, tmp_path):
    arm(monkeypatch)
    windows_default_then_edge(monkeypatch, tmp_path, _startfile_as_the_real_one_audits)
    with mock.patch.object(webbrowser, "open", wraps=webbrowser.open) as wrapped, stopped_launches() as stopped:
        assert welcome._open_browser(URL, True) == "failed: RealWindowLaunch"
    wrapped.assert_called_once()
    assert stopped == ["os.startfile"]


@pytest.mark.skipif(os.name != "nt", reason="windows-default is a Windows controller")
def test_p2_a_fake_popen_under_the_default_order_changes_nothing_the_belt_still_stops_it(monkeypatch, tmp_path):
    arm(monkeypatch)
    windows_default_then_edge(monkeypatch, tmp_path, _startfile_as_the_real_one_audits)
    started = []
    monkeypatch.setattr(subprocess, "Popen",
                        lambda *a, **k: started.append(a) or types.SimpleNamespace(poll=lambda: None))
    with stopped_launches() as stopped:
        assert welcome._open_browser(URL, True) == "failed: RealWindowLaunch"
        assert oauth.open_browser(URL) is False
    assert stopped == ["os.startfile", "os.startfile"] and started == [], "no fall-through to the fake Popen either"


@pytest.mark.skipif(os.name != "nt", reason="the console is opened with CREATE_NEW_CONSOLE only on Windows")
def test_p3_a_popen_spy_in_open_terminal_ends_at_the_belt_before_a_console_opens(monkeypatch, tmp_path):
    """The spy calls the real Popen. Python is a program that doesn't exist, so even a belt that failed opens
    nothing."""
    arm(monkeypatch)
    missing = str(tmp_path / "no-such-python.exe")
    monkeypatch.setattr(request, "sys", types.SimpleNamespace(executable=missing, platform=sys.platform))
    real_popen, spied = subprocess.Popen, []

    def spy(*args, **kwargs):
        spied.append(args)
        return real_popen(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", spy)
    with stopped_launches() as stopped:
        with pytest.raises(windows.RealWindowLaunch):
            request.open_terminal(["dock", "paid-media"])
    assert len(spied) == 1 and stopped == ["a console that waits for Enter"]


@pytest.mark.skipif(os.name != "nt", reason="windows-default is a Windows controller")
def test_p4b_a_fake_startfile_that_fails_falls_through_to_edge_and_the_belt_stops_edge(monkeypatch, tmp_path):
    arm(monkeypatch)
    windows_default_then_edge(monkeypatch, tmp_path, _startfile_with_no_association)
    with stopped_launches() as stopped:
        assert oauth.open_browser(URL) is False
    assert stopped == ["a browser's launcher (msedge)"]


# --- 3. The switch survives an environment that is rebuilt ------------------------------------------------------------

def test_the_terminal_route_keeps_the_switch_and_nothing_else_of_the_shell():
    shell = {"COREFORGED_NO_BROWSER": "1", "COREFORGED_CALLER": "_admin", "HTTPS_PROXY": "http://127.0.0.1:9"}
    assert terminal.kept_from_shell(shell) == {"COREFORGED_NO_BROWSER": "1"}
    assert terminal.kept_from_shell({"COREFORGED_CALLER": "_admin"}) == {}  # it keeps the switch, it never makes one up


def test_child_env_always_carries_the_switch(tmp_path):
    for env in (child_env(tmp_path), child_env(tmp_path, drop=("COREFORGED_NO_BROWSER",)),
                child_env(tmp_path, COREFORGED_NO_BROWSER="")):
        assert env["COREFORGED_NO_BROWSER"] == "1"


REPORT = "import os, sys; sys.stderr.write(repr(os.environ.get('COREFORGED_NO_BROWSER')))"


def test_a_child_the_mcp_route_starts_receives_the_switch(tmp_path):
    """The route's own parameters, with a script that reports the variable in place of the gateway."""
    from mcp import StdioServerParameters
    from mcp.client.stdio import stdio_client
    home, project = home_of(tmp_path), project_of(tmp_path)
    write_entry(project, {"COREFORGED_PLUGINS": "keyring"})
    route = mcp_params(home, project)
    tiny = StdioServerParameters(command=sys.executable, args=["-c", REPORT], cwd=str(project), env=route.env)
    reported = home / "reported.err"

    async def go():
        with open(reported, "w", encoding="utf-8") as errlog:
            async with stdio_client(tiny, errlog=errlog):
                pass

    anyio.run(go)
    assert reported.read_text(encoding="utf-8").strip() == "'1'"


TERMINAL_CHILD = ("import os\n"
                  "from coreforged_mcp import cfmcp_terminal\n"
                  "cfmcp_terminal.open_project()\n"
                  "print('SWITCH=' + repr(os.environ.get('COREFORGED_NO_BROWSER')))\n")


def test_a_child_the_terminal_route_starts_keeps_the_switch_through_its_rebuilt_environment(tmp_path):
    """open_project clears the environment and rebuilds it from the entry and the SDK's defaults. The child only reports
    the variable once that is done: it calls no tool, so nothing in it could open a window."""
    home, project = home_of(tmp_path), project_of(tmp_path)
    first_run_done(home)
    install_probe(home)
    write_entry(project, {"COREFORGED_PLUGINS": "s08-probe", "COREFORGED_CALLER": "hand-set"})
    ran = subprocess.run([sys.executable, "-c", TERMINAL_CHILD], cwd=str(project), capture_output=True, text=True,
                         encoding="utf-8", errors="replace", timeout=240,
                         env=pin_emptied(child_env(home, PYTHONIOENCODING="utf-8", PYTHONHASHSEED=HASH_SEED)))
    assert ran.returncode == 0, ran.stderr
    assert ran.stdout.strip().splitlines()[-1] == "SWITCH='1'"


def test_a_proxied_servers_environment_carries_the_switch_and_no_other_coreforged_variable(monkeypatch):
    from coreforged_mcp import cfmcp_gateway as gateway
    monkeypatch.setenv("COREFORGED_NO_BROWSER", "1")
    monkeypatch.setenv("COREFORGED_CALLER", "_admin")
    env = gateway._proxy_env({})
    assert env.get("COREFORGED_NO_BROWSER") == "1" and "COREFORGED_CALLER" not in env


# --- 4. No opener is added without asking the check -------------------------------------------------------------------

OPENING_CALLS = ("webbrowser.open", "webbrowser.open_new", "webbrowser.open_new_tab", "os.startfile")
# Every place in src that opens a browser tab or a console window, found by grep on 2026-11-28: the progress pages, the
# menu, the claim and the welcome page (the last two through _open_browser), the dock request's terminal, and the
# KeyRing's
# OAuth consent page. No os.startfile, no `start`, no other new-console launch.
EXPECTED_OPENERS = {
    "cfmcp_dock_request.py:open_terminal", "cfmcp_progress_page.py:open_page", "cfmcp_welcome_page.py:_open_browser",
    "plugins/keyring/cfkr_oauth_loopback.py:open_browser"}


def _opens_a_window(call: ast.Call) -> bool:
    if ast.unparse(call.func) in OPENING_CALLS:
        return True
    return any(kw.arg == "creationflags" and "CREATE_NEW_CONSOLE" in ast.unparse(kw.value) for kw in call.keywords)


def test_every_place_the_package_opens_a_window_asks_the_guard_first():
    package = checkout.SRC / "coreforged_mcp"
    opens, asks = set(), set()
    for path in sorted(package.rglob("*.py")):
        if path.name == "cfmcp_window_guard.py":
            continue
        for fn in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                calls = [c for c in ast.walk(fn) if isinstance(c, ast.Call)]
                where = f"{path.relative_to(package).as_posix()}:{fn.name}"
                if any(_opens_a_window(c) for c in calls):
                    opens.add(where)
                if any(ast.unparse(c.func).endswith("why_not") for c in calls):
                    asks.add(where)
    assert opens == EXPECTED_OPENERS, f"a window opener the list doesn't know: {sorted(opens ^ EXPECTED_OPENERS)}"
    assert opens <= asks, f"an opener that doesn't ask cfmcp_window_guard.why_not: {sorted(opens - asks)}"
