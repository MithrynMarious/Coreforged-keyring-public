"""A plugin's setup wizard survives a console on a legacy code page (LAUNCHTRAIN-266 S-08, bullet S08e item 3).

DAM's wizard, the bundled plugins/digital-analytics/setup.py, prints an arrow and a check mark (from its line 89 on). On
Windows, output piped to another program, which is how an AI tool's shell captures it, is encoded with the legacy code
page when PYTHONIOENCODING is unset and UTF-8 mode is off. cp1252 has neither character, so `coreforged-mcp setup
--plugin digital-analytics` stopped at the first one with a UnicodeEncodeError. DAM's file doesn't change in this
release: the bundled copy stays byte for byte the DAM 0.2.0 that the released zip carries. The gateway's door runs every
plugin's setup with sys.stdout and sys.stderr printing a character their encoding lacks as '?' instead. The encoding
stays as it is, and each stream gets its own setting back when the wizard returns.

Every test runs under a scratch HOME.
"""
import importlib.util
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from checkout_fixtures import child_env

SRC = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp"
WIZARD_CHARACTERS = "→✓"  # the arrow and the check mark DAM's wizard prints


def _load(path, name):
    """A module loaded fresh from ``path`` and registered nowhere."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def home(monkeypatch, tmp_path):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    return h


def _legacy_child_env(home) -> dict:
    """A child's environment with nothing that makes its piped output UTF-8: no PYTHONIOENCODING, UTF-8 mode off."""
    return child_env(home, drop=("PYTHONIOENCODING", "PYTHONUTF8"), PYTHONUTF8="0")


def _piped_encoding(home) -> str:
    """The encoding of a piped stdout in a child started with _legacy_child_env."""
    probe = subprocess.run([sys.executable, "-c", "import sys; print(sys.stdout.encoding)"], capture_output=True,
                           stdin=subprocess.DEVNULL, env=_legacy_child_env(home), timeout=120)
    return probe.stdout.decode("ascii").strip()


def test_setup_plugin_runs_dams_wizard_to_the_end_with_output_piped_on_a_legacy_code_page(home):
    encoding = _piped_encoding(home)
    try:
        WIZARD_CHARACTERS.encode(encoding)
    except UnicodeEncodeError:
        pass
    else:
        pytest.skip(f"piped output is {encoding} here, which has the wizard's arrow and check mark, so its print can't "
                    "fail; the legacy code page this checks is Windows' (cp1252 and its kin)")
    code = ("import sys; sys.argv = ['coreforged-mcp', '--quiet', 'setup', '--plugin', 'digital-analytics']; "
            "from coreforged_mcp.cfmcp_cli import main; main()")
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, stdin=subprocess.DEVNULL,
                         env=_legacy_child_env(home), cwd=str(home), timeout=300)
    err = run.stderr.decode(encoding, "replace")
    assert "UnicodeEncodeError" not in err, err
    assert run.returncode == 0 and "Traceback" not in err, err
    out = run.stdout.decode(encoding)
    assert "Find it in: Google Analytics ? Admin ? Property Settings" in out, "what a buyer sees in place of the arrow"
    assert "  ? Config saved to " in out, "and of the check mark: the wizard ran to its last line"
    assert "Digital Analytics — Plugin Setup" in out, "a character the code page has still prints as itself"
    assert (home / ".coreforged" / "dam" / "config.json").exists()


SETUP_PY = '''
import json, os, sys

def run_setup(auto=False):
    seen = [[stream.encoding, stream.errors] for stream in (sys.stdout, sys.stderr)]
    print("Admin \\u2192 Settings \\u2713")
    print("on stderr \\u2192", file=sys.stderr)
    with open(os.path.join(os.path.expanduser("~"), "seen.json"), "w", encoding="utf-8") as f:
        json.dump({"auto": auto, "streams": seen}, f)
'''


def test_any_plugins_wizard_gets_replace_for_its_run_only_and_keeps_the_encoding(home, monkeypatch):
    """Every product's wizard, now and later: here an installed plugin's, loaded by path, on streams that would raise."""
    plugin = home / ".coreforged" / "plugins" / "example-product"
    plugin.mkdir(parents=True)
    (plugin / "plugin.json").write_text(json.dumps({"name": "example-product", "version": "1.0.0"}), encoding="utf-8")
    (plugin / "setup.py").write_text(SETUP_PY, encoding="utf-8")
    cli = _load(SRC / "cfmcp_cli.py", "_up265_s08e_cli_setup")
    out = io.TextIOWrapper(io.BytesIO(), encoding="cp1252", errors="strict", newline="\n")
    err = io.TextIOWrapper(io.BytesIO(), encoding="cp1252", errors="backslashreplace", newline="\n")
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    monkeypatch.setattr(sys, "path", list(sys.path))  # the door puts the plugin's folder on it
    cli._run_plugin_setup("example-product", auto=True)
    seen = json.loads((home / "seen.json").read_text(encoding="utf-8"))
    assert seen == {"auto": True, "streams": [["cp1252", "replace"], ["cp1252", "replace"]]}
    assert (out.encoding, out.errors, err.encoding, err.errors) == ("cp1252", "strict", "cp1252", "backslashreplace"), (
        "each stream's own setting is back once the wizard returns")
    out.flush()
    err.flush()
    assert out.buffer.getvalue() == b"Admin ? Settings ?\n"
    assert err.buffer.getvalue() == b"on stderr ?\n"
