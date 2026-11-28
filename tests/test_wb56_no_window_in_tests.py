"""wb56 (DAM-patch-v0.6, walk B): no test and no scratch run opens a browser or a console window.

On 2026-11-27 a test started a gateway child with a rebuilt environment (no COREFORGED_NO_BROWSER in it) and a pytest
temp
home. The child opened DAM's progress page in a real browser, and Chrome, which wasn't running, started under that home.

Three parts, and none of these tests opens a window: every launcher here is a stand-in, and a child is a tiny script
that
reports one variable, never a gateway call.

1. One check, cfmcp_window_guard, in front of every opener. It refuses under (a) a switch, (b) a home folder that isn't
the
   account's own, (c) a test run, and the opener calls its launcher only when none holds. (b) and (c) guard a launch
   whose
   launchers are the standard library's own: where a test replaced one (webbrowser.open, or the subprocess.Popen a
   browser's
   children start through), the merged tests of that launch path get their fakes, as they always did. A stand-in
   "dressed
   as" the standard library's launcher is taken for the real one, which is how (b) and (c) are shown to refuse without a
   real launcher in reach. open_page keeps its older rule: a test run closes it whatever its launcher.
2. The switch survives an environment that is rebuilt: the terminal route keeps it, the tests' MCP route and child_env
hand it on.
3. No opener is added without asking the check.
"""
import ast
import logging
import subprocess
import sys
import types
import webbrowser
from pathlib import Path

import anyio
import pytest

import checkout_fixtures as checkout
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


# --- The openers, each with the launcher it starts its window through -------------------------------------------------

def _page():
    return shared.open_page(Path("wb56-page.html"))


def _menu():
    return welcome._open_browser("http://127.0.0.1:9/", True)


def _terminal():
    return request.open_terminal(["dock", "paid-media"])


def _oauth():
    return oauth.open_browser("http://127.0.0.1:9/")


# name the opener gives the guard: (launcher's module, launcher's name, how to call the opener, did it launch?)
OPENERS = {
    "open_page": ("webbrowser", "open", _page, lambda answer: answer is True),
    "_open_browser": ("webbrowser", "open", _menu, lambda answer: answer is True),
    "open_terminal": ("subprocess", "Popen", _terminal, lambda answer: answer["opened"] is True),
    "oauth.open_browser": ("webbrowser", "open", _oauth, lambda answer: answer is True),
}
STRICT_IN_TESTS = {"open_page"}  # a test run closes it whatever its launcher: its own sys is how a test clears that


def install(monkeypatch, opener, seen, *, dressed):
    """A stand-in for the opener's launcher that opens nothing and records each call in ``seen``. ``dressed`` gives it
    the
    standard library's own name, so the guard takes it for the real launcher."""
    module, name, *_ = OPENERS[opener]

    def launcher(*args, **kwargs):
        seen.append((args, kwargs))
        return True

    if dressed:
        launcher.__module__, launcher.__qualname__ = module, name
    monkeypatch.setattr(webbrowser if module == "webbrowser" else subprocess, name, launcher)
    if opener == "open_terminal":  # the terminal that Linux would pick, on whichever desktop this runs
        monkeypatch.setattr(request.shutil, "which", lambda command: "/usr/bin/" + command)
        monkeypatch.setenv("DISPLAY", ":0")


def arm(monkeypatch, *, switch=False, own_home=True, test_run=False):
    """The situation an opener is asked in. With no argument none of (a), (b) and (c) holds: every switch is off, the
    home
    folder is the account's own (the variables name the folder the system gives, and the code under test writes nothing
    there), and no test run shows. ``test_run`` is "modules" (pytest imported) or "env" (PYTEST_CURRENT_TEST). Called in
    the test's own body: pytest sets PYTEST_CURRENT_TEST again for each phase, so a fixture couldn't clear it."""
    for name in guard.SWITCHES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    modules = {"pytest": object()} if test_run == "modules" else {}
    monkeypatch.setattr(guard, "sys", types.SimpleNamespace(modules=modules))
    monkeypatch.setattr(shared, "sys", types.SimpleNamespace(modules=modules))  # open_page's own view of a test run
    if test_run == "env":
        monkeypatch.setenv("PYTEST_CURRENT_TEST", "test_wb56 (call)")
    if switch:
        monkeypatch.setenv("COREFORGED_NO_BROWSER", "1")
    if own_home:
        home = guard.real_profile()
        assert home, "the system didn't give this account's home folder"
        monkeypatch.setenv("USERPROFILE", home)
        monkeypatch.setenv("HOME", home)


SITUATIONS = {
    "the switch is 1": (dict(switch=True), "COREFORGED_NO_BROWSER is 1"),
    "the home isn't the account's own": (dict(own_home=False), "home folder is not the account's own"),
    "pytest is imported": (dict(test_run="modules"), "a test run"),
    "pytest is running a test": (dict(test_run="env"), "a test run"),
}
TEST_RUNS = ["pytest is imported", "pytest is running a test"]
FAKE_LEFT_ALONE = [(opener, situation) for opener in OPENERS for situation in SITUATIONS
                   if situation != "the switch is 1" and not (opener in STRICT_IN_TESTS and situation in TEST_RUNS)]


# --- 1. The check, in front of every opener ---------------------------------------------------------------------------

@pytest.mark.parametrize("situation", SITUATIONS)
@pytest.mark.parametrize("opener", OPENERS)
def test_an_opener_starts_nothing_when_one_of_the_three_holds(monkeypatch, caplog, opener, situation):
    arms, said = SITUATIONS[situation]
    seen = []
    install(monkeypatch, opener, seen, dressed=True)
    arm(monkeypatch, **arms)
    caplog.set_level(logging.INFO, logger=guard.log.name)
    answer = OPENERS[opener][2]()
    assert seen == [] and not OPENERS[opener][3](answer)
    logged = [r.getMessage() for r in caplog.records if r.name == guard.log.name]
    assert [m for m in logged if opener in m and said in m], \
        "the refusal wasn't logged with the opener's name and its reason"


@pytest.mark.parametrize("opener", OPENERS)
def test_an_opener_calls_its_launcher_when_none_of_the_three_holds(monkeypatch, opener):
    seen = []
    install(monkeypatch, opener, seen, dressed=True)
    arm(monkeypatch)
    assert OPENERS[opener][3](OPENERS[opener][2]()) and len(seen) == 1


@pytest.mark.parametrize("opener", OPENERS)
def test_the_switch_holds_for_a_launcher_a_test_replaced_too(monkeypatch, opener):
    seen = []
    install(monkeypatch, opener, seen, dressed=False)
    arm(monkeypatch, switch=True)
    assert not OPENERS[opener][3](OPENERS[opener][2]()) and seen == []


@pytest.mark.parametrize("opener, situation", FAKE_LEFT_ALONE)
def test_a_launcher_a_test_replaced_is_left_to_its_fake_under_b_and_c(monkeypatch, opener, situation):
    """The merged tests of each launch path delete the switch and replace the launcher. A fake can't open a window."""
    seen = []
    install(monkeypatch, opener, seen, dressed=False)
    arm(monkeypatch, **SITUATIONS[situation][0])
    assert OPENERS[opener][3](OPENERS[opener][2]()) and len(seen) == 1


@pytest.mark.parametrize("situation", TEST_RUNS)
def test_open_page_keeps_its_older_rule_a_test_run_closes_it_whatever_its_launcher(monkeypatch, situation):
    seen = []
    install(monkeypatch, "open_page", seen, dressed=False)
    arm(monkeypatch, **SITUATIONS[situation][0])
    assert shared.open_page(Path("wb56-page.html")) is False and seen == []


def test_a_launch_whose_layer_a_test_replaced_is_left_to_its_fakes(monkeypatch):
    """The merged tests of webbrowser's children keep the real webbrowser.open and replace the subprocess.Popen under
    it."""
    arm(monkeypatch, own_home=False, test_run="modules")
    assert guard.refusal("browser") == "a test run is in this process"
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: None)
    assert guard.refusal("browser") is None and guard.refusal("console") is None


def test_a_buyers_process_may_open_a_window_as_it_does_today(monkeypatch):
    """The account's own home, no switch, no test run, and the standard library's own launchers: nothing refuses."""
    arm(monkeypatch)
    assert guard.refusal("browser") is None and guard.refusal("console") is None and guard.refusal() is None


def test_a_scratch_home_closes_the_window_whatever_the_environment_says(monkeypatch):
    arm(monkeypatch, own_home=False)  # conftest's scratch home, in both variables
    assert guard.refusal("browser") == "this process's home folder is not the account's own"
    assert guard.refusal("console") == "this process's home folder is not the account's own"


def test_the_accounts_own_home_comes_from_the_system_and_not_from_the_environment(monkeypatch, tmp_path):
    before = guard.real_profile()
    assert before and Path(before).is_dir()
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    assert guard.real_profile() == before


def test_a_system_that_doesnt_say_whose_home_it_is_closes_the_window(monkeypatch):
    arm(monkeypatch)
    monkeypatch.setattr(guard, "real_profile", lambda: None)
    assert guard.refusal("browser") == "the system didn't say whose home folder this is"


def test_a_kind_of_window_the_guard_doesnt_know_stays_shut(monkeypatch):
    arm(monkeypatch)
    assert "doesn't know" in guard.refusal("airship")


@pytest.mark.parametrize("name", ["CFMCP_NO_BROWSER", "EOM_NO_BROWSER"])
def test_each_older_switch_closes_the_window_too(monkeypatch, name):
    arm(monkeypatch)
    monkeypatch.setenv(name, "1")
    assert guard.refusal("browser") == f"{name} is 1"


# --- 2. The switch survives an environment that is rebuilt ------------------------------------------------------------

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


# --- 3. No opener is added without asking the check -------------------------------------------------------------------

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
