"""Every test runs against this checkout's code, never an installed copy of the package, and under a scratch home folder,
never the developer's.

See checkout_fixtures.py for the first and home_fixtures.py for the second. The path is set here, before any test module
is collected, because a module-level `import coreforged_mcp` in a test file runs at collection, and a package imported
once stays imported. The home folder is set here for the same reason: a module that reads it when it is imported
(cfmcp_welcome's first-run marker, cfmcp_identity's identity.json) keeps what it read for every later test.
"""
import sys

import pytest

import checkout_fixtures as checkout
import home_fixtures as homes  # points HOME and USERPROFILE at a scratch folder as it is imported: keep it this early

# src/ first: an installed coreforged-mcp can't answer `import coreforged_mcp` while this checkout's is ahead of it.
while str(checkout.SRC) in sys.path:
    sys.path.remove(str(checkout.SRC))
sys.path.insert(0, str(checkout.SRC))


@pytest.fixture(autouse=True)
def _a_test_never_leaves_a_copy_of_the_package_from_elsewhere_behind():
    yield
    fresh = checkout.new_foreign_modules()
    assert not fresh, (
        "this test brought in module(s) of the package from outside this checkout's src/ (" + str(checkout.SRC)
        + "), so an installed copy could be answering later tests: "
        + ", ".join(f"{name} from {file}" for name, file in fresh))


@pytest.fixture(autouse=True)
def _every_test_runs_under_a_scratch_home_and_never_writes_the_real_one(tmp_path_factory, monkeypatch):
    """A home folder of this test's own (HOME and USERPROFILE, which is what os.path.expanduser and Path.home read), and
    a failure for the test that writes the real one's .coreforged or .claude (home_fixtures.py)."""
    homes.point_at(tmp_path_factory.mktemp("home"), monkeypatch)
    already = len(homes.WRITES)
    yield
    wrote = homes.WRITES[already:]
    assert not wrote, (
        "this test wrote the real home folder (" + homes.REAL_HOME + "), which no test may: "
        + "; ".join(f"{event} {path}" for event, path in wrote[:8]) + (" ..." if len(wrote) > 8 else "")
        + ". A test points the code at its own folder (monkeypatch.setenv of HOME and USERPROFILE, or the module's "
        "path constant), and a module that reads the home folder when it is imported must be imported after that.")


@pytest.fixture(autouse=True)
def _no_test_opens_a_real_browser(monkeypatch):
    """COREFORGED_NO_BROWSER=1 for every test, so nothing a test runs opens a window on the machine running the suite:
    not in this process, and not in a child it starts, since child_env copies the environment. A test of the real launch
    path deletes it and replaces webbrowser.open with a fake. On 2026-10-19 one test without this opened a real window on
    the Magistrate's screen every time the suite ran."""
    monkeypatch.setenv("COREFORGED_NO_BROWSER", "1")


@pytest.fixture(autouse=True)
def _a_test_never_leaves_the_route_label_it_set():
    """coreforged_mcp._route put back after each test to what it was before. cfmcp_cli.main() labels the route "cli" for
    every subcommand but `run`, and nothing in a process sets it back, so a test that runs main() in this process would
    have every later test's ledger lines say "cli". The package isn't imported here: a test that imports it first finds
    the package's own default, "mcp"."""
    before = getattr(sys.modules.get("coreforged_mcp"), "_route", "mcp")
    yield
    package = sys.modules.get("coreforged_mcp")
    if package is not None:
        package._route = before


_STANDING_MODULES: dict = {}


def _reaches_the_standing_yes(module) -> bool:
    """Whether a test module reaches the agent's standing yes: its source names agent_dock.json or its readers."""
    path = getattr(module, "__file__", "") or ""
    if path not in _STANDING_MODULES:
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        except OSError:
            text = ""
        _STANDING_MODULES[path] = any(name in text for name in ("agent_dock", "read_standing", "allow_at_a_terminal")) and not any(
            name in text for name in ("adopt_on_first_run", "adopt_if_fresh"))  # it runs the first run itself
    return _STANDING_MODULES[path]


@pytest.fixture(autouse=True)
def _the_keyrings_signing_is_set_up_unless_the_module_says_otherwise(
        request, monkeypatch, _every_test_runs_under_a_scratch_home_and_never_writes_the_real_one):
    """PRODUCTHARDEN-285 S-14j (his word, "do the one shared test fixture"): a standing yes counts only once the
    KeyRing's signing has signed it, and before the KeyRing's first run nothing verifies. So a module that reaches the
    standing yes runs in a scratch home the KeyRing's first run has set up: a signing key made for this test, in the
    KeyRing's own file fallback (COREFORGED_MASTER_KEY_BACKEND=file, which a child process the test starts inherits),
    and an empty signature registry. A yes the code writes is then signed and counts, as it does for a buyer, and one
    written by hand is held. A module that tests a home the KeyRing never ran in says STANDING_YES_UNSIGNED = True."""
    module = request.module
    if getattr(module, "STANDING_YES_UNSIGNED", False) or not _reaches_the_standing_yes(module):
        yield  # it tests an unsigned home itself, or never reaches the standing yes: its home stays as it was
        return
    monkeypatch.setenv("COREFORGED_MASTER_KEY_BACKEND", "file")
    folder = str(checkout.SRC / "coreforged_mcp" / "plugins" / "keyring")
    if folder not in sys.path:
        sys.path.insert(0, folder)
    import cfkr_control_signing as signing  # only here, so a session without the package never needs it
    signing.signing_key(create=True)
    if signing._load_registry() is None:
        signing._write_registry({}, ())
    yield


# These modules were written against the older file-based master key and assert on
# ~/.coreforged/keyring/.master_key (they read it, unlink it, or expect it minted). The master key now
# lives in the OS keystore; the Magistrate's ruling (S-01 round 2) is to run exactly these modules on
# the file fallback, with their assertions unchanged. The env var makes cfkr_crypto keep the key in the
# file for these modules only; every other module, including the new keystore tests, is untouched.
_FILE_KEY_BACKEND_MODULES = {
    "test_s31_h2_store_refusal", "test_s31_h2_writer_refusals", "test_up265_s06b_fixes",
    "test_up265_s06_store_version", "test_up265_s06_remove", "test_up265_store_not_utf8",
}


@pytest.fixture(autouse=True)
def _legacy_modules_use_the_file_master_key_backend(request, monkeypatch):
    if request.module.__name__ in _FILE_KEY_BACKEND_MODULES:
        monkeypatch.setenv("COREFORGED_MASTER_KEY_BACKEND", "file")
