"""The terminal route's parts, one at a time (EPIC-UNBOXING-228 S-08).

`coreforged-mcp tools` and `coreforged-mcp call` (cfmcp_terminal.py) give an agent with a shell and no MCP connection the
gateway's tools. This file holds what can be checked without starting a gateway: finding the project's entry, building
the environment from it, the refusals, the arguments, the lines `tools` prints, and the way a tool is run and its answer
read. test_unboxing_s08_terminal_route.py starts the command line and the gateway as children and compares the two routes.

The words of every refusal are drafts until the Magistrate approves them, so these tests hold what a refusal names (the
file, the caller, the command to run) and not its sentences. Every value here is made up.
"""
import importlib.util
import json
import os
import sys
import types
from pathlib import Path

import pytest
from mcp.server.fastmcp import FastMCP

from checkout_fixtures import SRC
from coreforged_mcp import cfmcp_terminal as terminal
from terminal_fixtures import POISON, write_entry


# --- the project's entry ------------------------------------------------------------------------------------------

def test_the_entry_is_found_in_the_current_folder(tmp_path):
    path = write_entry(tmp_path, {"COREFORGED_LOADOUT": "analytics"})
    found, entry = terminal.find_entry(tmp_path, ceiling=tmp_path)
    assert found == path and entry["env"] == {"COREFORGED_LOADOUT": "analytics"}


def test_the_entry_is_found_from_a_folder_below_the_project(tmp_path):
    path = write_entry(tmp_path, {"COREFORGED_LOADOUT": "analytics"})
    below = tmp_path / "src" / "deep"
    below.mkdir(parents=True)
    assert terminal.find_entry(below, ceiling=tmp_path)[0] == path


def test_a_nearer_file_with_no_coreforged_entry_is_passed_over(tmp_path):
    write_entry(tmp_path, {"COREFORGED_LOADOUT": "analytics"})
    sub = tmp_path / "sub"
    sub.mkdir()
    write_entry(sub, {}, key="some-other-server")
    assert terminal.find_entry(sub, ceiling=tmp_path)[0] == tmp_path / ".mcp.json"


def test_the_nearest_entry_wins(tmp_path):
    write_entry(tmp_path, {"COREFORGED_LOADOUT": "analytics"})
    sub = tmp_path / "sub"
    sub.mkdir()
    near = write_entry(sub, {"COREFORGED_LOADOUT": "paid-media"})
    found, entry = terminal.find_entry(sub, ceiling=tmp_path)
    assert found == near and entry["env"]["COREFORGED_LOADOUT"] == "paid-media"


def test_no_entry_anywhere_is_refused_and_names_init(tmp_path):
    with pytest.raises(terminal.Refused) as refusal:
        terminal.find_entry(tmp_path, ceiling=tmp_path)
    assert "coreforged-mcp init" in str(refusal.value)


@pytest.mark.parametrize("content", ["{not json", ""], ids=["bad json", "empty"])
def test_a_file_that_cannot_be_read_stops_the_search_rather_than_borrow_another_projects(tmp_path, content):
    """A parent's valid entry is some other project's identity: it is never used in place of a file that is broken."""
    write_entry(tmp_path, {"COREFORGED_LOADOUT": "analytics"})
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / ".mcp.json").write_text(content, encoding="utf-8")
    with pytest.raises(terminal.Refused) as refusal:
        terminal.find_entry(sub, ceiling=tmp_path)
    assert str(sub / ".mcp.json") in str(refusal.value)


@pytest.mark.parametrize("data", [[1, 2], {"mcpServers": ["coreforged"]}, {"mcpServers": {"coreforged": "run"}}],
                         ids=["a list", "servers as a list", "an entry that is text"])
def test_valid_json_with_no_usable_entry_is_a_file_with_no_entry(tmp_path, data):
    write_entry(tmp_path, {"COREFORGED_LOADOUT": "analytics"})
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / ".mcp.json").write_text(json.dumps(data), encoding="utf-8")
    assert terminal.find_entry(sub, ceiling=tmp_path)[0] == tmp_path / ".mcp.json"


def test_a_byte_order_mark_does_not_hide_the_entry(tmp_path):
    (tmp_path / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"coreforged": {"env": {"COREFORGED_LOADOUT": "analytics"}}}}),
        encoding="utf-8-sig")
    assert terminal.find_entry(tmp_path, ceiling=tmp_path)[1]["env"] == {"COREFORGED_LOADOUT": "analytics"}


# --- the environment ----------------------------------------------------------------------------------------------

def test_only_the_five_variables_of_the_entry_are_read():
    entry = {"env": {**POISON, "PATH": "planted", "COREFORGED_CALLER": "dam", "COREFORGED_LOADOUT": "analytics"}}
    assert terminal.entry_values(entry) == {
        "COREFORGED_CALLER": "dam", "COREFORGED_LOADOUT": "analytics", "COREFORGED_PLUGINS": "keyring",
        "KEYRING_DEFAULT_CALLER": "claudecode", "KEYRING_SECRET_STORE": "planted-store.json"}
    assert set(terminal.ENTRY_KEYS) == {"COREFORGED_LOADOUT", "COREFORGED_PLUGINS", "COREFORGED_CALLER",
                                        "KEYRING_DEFAULT_CALLER", "KEYRING_SECRET_STORE"}


@pytest.mark.parametrize("entry", [{}, {"env": None}, {"env": ["COREFORGED_CALLER"]}, {"env": "COREFORGED_CALLER=dam"}])
def test_an_entry_without_a_usable_env_gives_the_gateway_nothing_of_its_own(entry):
    assert terminal.entry_values(entry) == {}


def test_a_value_that_is_not_text_is_not_passed_on():
    entry = {"env": {"COREFORGED_CALLER": 7, "COREFORGED_LOADOUT": None, "COREFORGED_PLUGINS": ["keyring"],
                     "KEYRING_DEFAULT_CALLER": {"a": 1}, "KEYRING_SECRET_STORE": True}}
    assert terminal.entry_values(entry) == {}


def test_the_names_match_exactly():
    """Another spelling of a name is a different variable on every platform but Windows, so it is not read anywhere:
    the route can run with fewer grants than the MCP route, never more."""
    entry = {"env": {"coreforged_caller": "dam", "Coreforged_Loadout": "analytics"}}
    assert terminal.entry_values(entry) == {}


def test_the_gateways_environment_is_the_inherited_set_with_the_entrys_values_over_it():
    inherited = {"PATH": "p", "HOME": "h", "COREFORGED_CALLER": "from-the-set"}
    assert terminal.launch_env({"COREFORGED_CALLER": "dam"}, inherited) == {
        "PATH": "p", "HOME": "h", "COREFORGED_CALLER": "dam"}


def test_what_a_shell_holds_does_not_reach_the_gateway(monkeypatch):
    """The set a client passes a stdio server is a list of names to keep, so a variable nobody listed is dropped without
    anyone having thought of it: the proxy and CA variables urllib and OpenSSL read, the Node directory and the adapter
    pins the KeyRing's CLI bridge reads, and the caller and loadout variables themselves."""
    for name, value in POISON.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("PYTHONPATH", "planted")
    inherited = terminal._sdk_inherited()
    assert "PATH" in inherited
    assert not set(inherited) & set(POISON) and "PYTHONPATH" not in inherited
    env = terminal.launch_env({"COREFORGED_CALLER": "dam"}, inherited)
    assert env["COREFORGED_CALLER"] == "dam" and not set(env) & (set(POISON) - {"COREFORGED_CALLER"})


# --- who the run is -----------------------------------------------------------------------------------------------

LOADOUTS = {"analytics": {"plugins": ["keyring", "digital-analytics"], "caller": "dam"},
            "paid-media": {"plugins": ["keyring", "paid-media"], "caller": "pmm"},
            "default": {"plugins": ["keyring"]},
            "mine": {"plugins": ["keyring"], "caller": "ops@example.test"},
            "broken": "not a profile"}
ENTRY_FILE = os.path.join("proj", ".mcp.json")


def _check(values, principal="default", loadouts=LOADOUTS):
    terminal.check_identity(ENTRY_FILE, values, loadouts, principal)


@pytest.mark.parametrize("key", ["COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER"])
def test_a_caller_the_loadout_does_not_declare_is_refused_and_init_is_named(key):
    with pytest.raises(terminal.Refused) as refusal:
        _check({"COREFORGED_LOADOUT": "analytics", key: "pmm"}, principal="pmm")
    said = str(refusal.value)
    assert "analytics" in said and "dam" in said and "pmm" in said and key in said
    assert ENTRY_FILE in said and "coreforged-mcp init --loadout analytics" in said


@pytest.mark.parametrize("claimed", ["DAM", "Dam", "dam2", "dam.x"])
def test_the_declared_caller_is_matched_exactly_not_by_case_or_prefix(claimed):
    with pytest.raises(terminal.Refused):
        _check({"COREFORGED_LOADOUT": "analytics", "COREFORGED_CALLER": claimed}, principal=claimed)


def test_space_around_the_declared_caller_is_not_a_different_caller():
    """The gateway and the KeyRing strip what they read, so ' dam ' is dam on the MCP route too."""
    _check({"COREFORGED_LOADOUT": " analytics ", "COREFORGED_CALLER": " dam "}, principal="dam")


@pytest.mark.parametrize("values", [
    {"COREFORGED_LOADOUT": "analytics", "COREFORGED_CALLER": "dam"},
    {"COREFORGED_LOADOUT": "analytics"},
    {"COREFORGED_LOADOUT": "analytics", "COREFORGED_CALLER": ""},
    {"COREFORGED_LOADOUT": "paid-media", "COREFORGED_CALLER": "pmm", "KEYRING_DEFAULT_CALLER": "pmm"},
], ids=["the declared caller", "no caller at all", "an empty caller", "both, both declared"])
def test_the_caller_a_loadout_declares_or_none_is_let_through(values):
    _check(values, principal=values.get("COREFORGED_CALLER") or "default")


@pytest.mark.parametrize("loadout", ["default", "no-such-loadout", "broken", ""])
def test_a_loadout_that_declares_no_caller_keeps_a_hand_set_one(loadout):
    """The KeyRing's own grant model: a hand-set caller is whoever the grants name."""
    _check({"COREFORGED_LOADOUT": loadout, "COREFORGED_CALLER": "sparta", "KEYRING_DEFAULT_CALLER": "claudecode"},
           principal="sparta")


def test_a_user_loadout_that_declares_a_caller_is_held_to_it_like_a_shipped_one():
    _check({"COREFORGED_LOADOUT": "mine", "COREFORGED_CALLER": "ops@example.test"}, principal="ops@example.test")
    with pytest.raises(terminal.Refused):
        _check({"COREFORGED_LOADOUT": "mine", "COREFORGED_CALLER": "dam"}, principal="dam")


@pytest.mark.parametrize("principal", ["_admin", "admin", "ADMIN", "_Admin", "  admin "])
def test_an_admin_principal_is_refused(principal):
    with pytest.raises(terminal.Refused) as refusal:
        _check({"COREFORGED_LOADOUT": "default", "COREFORGED_CALLER": "ops"}, principal=principal)
    assert ENTRY_FILE in str(refusal.value) and "coreforged-mcp init" in str(refusal.value)


def test_an_admin_principal_is_refused_even_when_a_loadout_declares_it():
    loadouts = {**LOADOUTS, "boss": {"plugins": ["keyring"], "caller": "admin"}}
    with pytest.raises(terminal.Refused):
        _check({"COREFORGED_LOADOUT": "boss", "COREFORGED_CALLER": "admin"}, principal="admin", loadouts=loadouts)


@pytest.mark.parametrize("principal", ["dam", "pmm", "default", "claudecode", "administrator", None])
def test_other_principals_and_a_gateway_with_no_keyring_are_not_taken_for_admin(principal):
    _check({"COREFORGED_LOADOUT": "default"}, principal=principal)


# --- the arguments --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text", [None, "", "   ", "\n"])
def test_no_arguments_means_none(text):
    assert terminal.parse_arguments(text) == {}


def test_one_json_object_is_the_arguments():
    assert terminal.parse_arguments('{"service": "ga4", "limit": 3, "nested": {"a": [1, 2]}}') == {
        "service": "ga4", "limit": 3, "nested": {"a": [1, 2]}}


def test_json_that_does_not_parse_is_refused_without_repeating_any_of_it():
    """An argument can be a value, and a refusal is printed, logged and kept in a transcript."""
    secret = "sk_test_NEVER_ECHO_ME_0123456789"
    for text in ('{"token": "' + secret + '" oops}', "{'token': '" + secret + "'}", secret):
        with pytest.raises(terminal.Refused) as refusal:
            terminal.parse_arguments(text)
        said = str(refusal.value)
        assert secret not in said and "line 1" in said and "column" in said


# The Magistrate approved these words (2026-10-13), so they are held here word for word.
QUOTES_STRIPPED = (r"The arguments arrived without their double quotes. Windows PowerShell 5.1 removes them from a quoted "
                   r"argument. Put a backslash before each double quote, such as '{\"name\": \"value\"}', or run the "
                   r"command in PowerShell 7 (pwsh).")


@pytest.mark.parametrize("text", [
    "{name: value}", "{service: ga4, limit: 3}", "{token: sk_test_NEVER_ECHO_ME_0123456789}"])
def test_an_object_that_lost_its_double_quotes_is_told_why_in_the_approved_words(text):
    """Windows PowerShell 5.1 hands a program '{"name": "value"}' as {name: value}. Text that starts an object and holds
    no quote of either kind gets the approved words, which repeat none of the arguments."""
    with pytest.raises(terminal.Refused) as refusal:
        terminal.parse_arguments(text)
    assert str(refusal.value) == QUOTES_STRIPPED


@pytest.mark.parametrize("text", ["{'token': 'x'}", '{"name": value}', "{name: it's}", "[name, value]", "name: value"])
def test_json_that_kept_a_quote_or_starts_no_object_still_gets_line_14(text):
    """Single quotes the caller typed, a double quote that got through, or no object at all: PowerShell didn't strip
    these, so the refusal says where the JSON went wrong. A stripped value with an apostrophe in it lands here too."""
    with pytest.raises(terminal.Refused) as refusal:
        terminal.parse_arguments(text)
    said = str(refusal.value)
    assert said != QUOTES_STRIPPED and "line 1" in said and "column" in said


@pytest.mark.parametrize("text", ["[1, 2]", '"text"', "7", "null", "true"])
def test_json_that_is_not_one_object_is_refused(text):
    with pytest.raises(terminal.Refused):
        terminal.parse_arguments(text)


def test_json_nested_past_the_parsers_limit_is_refused_not_a_traceback():
    with pytest.raises(terminal.Refused):
        terminal.parse_arguments("[" * 100000)


# --- the lines `tools` prints ---------------------------------------------------------------------------------------

# The mark a tool that starts another program with a key carries on its registration, in its _meta. The terminal route
# refuses and tags a tool by it, never by the tool's name.
MARKED = {"coreforged.com/starts-a-program-with-a-key": True}


def _tool(name, description, properties=None, required=(), meta=None):
    return types.SimpleNamespace(
        name=name, description=description,
        inputSchema={"type": "object", "properties": properties or {}, "required": list(required)}, meta=meta)


def test_a_tools_line_names_its_arguments_and_marks_the_optional_ones():
    tool = _tool("keyring_usage", "Get usage recipes.", {"service": {}, "limit": {}}, required=["service"])
    assert terminal.tool_line(tool) == "keyring_usage(service, limit?)  Get usage recipes."
    assert terminal.tool_line(_tool("coreforged_status", "Gateway status.")) == "coreforged_status()  Gateway status."


def test_a_description_that_wraps_is_one_line_and_stops_at_its_first_paragraph():
    description = ("Scan a page for analytics dysfunction -- duplicate tags,\n    orphaned pixels, misconfigured GTM.\n\n"
                   "Args:\n    url: the page.\n")
    line = terminal.tool_line(_tool("dam_dysfunction_scan", description, {"url": {}}, required=["url"]))
    assert line == ("dam_dysfunction_scan(url)  Scan a page for analytics dysfunction -- duplicate tags, "
                    "orphaned pixels, misconfigured GTM.")
    assert "\n" not in line


def test_a_tool_with_no_description_or_schema_still_gets_a_line():
    assert terminal.tool_line(types.SimpleNamespace(name="bare", description=None, inputSchema=None)) == "bare()"


def test_the_tool_that_runs_only_on_the_mcp_connection_says_so():
    line = terminal.tool_line(_tool("keyring_run_cli", "Run a CLI tool.", {"service": {}}, required=["service"],
                                    meta=MARKED))
    assert terminal.MCP_ONLY_MARK in line and line.startswith("keyring_run_cli(service)  ")
    assert terminal.MCP_ONLY_MARK not in terminal.tool_line(_tool("keyring_usage", "Usage."))


# --- running a tool the way a client does ------------------------------------------------------------------------

def _server(ran):
    server = FastMCP("s08-test")

    @server.tool()
    def echo(text: str = "") -> dict:
        """Say it back."""
        ran.append(("echo", text))
        return {"said": text}

    @server.tool()
    def words() -> str:
        """Return plain text."""
        return "plain words"

    @server.tool()
    def boom() -> dict:
        """Always fails."""
        raise ValueError("boom")

    @server.tool(meta=MARKED)
    def keyring_run_cli(service: str) -> dict:
        """Stands in for the tool that starts a program with a key."""
        ran.append(("keyring_run_cli", service))
        return {"ran": service}

    return server


def test_a_result_comes_back_as_the_text_a_client_is_shown():
    ran = []
    text, is_error = terminal.execute(_server(ran), "echo", {"text": "hi"})
    assert (json.loads(text), is_error) == ({"said": "hi"}, False) and ran == [("echo", "hi")]
    assert terminal.execute(_server(ran), "words", {}) == ("plain words", False)


def test_a_tool_that_fails_comes_back_as_an_error_with_the_text_a_client_is_shown():
    text, is_error = terminal.execute(_server([]), "boom", {})
    assert is_error and "boom" in text and "Traceback" not in text


def test_arguments_the_tool_does_not_take_come_back_as_an_error_not_an_exception():
    text, is_error = terminal.execute(_server([]), "echo", {"text": {"not": "text"}})
    assert is_error and "validation error" in text


def test_a_tool_that_is_not_docked_is_refused_and_the_tools_command_is_named():
    with pytest.raises(terminal.Refused) as refusal:
        terminal.execute(_server([]), "no_such_tool", {})
    assert "no_such_tool" in str(refusal.value) and "coreforged-mcp tools" in str(refusal.value)


def test_the_tool_that_starts_a_program_with_a_key_is_refused_and_does_not_run():
    ran = []
    with pytest.raises(terminal.Refused) as refusal:
        terminal.execute(_server(ran), "keyring_run_cli", {"service": "x"})
    assert "keyring_run_cli" in str(refusal.value) and ran == []


def test_the_tool_list_is_by_name_and_is_what_a_client_lists():
    lines = terminal.list_tool_lines(_server([]))
    assert [line.split("(")[0] for line in lines] == ["boom", "echo", "keyring_run_cli", "words"]
    assert any(line.startswith("keyring_run_cli(service)  " + terminal.MCP_ONLY_MARK) for line in lines)
    assert "echo(text?)  Say it back." in lines


def test_a_tool_is_never_refused_or_tagged_for_its_name_alone():
    """The mark decides, not the name: a keyring_run_cli that doesn't carry it runs and gets no tag, so no list of names
    is left to refuse it."""
    ran = []
    server = FastMCP("s15-unmarked")

    @server.tool()
    def keyring_run_cli(service: str) -> dict:
        """Carries no mark."""
        ran.append(service)
        return {"ran": service}

    text, is_error = terminal.execute(server, "keyring_run_cli", {"service": "x"})
    assert (json.loads(text), is_error) == ({"ran": "x"}, False) and ran == ["x"]
    assert terminal.list_tool_lines(server) == ["keyring_run_cli(service)  Carries no mark."]
    assert terminal.MCP_ONLY_MARK not in terminal.tool_line(_tool("keyring_run_cli", "Run a CLI tool."))


def test_a_tool_that_carries_the_mark_is_refused_and_tagged_whatever_its_name():
    ran = []
    server = FastMCP("s15-marked")

    @server.tool(meta=MARKED)
    def run_the_deploy_script(target: str) -> dict:
        """Starts a program with a key, under a name no list holds."""
        ran.append(target)
        return {"ran": target}

    with pytest.raises(terminal.Refused) as refusal:
        terminal.execute(server, "run_the_deploy_script", {"target": "x"})
    assert str(refusal.value) == terminal.MCP_ONLY_REFUSED.format(name="run_the_deploy_script") and ran == []
    line = f"run_the_deploy_script(target)  {terminal.MCP_ONLY_MARK}  {run_the_deploy_script.__doc__}"
    assert terminal.list_tool_lines(server) == [line]


# --- route labeling -----------------------------------------------------------------------

def test_a_keyring_that_cannot_read_its_callers_names_the_file(monkeypatch):
    fake_path = "/pretend/caller_aliases.json"
    fake_module = types.ModuleType("_coreforged_plugin_keyring")
    fake_module._launch_caller = lambda: (_ for _ in ()).throw(OSError("nope"))
    fake_module._CALLER_ALIASES_PATH = fake_path
    monkeypatch.setitem(sys.modules, "_coreforged_plugin_keyring", fake_module)
    try:
        with pytest.raises(terminal.Refused) as refusal:
            terminal._launch_principal()
        assert fake_path in str(refusal.value)
    finally:
        monkeypatch.delitem(sys.modules, "_coreforged_plugin_keyring", raising=False)


def test_the_keyring_itself_carries_the_callers_file_the_refusal_names(monkeypatch):
    """The test above proves the sentence with a stand-in KeyRing. This one docks the KeyRing's own server where the
    gateway docks it, with a callers file under the scratch home that can't be read as JSON. If cfkr_server.py renamed
    _CALLER_ALIASES_PATH, _launch_principal would name "the callers file" in its place, and this test would fail."""
    plugin = SRC / "coreforged_mcp" / "plugins" / "keyring"
    callers = Path(os.path.expanduser("~")) / ".coreforged" / "keyring" / "caller_aliases.json"
    callers.parent.mkdir(parents=True, exist_ok=True)
    callers.write_text("{not json", encoding="utf-8")  # before the import: the server fixes its paths as it loads
    monkeypatch.syspath_prepend(str(plugin))
    spec = importlib.util.spec_from_file_location(terminal._KEYRING_MODULE, plugin / "cfkr_server.py")
    keyring = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, terminal._KEYRING_MODULE, keyring)
    spec.loader.exec_module(keyring)

    path = getattr(keyring, "_CALLER_ALIASES_PATH", None)
    assert path is not None and Path(path) == callers, "_launch_principal reads the file's path from this attribute"
    with pytest.raises(terminal.Refused) as refusal:
        terminal._launch_principal()
    assert str(refusal.value) == terminal.NO_PRINCIPAL.format(path=path)


def test_the_gateway_route_defaults_to_mcp():
    import importlib, coreforged_mcp
    saved = coreforged_mcp._route
    importlib.reload(coreforged_mcp)
    try:
        assert coreforged_mcp._route == "mcp"
    finally:
        coreforged_mcp._route = saved


def test_a_command_run_in_this_process_labels_the_route_cli_and_leaves_it(monkeypatch):
    """cfmcp_cli.main() labels the route "cli" for every subcommand but `run`, and nothing in the process sets it back.
    This test leaves the label as main() set it, for the next one to read."""
    import coreforged_mcp
    from coreforged_mcp import cfmcp_cli
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "--quiet"])
    cfmcp_cli.main()
    assert coreforged_mcp._route == "cli"


def test_the_next_test_finds_the_route_label_put_back_to_mcp():
    """conftest.py puts the label back after each test, so the test above can't label this one's ledger lines "cli"."""
    import coreforged_mcp
    assert coreforged_mcp._route == "mcp"


