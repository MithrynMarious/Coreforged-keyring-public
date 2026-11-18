"""One no-browser switch: COREFORGED_NO_BROWSER keeps the menu, the claim and every progress page from opening a browser, and
the older names (CFMCP_NO_BROWSER, and EOM's EOM_NO_BROWSER) still work."""
import ast
import importlib.util
import os
import types
import webbrowser
from pathlib import Path

import pytest

from dam_fixtures import GATEWAY_DIR
from coreforged_mcp import cfmcp_progress_page as shared
from coreforged_mcp import cfmcp_welcome_page as welcome

SWITCHES = ("COREFORGED_NO_BROWSER", "CFMCP_NO_BROWSER", "EOM_NO_BROWSER")


def arm(monkeypatch):
    """A browser that counts. Every switch and every test-run guard is off, so only the switch a test then sets can stop it.
    The guard that pytest sets for each phase is cleared here, in the test's own body, where it would otherwise come back."""
    for name in SWITCHES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(shared, "sys", types.SimpleNamespace(modules={}))  # the page's own guard for a run under pytest
    opened = []
    monkeypatch.setattr(webbrowser, "open", lambda *args, **kwargs: opened.append(args) or True)
    return opened


def eom_page():
    root = os.environ.get("CLAUDECODE_ROOT")
    path = Path(root) / "foundryline" / "output" / "eom" / "plugin" / "progress_page.py" if root else None
    if path is None or not path.is_file():
        pytest.skip("needs CLAUDECODE_ROOT, the claudecode worktree that holds the kits")
    spec = importlib.util.spec_from_file_location("_eom_page_for_the_switch", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("name", SWITCHES)
def test_each_switch_keeps_the_shared_progress_page_closed(monkeypatch, tmp_path, name):
    opened = arm(monkeypatch)
    monkeypatch.setenv(name, "1")
    assert shared.open_page(tmp_path / "page.html") is False and opened == []


def test_control_with_no_switch_the_shared_progress_page_opens(monkeypatch, tmp_path):
    opened = arm(monkeypatch)
    assert shared.open_page(tmp_path / "page.html") is True and len(opened) == 1


@pytest.mark.parametrize("name", SWITCHES)
def test_each_switch_keeps_eoms_own_page_closed(monkeypatch, tmp_path, name):
    page = eom_page()
    opened = arm(monkeypatch)
    monkeypatch.setenv(name, "1")
    assert page.open_page(tmp_path / "page.html") is False and opened == []


def test_control_with_no_switch_eoms_own_page_opens(monkeypatch, tmp_path):
    page = eom_page()
    opened = arm(monkeypatch)
    assert page.open_page(tmp_path / "page.html") is True and len(opened) == 1


def test_the_menu_and_the_claim_open_nothing_under_the_switch(monkeypatch):
    opened = arm(monkeypatch)
    monkeypatch.setenv("COREFORGED_NO_BROWSER", "1")
    assert welcome._open_browser("http://127.0.0.1:9/", True) == "not tried: COREFORGED_NO_BROWSER is 1" and opened == []


def test_control_the_menus_opener_does_open_without_the_switch(monkeypatch):
    opened = arm(monkeypatch)
    assert welcome._open_browser("http://127.0.0.1:9/", True) is True and len(opened) == 1


def test_every_place_the_gateway_opens_a_browser_is_one_of_the_two_that_honour_the_switch():
    """The menu, the claim and the welcome page open through _open_browser, and the progress pages through open_page."""
    found = {}
    for path in sorted(GATEWAY_DIR.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.FunctionDef):
                for call in ast.walk(node):
                    if isinstance(call, ast.Call) and ast.unparse(call.func) in ("webbrowser.open", "webbrowser.open_new",
                                                                                 "webbrowser.open_new_tab"):
                        found.setdefault(path.name, set()).add(node.name)
    assert found == {"cfmcp_progress_page.py": {"open_page"}, "cfmcp_welcome_page.py": {"_open_browser"}}
