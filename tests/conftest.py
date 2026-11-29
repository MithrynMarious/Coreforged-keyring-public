# INTENT: code does give every test, in the pytest process, the same launcher for init for Claude Desktop: a stand-in coreforged-mcp is first on PATH, and this Python's two scripts folders, which init looks in before PATH, are pinned to two different folders that hold none, so a machine that has the package installed finds the stand-in too (init asks no shutil.which, so the stand-in's patch of it does nothing for init); a child Python that a test starts is not pinned, since it reads its own sysconfig and where the package is installed finds that launcher first, so a test that starts one stubs it; check expects no stand-in, since conftest.py imports none, and 41 tests in four files passed only where coreforged-mcp was installed; spec says Gauge's F1 and CipherWard's notes on E-1725 and E-1732 (UNBOXING-228 S-33)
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
import window_fixtures as windows  # stops a real os.startfile or console launch, whatever a test replaced
# The stand-in launcher every test sees first (EPIC-UNBOXING-228 S-33), so init for Claude Desktop doesn't depend on this machine.
from desktop_launcher_fixtures import _stand_in_launcher, _the_launcher_every_test_sees_is_a_stand_in  # noqa: F401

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
    in this
    process, and in a child that child_env starts (it sets the switch last). A child started any other way gets it only
    if
    the test hands it over (terminal_fixtures.mcp_params does), and the terminal route keeps it through its rebuilt
    environment (cfmcp_terminal.KEPT_FROM_SHELL). On 2026-11-27 a gateway child without it opened a real browser, so
    cfmcp_window_guard also keeps a window shut in any process whose home folder is not the account's own. A test of the
    real launch path deletes the switch and replaces webbrowser.open with a fake. On 2026-10-19 one test without this
    opened a real window on the Magistrate's screen every time the suite ran."""
    monkeypatch.setenv("COREFORGED_NO_BROWSER", "1")


@pytest.fixture(autouse=True)
def _a_test_never_reaches_a_real_window_launch():
    """The belt under cfmcp_window_guard (wb56): a real os.startfile, or a console opened for a person (a Popen with
    --wait-for-enter), is stopped by an audit hook (window_fixtures.py) whatever a test replaced. The test that reached
    one fails here, by name: a stand-in that calls through to the real launcher would have opened a window."""
    already = len(windows.ATTEMPTS)
    yield
    reached = windows.ATTEMPTS[already:]
    assert not reached, (
        "this test reached a real window launch, which no test may: "
        + "; ".join(f"{event} ({what})" for event, what in reached[:8])
        + ". The launch was stopped. A test replaces the launcher with a stand-in that opens nothing, and never calls "
        "through to the real one.")


def pytest_configure(config):
    config.addinivalue_line("markers", "release_pin: the test checks the release key pinned in the wheel, so the shared "
                                       "fixture leaves the pin as committed instead of emptying it.")


@pytest.fixture(autouse=True)
def _the_release_pin_is_empty_unless_the_test_checks_it(
        request, monkeypatch, _every_test_runs_under_a_scratch_home_and_never_writes_the_real_one):
    """His word, "A fixture empties the pin": a test runs the way a development or test build does, with no release key
    pinned (cfmcp_kit_signature.RELEASE_PUBLIC_KEY empty, read at each call), so the unsigned kits the tests make install,
    set up and dock unchecked, as they did before the key was pinned. The kit-signing tests and the release check say
    @pytest.mark.release_pin and keep the pin as committed. A test that sets its own pin (monkeypatch.setattr) keeps
    it, since that runs after this. Nothing in the package can turn its kit check off: this changes only this process's
    module, for this test. It can't reach a child process the test starts: that child reads the pin as committed."""
    if request.node.get_closest_marker("release_pin") is not None:
        yield
        return
    try:
        from coreforged_mcp import cfmcp_kit_signature as kit
    except ImportError:  # a session without the gateway's package (the checkout guard's) has no pin to empty
        yield
        return
    monkeypatch.setattr(kit, "RELEASE_PUBLIC_KEY", "")
    yield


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


# These modules load DAM's journey bare (dam_fixtures.load_journey), with DAM's plugin folder off sys.path, and step
# 25's stage box reads DAM's ledger. A real install always has that folder first on sys.path (the gateway's plugin
# loader and DAM's server.py put it there), so the journey's bare import of its ledger finds it. Since a ledger that
# can't be loaded refuses plainly instead of passing silently, these modules passed only when an earlier module had
# left the folder importable. The Magistrate's ruling (2026-11-29) is to run exactly these modules with the folder first
# on sys.path, undone after each test, and with their assertions unchanged.
_DAM_FOLDER_ON_PATH_MODULES = {
    "test_dam_journey", "test_dam_wb28_box_items", "test_stage_box", "test_stage_box_bound_to_record",
    "test_stage_box_installed_first", "test_stage_box_manual",
}


@pytest.fixture(autouse=True)
def _dam_modules_load_the_journey_with_its_folder_on_the_path(request, monkeypatch):
    if request.module.__name__ in _DAM_FOLDER_ON_PATH_MODULES:
        monkeypatch.syspath_prepend(str(checkout.SRC / "coreforged_mcp" / "plugins" / "digital-analytics"))


_DAM_MODULES: dict = {}


def _walks_dam(module) -> bool:
    """Whether a test module reaches DAM's journey: its source names DAM's plugin or its fixtures."""
    path = getattr(module, "__file__", "") or ""
    if path not in _DAM_MODULES:
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        except OSError:
            text = ""
        _DAM_MODULES[path] = any(name in text for name in ("digital-analytics", "dam_fixtures", "load_server"))
    return _DAM_MODULES[path]


@pytest.fixture(autouse=True)
def _discovery_is_answered_unless_the_module_says_otherwise(request, monkeypatch,
                                                           _every_test_runs_under_a_scratch_home_and_never_writes_the_real_one):
    """HUMANGATE-279 S-06 round 3 (his D3): every DAM step after discovery waits on discovery's answers. A test whose
    subject isn't discovery runs as a buyer who answered discovery at their own terminal, in its own home: the three
    "who" questions ("Me"), and Cloud ("yes", the way the old default gave; a test's own answer replaces it). A module
    that tests the Cloud question says CLOUD_UNANSWERED = True, one that tests discovery itself says
    DISCOVERY_UNANSWERED = True, and one that checks its home's exact contents says HOME_UNTOUCHED = True.

    S-07 round 3b: the buyer has also answered steps 6 and 9 at their own terminal, Google access ("yes") and a GA4
    measurement ID, so step 6's gate passes on both ways and a no-Cloud walk counts 6 and 9 done, as every walk did
    before they left the Cloud-only path. A module that tests those gates says GOOGLE_SETUP_UNANSWERED = True."""
    module = request.module
    if (getattr(module, "HOME_UNTOUCHED", False) or getattr(module, "DISCOVERY_UNANSWERED", False)
            or not (getattr(module, "CLOUD_UNANSWERED", False) or _walks_dam(module))):
        yield  # it checks its home's contents, tests discovery itself, or never reaches DAM: its home stays as it was
        return
    import buyer_answers  # only here, so a session without the gateway's package (the checkout guard's) never needs it
    buyer_answers.who()
    if not getattr(module, "CLOUD_UNANSWERED", False):
        buyer_answers.cloud("yes")
    if not getattr(module, "GOOGLE_SETUP_UNANSWERED", False):
        buyer_answers.google_setup()
        # Round 3e: on the Cloud way, step 10 passes only on the KeyRing read's 200, so the read answers 200 here, from a
        # fake that calls nothing. A module that tests steps 6, 9 or 10 opts out with the same flag.
        from coreforged_mcp import cfmcp_site_scan
        monkeypatch.setattr(cfmcp_site_scan, "property_access", lambda *args, **kwargs: True)
    if not getattr(module, "CONSENT_UNANSWERED", False):  # round 4: consent on step 13, answered as above
        buyer_answers.consent()
    if not getattr(module, "CONVERSIONS_UNANSWERED", False):  # round 4b: step 17's count, and its Cloud read's
        buyer_answers.conversions()
        from coreforged_mcp import cfmcp_site_scan
        monkeypatch.setattr(cfmcp_site_scan, "key_events", lambda *args, **kwargs: 1)  # a fake that calls nothing
    if not getattr(module, "COMMERCE_UNANSWERED", False):  # round 6b: a lead site, so step 17B is off the walk
        buyer_answers.site_kind()
        from coreforged_mcp import cfmcp_site_scan as _scan
        monkeypatch.setattr(_scan, "add_to_carts", lambda *args, **kwargs: 1)  # a fake that calls nothing
    yield
