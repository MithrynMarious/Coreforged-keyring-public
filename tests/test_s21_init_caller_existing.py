"""UNBOXING-228 S-21, bullet 12: `init --caller <name>` names the caller in a coreforged entry that is already there.

Bullet 9 gave init a --caller, but an entry that exists was left as it was ("already configured"), so a buyer whose
.mcp.json already had one added the line by hand. Now init sets COREFORGED_CALLER in that entry's env, for every client,
and changes nothing else in the entry: a JSON file is written back as init's merge writes one (its indent, line endings,
final newline, BOM and characters kept), and a Codex config is edited line by line and kept only if it reads back as the
same entry with the caller set. The refusals are the ones a new entry has, and the entry's own loadout counts as well as
--loadout. --print shows the entry as it would be. init says what it changed, and keeps a copy of the file as it was.

init runs in this process, in a scratch project with each client's machine-wide folder under the test's own folder, and
as a child where the exit status is the point. Every name here is made up.
"""
import json
import os
import stat
import sys
import tomllib
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_cli as cli
from coreforged_mcp.cfmcp_product_install import _PRODUCTS

from terminal_fixtures import first_run_done, home_of, project_of, run_cli
from test_unboxing_s09_init_client import CLIENTS, PROJECT_FILES

NAME = "s21-agent@example.test"
OLD = "s21-old-agent"
PRINCIPALS = sorted({product.principal for product in _PRODUCTS.values() if product.principal})
ENTRY = {"command": "coreforged-mcp", "args": ["run"]}
OTHER = {"command": "other-server", "args": ["--quiet"], "env": {"OTHER_KEY": "other-value"}}
TABLE = '[mcp_servers.coreforged]\ncommand = "coreforged-mcp"\nargs = ["run"]\n'
LINE = f'COREFORGED_CALLER = "{NAME}"'


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A scratch project as the current folder, with each client's machine-wide folder under tmp_path."""
    folder = tmp_path / "proj"
    folder.mkdir()
    machine = tmp_path / "machine"
    monkeypatch.setenv("APPDATA", str(machine / "AppData" / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(machine / "AppData" / "Local"))
    monkeypatch.setenv("CODEX_HOME", str(machine / ".codex"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(machine / ".config"))
    monkeypatch.chdir(folder)
    return folder


def init(monkeypatch, *argv) -> int:
    """`coreforged-mcp init <argv>` in this process, with the first-run welcome left out. Returns the exit status."""
    import coreforged_mcp.cfmcp_welcome as welcome
    monkeypatch.setattr(welcome, "show_welcome", lambda **_: None)
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "init", *argv])
    try:
        cli.main()
    except SystemExit as e:
        return e.code
    return 0


def _client_args(client) -> list:
    return ["--client", client] if client else []


def _config(client, project) -> Path:
    if client in PROJECT_FILES:
        return project / PROJECT_FILES[client][0]
    if client == "codex":
        return Path(os.environ["CODEX_HOME"]) / "config.toml"
    if client == "claude-desktop":
        return Path(cli._claude_desktop_config())
    return project / ".mcp.json"


def _key(client) -> str:
    return PROJECT_FILES[client][1] if client in PROJECT_FILES else "mcpServers"


def _toml_of(entry: dict) -> str:
    """A Codex config holding the other server and ``entry``, as init writes an entry."""
    lines = ['model = "made-up"', "", "[mcp_servers.other]", 'command = "other-server"', "",
             "[mcp_servers.coreforged]", f"command = {json.dumps(entry['command'])}",
             f"args = {json.dumps(entry['args'])}"]
    if entry.get("env"):
        lines += ["", "[mcp_servers.coreforged.env]", *(f"{k} = {json.dumps(v)}" for k, v in entry["env"].items())]
    return "\n".join(lines) + "\n"


def put(client, project, entry: dict, text: str | None = None) -> tuple[Path, bytes]:
    """The client's file, holding the other server and a coreforged entry ``entry``, or else ``text`` written as it is.
    Returns the path and the bytes written."""
    path = _config(client, project)
    path.parent.mkdir(parents=True, exist_ok=True)
    if text is None:
        text = _toml_of(entry) if client == "codex" else json.dumps(
            {"theme": "made-up", _key(client): {"other": OTHER, "coreforged": entry}}, indent=2)
    path.write_bytes(text.encode("utf-8"))
    return path, path.read_bytes()


def entry_of(client, path: Path) -> dict:
    """The coreforged entry in the client's file, parsed."""
    text = path.read_bytes().decode("utf-8-sig")
    return tomllib.loads(text)["mcp_servers"]["coreforged"] if client == "codex" else json.loads(text)[
        _key(client)]["coreforged"]


def backups(path: Path) -> list[Path]:
    """The copies init kept of ``path``: beside it, and for a project's own file, in a client folder under a home's
    .coreforged/backups. The home is this process's, or for init run as a process, the one terminal_fixtures puts
    beside the project folder."""
    homes = {Path(os.path.expanduser("~")), *(folder / "home" for folder in list(path.parents)[1:3])}
    kept = [c for h in homes for c in (h / ".coreforged" / "backups").glob(f"*/{path.name}.coreforged-*.bak")]
    return sorted([*path.parent.glob(path.name + ".coreforged-*.bak"), *kept])


def _snapshot(tmp_path) -> dict:
    """Every folder and file under the test's own folder and its home, with each file's bytes."""
    return {str(path): path.read_bytes() if path.is_file() else None
            for root in (tmp_path, Path.home()) for path in root.rglob("*")}


# --- the caller goes into the entry that is there ---------------------------------------------------------------------

@pytest.mark.parametrize("client", [None, *CLIENTS])
def test_init_caller_sets_the_caller_in_the_entry_that_is_there_and_changes_nothing_else(project, monkeypatch, capsys,
                                                                                         client):
    shown = client or "claude-code"
    env = {"COREFORGED_LOADOUT": "default", "KEEP": "me"}
    path, before = put(shown, project, {**ENTRY, "env": env})
    assert init(monkeypatch, *_client_args(client), "--caller", NAME) == 0
    assert entry_of(shown, path) == {**ENTRY, "env": {**env, "COREFORGED_CALLER": NAME}}
    after = path.read_bytes().decode("utf-8")
    if shown == "codex":
        data = tomllib.loads(after)
        assert data["mcp_servers"]["other"] == {"command": "other-server"} and data["model"] == "made-up"
    else:
        data = json.loads(after)
        assert data[_key(shown)]["other"] == OTHER and data["theme"] == "made-up"
    [copy] = backups(path)
    assert copy.read_bytes() == before, "the file as it was is kept"
    out = capsys.readouterr().out
    assert cli.INIT_CALLER_ADDED.format(caller=NAME, path=path) in out and str(copy) in out
    assert "already configured" not in out
    assert (cli.INIT_CLIENTS in out) is (client is None), "plain init names the other clients after, as it always does"


@pytest.mark.parametrize("client", [None, *CLIENTS])
def test_an_entry_with_no_env_gets_one_and_a_caller_that_is_there_is_changed_and_the_old_one_is_named(
        project, monkeypatch, capsys, client):
    shown = client or "claude-code"
    path, _ = put(shown, project, dict(ENTRY))
    assert init(monkeypatch, *_client_args(client), "--caller", OLD) == 0
    assert entry_of(shown, path) == {**ENTRY, "env": {"COREFORGED_CALLER": OLD}}
    assert cli.INIT_CALLER_ADDED.format(caller=OLD, path=path) in capsys.readouterr().out
    assert init(monkeypatch, *_client_args(client), "--caller", NAME) == 0
    assert entry_of(shown, path) == {**ENTRY, "env": {"COREFORGED_CALLER": NAME}}
    assert cli.INIT_CALLER_CHANGED.format(caller=NAME, was=OLD, path=path) in capsys.readouterr().out
    assert len(backups(path)) == 2, "a copy of the file as it was before each change"


@pytest.mark.parametrize("client", [None, *CLIENTS])
def test_the_caller_the_entry_already_has_changes_nothing(project, tmp_path, monkeypatch, capsys, client):
    shown = client or "claude-code"
    path, before = put(shown, project, {**ENTRY, "env": {"COREFORGED_CALLER": NAME}})
    snapshot = _snapshot(tmp_path)
    assert init(monkeypatch, *_client_args(client), "--caller", NAME) == 0
    assert _snapshot(tmp_path) == snapshot and path.read_bytes() == before and not backups(path)
    assert cli.INIT_CALLER_ALREADY.format(caller=NAME, path=path) in capsys.readouterr().out


@pytest.mark.parametrize("client", [None, "cursor", "codex"])
def test_without_a_caller_an_entry_that_is_there_is_left_alone_as_before(project, tmp_path, monkeypatch, capsys,
                                                                          client):
    shown = client or "claude-code"
    path, before = put(shown, project, dict(ENTRY))
    snapshot = _snapshot(tmp_path)
    assert init(monkeypatch, *_client_args(client), "--loadout", "default") == 0
    assert _snapshot(tmp_path) == snapshot and path.read_bytes() == before
    assert "already configured" in capsys.readouterr().out


def test_where_there_is_no_entry_init_adds_one_with_the_caller_as_before(project, monkeypatch, capsys):
    (project / ".mcp.json").write_bytes(json.dumps({"mcpServers": {"other": OTHER}}).encode("utf-8"))
    assert init(monkeypatch, "--caller", NAME) == 0
    servers = json.loads((project / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]
    assert servers == {"other": OTHER, "coreforged": {**ENTRY, "env": {"COREFORGED_CALLER": NAME}}}
    assert cli.INIT_CALLER_SET.format(caller=NAME) in capsys.readouterr().out


# --- the refusals a new entry has, and the entry's own loadout --------------------------------------------------------

HOWS = {"plain": ("claude-code", []), "cursor": ("cursor", ["--client", "cursor"]),
        "codex": ("codex", ["--client", "codex"]), "print": ("claude-code", ["--print"])}


@pytest.mark.parametrize("how", HOWS)
@pytest.mark.parametrize("name, message", [
    ("default", cli.INIT_CALLER_NOT_A_NAME), ("Admin", cli.INIT_CALLER_NOT_A_NAME),
    ("s21 spaced", cli.INIT_CALLER_NOT_A_NAME), (PRINCIPALS[0], cli.INIT_CALLER_A_PRODUCTS),
    (PRINCIPALS[0].upper(), cli.INIT_CALLER_A_PRODUCTS)])
def test_a_name_the_rule_refuses_is_refused_beside_an_entry_that_is_there_and_nothing_is_written(
        project, tmp_path, monkeypatch, capsys, how, name, message):
    put(HOWS[how][0], project, dict(ENTRY))
    snapshot = _snapshot(tmp_path)
    assert init(monkeypatch, *HOWS[how][1], f"--caller={name}") == 1
    assert _snapshot(tmp_path) == snapshot
    out, err = capsys.readouterr()
    assert out == "" and err == message + "\n"


@pytest.mark.parametrize("how", HOWS)
@pytest.mark.parametrize("loadout", ["analytics", "paid-media"])
def test_a_loadout_that_declares_its_own_caller_refuses_one_beside_an_entry_that_is_there(
        project, tmp_path, monkeypatch, capsys, how, loadout):
    put(HOWS[how][0], project, dict(ENTRY))
    snapshot = _snapshot(tmp_path)
    assert init(monkeypatch, *HOWS[how][1], "--loadout", loadout, f"--caller={NAME}") == 1
    assert _snapshot(tmp_path) == snapshot
    out, err = capsys.readouterr()
    assert out == "" and err == cli.INIT_CALLER_LOADOUT_HAS_ONE.format(loadout=loadout) + "\n"


@pytest.mark.parametrize("how", HOWS)
@pytest.mark.parametrize("named_by", ["env", "args"])
@pytest.mark.parametrize("loadout", ["analytics", "paid-media"])
def test_the_loadout_the_entry_itself_names_counts_as_well_as_the_flag(project, tmp_path, monkeypatch, capsys, how,
                                                                       named_by, loadout):
    """An entry made by `init --loadout analytics` has the caller that loadout declares, and a caller of the buyer's
    beside it is an entry the terminal route refuses (CALLER_NOT_DECLARED)."""
    entry = ({**ENTRY, "env": {"COREFORGED_LOADOUT": loadout, "COREFORGED_CALLER": "dam"}} if named_by == "env"
             else {**ENTRY, "args": ["run", "--loadout", loadout]})
    path, before = put(HOWS[how][0], project, entry)
    snapshot = _snapshot(tmp_path)
    assert init(monkeypatch, *HOWS[how][1], f"--caller={NAME}") == 1
    assert _snapshot(tmp_path) == snapshot and path.read_bytes() == before and not backups(path)
    out, err = capsys.readouterr()
    assert out == "" and err == cli.INIT_CALLER_LOADOUT_HAS_ONE.format(loadout=loadout) + "\n"


@pytest.mark.parametrize("client", [None, "cursor", "codex"])
def test_a_loadout_that_declares_no_caller_takes_one_in_the_entry_that_is_there(project, monkeypatch, client):
    shown = client or "claude-code"
    path, _ = put(shown, project, {**ENTRY, "env": {"COREFORGED_LOADOUT": "default"}})
    assert init(monkeypatch, *_client_args(client), "--caller", NAME) == 0
    assert entry_of(shown, path)["env"] == {"COREFORGED_LOADOUT": "default", "COREFORGED_CALLER": NAME}


# --- --print shows the entry as it would be ---------------------------------------------------------------------------

@pytest.mark.parametrize("client", CLIENTS)
def test_print_shows_the_entry_that_is_there_with_the_caller_set_and_writes_nothing(project, tmp_path, monkeypatch,
                                                                                    capsys, client):
    env = {"COREFORGED_LOADOUT": "default", "KEEP": "me"}
    extra = {} if client == "codex" else {"timeout": 20}  # a key init never writes, which the entry keeps
    path, before = put(client, project, {**ENTRY, "env": env, **extra})
    snapshot = _snapshot(tmp_path)
    assert init(monkeypatch, "--client", client, "--print", "--caller", NAME) == 0
    assert _snapshot(tmp_path) == snapshot and path.read_bytes() == before
    first, shown = capsys.readouterr().out.split("\n", 1)
    assert first == cli.INIT_PRINT_EXISTING.format(path=path)
    entry = (tomllib.loads(shown)["mcp_servers"]["coreforged"] if client == "codex"
             else json.loads(shown)[_key(client)]["coreforged"])
    assert entry == {**ENTRY, "env": {**env, "COREFORGED_CALLER": NAME}, **extra}


def test_print_shows_a_codex_entrys_other_keys_and_tables_as_they_are(project, monkeypatch, capsys):
    text = ('[mcp_servers.coreforged]\ncommand = "coreforged-mcp"\nargs = ["run", "--quiet"]\n'
            'startup_timeout_sec = 20\n'
            'enabled = true\nratio = 0.5\n"odd key" = "x"\n\n[mcp_servers.coreforged.env]\nKEEP = "me"\n\n'
            '[mcp_servers.coreforged.http_headers]\nX-Made-Up = "yes"\n')
    put("codex", project, {}, text)
    assert init(monkeypatch, "--client", "codex", "--print", "--caller", NAME) == 0
    shown = capsys.readouterr().out.split("\n", 1)[1]
    assert tomllib.loads(shown)["mcp_servers"]["coreforged"] == {
        "command": "coreforged-mcp", "args": ["run", "--quiet"], "startup_timeout_sec": 20, "enabled": True,
        "ratio": 0.5, "odd key": "x", "env": {"KEEP": "me", "COREFORGED_CALLER": NAME},
        "http_headers": {"X-Made-Up": "yes"}}


@pytest.mark.parametrize("client", CLIENTS)
def test_print_with_no_entry_there_shows_a_new_one_as_it_always_has(project, monkeypatch, capsys, client):
    assert init(monkeypatch, "--client", client, "--print", "--caller", NAME) == 0
    assert capsys.readouterr().out.split("\n", 1)[0] == cli.INIT_PRINT.format(path=_config(client, project))


@pytest.mark.parametrize("client", ["cursor", "codex"])
def test_print_with_a_file_it_cant_read_shows_a_new_entry_and_writes_nothing(project, tmp_path, monkeypatch, capsys,
                                                                              client):
    path, before = put(client, project, {}, "this isn't = = valid\n")
    snapshot = _snapshot(tmp_path)
    assert init(monkeypatch, "--client", client, "--print", "--caller", NAME) == 0
    assert _snapshot(tmp_path) == snapshot and path.read_bytes() == before
    assert capsys.readouterr().out.split("\n", 1)[0] == cli.INIT_PRINT.format(path=path)


@pytest.mark.parametrize("client", ["cursor", "codex"])
def test_print_of_an_entry_that_cant_be_edited_says_so_as_a_real_run_would(project, tmp_path, monkeypatch, capsys,
                                                                            client):
    text = f'{TABLE}env = {{ KEEP = "me" }}\n' if client == "codex" else WEIRD["an env that is a list"]
    path, before = put(client, project, {}, text)
    assert init(monkeypatch, "--client", client, "--print", "--caller", NAME) == 1
    assert path.read_bytes() == before
    out = capsys.readouterr().out
    assert out.startswith((cli.INIT_CALLER_CANT_EDIT_TOML if client == "codex" else cli.INIT_CALLER_CANT_EDIT)
                          .format(path=path))


# --- a JSON file is written back as init's merge writes one -----------------------------------------------------------

ONE = b'{\n  "mcpServers": {\n    "coreforged": {"command": "coreforged-mcp", "args": ["run"]}\n  }\n}'


def _written(project, original: bytes, monkeypatch) -> bytes:
    path = project / ".cursor" / "mcp.json"
    path.parent.mkdir(parents=True)
    path.write_bytes(original)
    assert init(monkeypatch, "--client", "cursor", "--caller", NAME) == 0
    return path.read_bytes()


def test_a_bom_is_kept(project, monkeypatch):
    after = _written(project, b"\xef\xbb\xbf" + ONE, monkeypatch)
    assert after.startswith(b"\xef\xbb\xbf{")
    assert json.loads(after.decode("utf-8-sig"))["mcpServers"]["coreforged"]["env"] == {"COREFORGED_CALLER": NAME}


@pytest.mark.parametrize("ending", [b"\n", b"\r\n", b""], ids=["LF", "CRLF", "none"])
def test_the_files_line_endings_and_its_final_newline_are_kept(project, monkeypatch, ending):
    after = _written(project, ONE.replace(b"\n", ending or b"\n") + ending, monkeypatch)
    assert after.endswith(b"}" + ending)
    if ending == b"\r\n":
        assert b"\n" not in after.replace(b"\r\n", b""), "every line ends as the file's did"
    assert json.loads(after)["mcpServers"]["coreforged"]["env"] == {"COREFORGED_CALLER": NAME}


@pytest.mark.parametrize("unit", ["    ", "\t", " "], ids=["four spaces", "tab", "one space"])
def test_the_files_indent_is_kept(project, monkeypatch, unit):
    original = json.dumps({"mcpServers": {"coreforged": ENTRY}}, indent=unit)
    after = _written(project, original.encode("utf-8"), monkeypatch).decode("utf-8")
    assert after == json.dumps(json.loads(after), indent=unit)
    assert json.loads(after)["mcpServers"]["coreforged"]["env"] == {"COREFORGED_CALLER": NAME}


def test_non_ascii_characters_stay_as_themselves(project, monkeypatch):
    original = '{\n  "title": "Café ☕",\n  "mcpServers": {"coreforged": {"command": "x", "args": ["run"]}}\n}'
    after = _written(project, original.encode("utf-8"), monkeypatch)
    assert "Café ☕".encode("utf-8") in after and b"\\u" not in after


def test_every_other_key_and_server_keeps_its_value_and_its_place(project, monkeypatch):
    original = {"z-first": 1, "mcpServers": {
        "b-other": OTHER, "coreforged": {"args": ["run"], "command": "x", "env": {"B": "1", "A": "2"}},
        "a-other": {"url": "http://example.test/mcp"}}, "a-last": [1, 2, 3]}
    after = json.loads(_written(project, json.dumps(original, indent=2).encode("utf-8"), monkeypatch))
    expected = json.loads(json.dumps(original))
    expected["mcpServers"]["coreforged"]["env"]["COREFORGED_CALLER"] = NAME
    assert after == expected
    assert list(after) == list(original) and list(after["mcpServers"]) == list(original["mcpServers"])
    assert list(after["mcpServers"]["coreforged"]["env"]) == ["B", "A", "COREFORGED_CALLER"]


# --- an entry or a file that can't be edited safely is left as it is --------------------------------------------------

WEIRD = {
    "an entry that is null": '{"mcpServers": {"coreforged": null}}',
    "an entry that is a string": '{"mcpServers": {"coreforged": "coreforged-mcp"}}',
    "an env that is a list": '{"mcpServers": {"coreforged": {"command": "x", "env": ["A=1"]}}}',
    "an env that is null": '{"mcpServers": {"coreforged": {"command": "x", "env": null}}}',
}


@pytest.mark.parametrize("what", WEIRD)
@pytest.mark.parametrize("client", [None, "cursor", "claude-desktop"])
def test_an_entry_that_is_no_table_or_whose_env_is_none_is_left_as_it_is_with_the_line_to_add(
        project, tmp_path, monkeypatch, capsys, client, what):
    shown = client or "claude-code"
    path, before = put(shown, project, {}, WEIRD[what])
    snapshot = _snapshot(tmp_path)
    assert init(monkeypatch, *_client_args(client), "--caller", NAME) == 1
    assert _snapshot(tmp_path) == snapshot and path.read_bytes() == before and not backups(path)
    assert capsys.readouterr().out == (cli.INIT_CALLER_CANT_EDIT.format(path=path) + "\n"
                                       + f'"COREFORGED_CALLER": "{NAME}"\n')


def test_a_file_with_comments_is_left_as_it_is_as_init_leaves_any_such_file(project, monkeypatch, capsys):
    path, before = put("zed", project, {}, '{\n  // the buyer\'s note\n  "context_servers": {"coreforged": {}},\n}\n')
    assert init(monkeypatch, "--client", "zed", "--caller", NAME) == 1
    assert path.read_bytes() == before and not backups(path)
    assert cli.INIT_NOT_PLAIN_JSON.format(path=path, key="context_servers") in capsys.readouterr().out


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows refuses to replace a read-only file")
@pytest.mark.parametrize("client", [None, "cursor", "codex"])
def test_a_read_only_file_is_left_as_it_is_with_nothing_beside_it_and_the_line_to_add(project, monkeypatch, capsys,
                                                                                      client):
    shown = client or "claude-code"
    path, before = put(shown, project, dict(ENTRY))
    path.chmod(stat.S_IREAD)
    try:
        status = init(monkeypatch, *_client_args(client), "--caller", NAME)
    finally:
        path.chmod(stat.S_IREAD | stat.S_IWRITE)
    assert status == 1 and path.read_bytes() == before
    assert sorted(child.name for child in path.parent.iterdir() if child.is_file()) == [path.name], "no copy, no temp"
    out = capsys.readouterr().out
    if shown == "codex":
        assert out == cli.INIT_CALLER_NOT_WRITTEN_TOML.format(path=path) + f"\n{LINE}\n"
    else:
        assert out == cli.INIT_CALLER_NOT_WRITTEN.format(path=path) + f'\n"COREFORGED_CALLER": "{NAME}"\n'


# --- a Codex config is edited line by line ----------------------------------------------------------------------------

def _codex(project, monkeypatch, text: str) -> tuple[str, int]:
    """init --caller on a Codex config holding ``text``: what the file holds after, and the exit status."""
    path, _ = put("codex", project, {}, text)
    status = init(monkeypatch, "--client", "codex", "--caller", NAME)
    return path.read_bytes().decode("utf-8"), status


def test_a_codex_entry_with_no_env_table_gets_one_at_the_end_and_the_rest_is_as_it_was(project, monkeypatch):
    before = f'# the buyer\'s note\nmodel = "made-up"\n\n{TABLE}\n[mcp_servers.later]\ncommand = "later"  # kept\n'
    after, status = _codex(project, monkeypatch, before)
    assert status == 0
    assert after == before + f"\n[mcp_servers.coreforged.env]\n{LINE}\n"


def test_a_codex_file_that_does_not_end_in_a_newline_gets_the_table_on_new_lines(project, monkeypatch):
    before = TABLE.rstrip("\n")
    after, status = _codex(project, monkeypatch, before)
    assert status == 0 and after == before + f"\n\n[mcp_servers.coreforged.env]\n{LINE}\n"


def test_a_codex_entry_written_with_dotted_keys_and_no_env_still_gets_the_table(project, monkeypatch):
    """TOML lets a header add a sub-table to a table that dotted keys defined."""
    before = 'mcp_servers.coreforged.command = "coreforged-mcp"\nmcp_servers.coreforged.args = ["run"]\n'
    after, status = _codex(project, monkeypatch, before)
    assert status == 0 and after == before + f"\n[mcp_servers.coreforged.env]\n{LINE}\n"
    assert tomllib.loads(after)["mcp_servers"]["coreforged"]["env"] == {"COREFORGED_CALLER": NAME}


def test_a_codex_env_table_gets_the_line_right_under_its_header_and_nothing_else_moves(project, monkeypatch):
    before = (f'{TABLE}\n# the env\n[mcp_servers.coreforged.env] # a note\nCOREFORGED_LOADOUT = "default"  # kept\n'
              f'KEEP = "me"\n\n[mcp_servers.later]\ncommand = "later"\n')
    after, status = _codex(project, monkeypatch, before)
    assert status == 0
    assert after == before.replace("# a note\n", f"# a note\n{LINE}\n")
    assert tomllib.loads(after)["mcp_servers"]["coreforged"]["env"] == {
        "COREFORGED_LOADOUT": "default", "KEEP": "me", "COREFORGED_CALLER": NAME}


@pytest.mark.parametrize("old_line", [f'COREFORGED_CALLER = "{OLD}"', f'"COREFORGED_CALLER" = "{OLD}"',
                                      f"'COREFORGED_CALLER'='{OLD}'", f'  COREFORGED_CALLER  =  "{OLD}"'])
def test_a_codex_caller_line_is_replaced_and_no_other_line_changes(project, monkeypatch, capsys, old_line):
    before = f'{TABLE}\n[mcp_servers.coreforged.env]\nKEEP = "me"\n{old_line}\nAFTER = "it"\n\n[mcp_servers.later]\n'
    after, status = _codex(project, monkeypatch, before)
    assert status == 0
    assert after == before.replace(old_line, LINE)
    said = cli.INIT_CALLER_CHANGED.format(caller=NAME, was=OLD, path=_config("codex", project))
    assert said in capsys.readouterr().out


def test_a_codex_files_crlf_line_endings_are_kept(project, monkeypatch):
    header = "[mcp_servers.coreforged.env]\r\n"
    before = f'{TABLE}\n[mcp_servers.coreforged.env]\nKEEP = "me"\n'.replace("\n", "\r\n")
    after, status = _codex(project, monkeypatch, before)
    assert status == 0 and after == before.replace(header, f"{header}{LINE}\r\n")
    assert "\n" not in after.replace("\r\n", "")
    no_env = TABLE.replace("\n", "\r\n")
    again, status = _codex(project, monkeypatch, no_env)
    assert status == 0 and again == no_env + f"\r\n{header}{LINE}\r\n"


def test_an_entry_written_by_init_itself_takes_a_caller_the_same_way(project, monkeypatch):
    assert init(monkeypatch, "--client", "codex", "--loadout", "default") == 0
    path = _config("codex", project)
    written = path.read_bytes().decode("utf-8")
    assert init(monkeypatch, "--client", "codex", "--caller", NAME) == 0
    assert path.read_bytes().decode("utf-8") == written.replace(
        "[mcp_servers.coreforged.env]\n", f"[mcp_servers.coreforged.env]\n{LINE}\n")
    assert entry_of("codex", path)["env"] == {"COREFORGED_LOADOUT": "default", "COREFORGED_CALLER": NAME}


NO_TABLE = {
    "an env that is an inline table": f'{TABLE}env = {{ KEEP = "me" }}\n',
    "an entry written as one inline table":
        '[mcp_servers]\ncoreforged = { command = "coreforged-mcp", args = ["run"], env = { KEEP = "me" } }\n',
    "keys written with dots and an env": 'mcp_servers.coreforged.command = "coreforged-mcp"\n'
                                         'mcp_servers.coreforged.args = ["run"]\n'
                                         'mcp_servers.coreforged.env.KEEP = "me"\n',
    "an env that is not a table": f'{TABLE}env = "KEEP=me"\n',
    "a header inside a multi-line string": f'{TABLE}\n[mcp_servers.coreforged.env]\nNOTE = """\n'
                                           f'[mcp_servers.coreforged.env]\n"""\nCOREFORGED_CALLER = "{OLD}"\n',
    "a caller line inside a multi-line string": f'{TABLE}\n[mcp_servers.coreforged.env]\nNOTE = """\n'
                                                f'COREFORGED_CALLER = "{OLD}"\n"""\n',
}


@pytest.mark.parametrize("what", NO_TABLE)
def test_a_codex_edit_that_would_not_read_back_as_the_same_entry_with_the_caller_is_never_written(
        project, tmp_path, monkeypatch, capsys, what):
    path, before = put("codex", project, {}, NO_TABLE[what])
    snapshot = _snapshot(tmp_path)
    assert init(monkeypatch, "--client", "codex", "--caller", NAME) == 1
    assert _snapshot(tmp_path) == snapshot and path.read_bytes() == before and not backups(path)
    assert capsys.readouterr().out == cli.INIT_CALLER_CANT_EDIT_TOML.format(path=path) + f"\n{LINE}\n"


# --- the way a buyer runs it ------------------------------------------------------------------------------------------

def test_as_a_process_init_caller_names_the_caller_in_the_entry_and_a_second_run_changes_nothing(tmp_path):
    home, project = home_of(tmp_path), project_of(tmp_path)
    first_run_done(home)
    first = run_cli(home, project, "init", "--loadout", "default")
    assert first.returncode == 0, first.stderr
    path = project / ".mcp.json"
    written = path.read_bytes()
    taken = run_cli(home, project, "init", f"--caller={NAME}")
    assert taken.returncode == 0, taken.stderr
    entry = json.loads(path.read_text(encoding="utf-8"))["mcpServers"]["coreforged"]
    assert entry == {**ENTRY, "env": {"COREFORGED_LOADOUT": "default", "COREFORGED_CALLER": NAME}}
    assert f"Added COREFORGED_CALLER ('{NAME}')" in taken.stdout and "already configured" not in taken.stdout
    [copy] = backups(path)
    assert copy.read_bytes() == written
    again = run_cli(home, project, "init", f"--caller={NAME}")
    assert again.returncode == 0 and "already has COREFORGED_CALLER set to" in again.stdout
    assert len(backups(path)) == 1


def test_as_a_process_a_refused_caller_beside_an_entry_that_is_there_exits_1_and_writes_nothing(tmp_path):
    home, project = home_of(tmp_path), project_of(tmp_path)
    first_run_done(home)
    assert run_cli(home, project, "init", "--loadout", "analytics").returncode == 0
    path = project / ".mcp.json"
    before = path.read_bytes()
    refused = run_cli(home, project, "init", f"--caller={NAME}")
    assert refused.returncode == 1 and refused.stdout == ""
    assert refused.stderr.strip() == cli.INIT_CALLER_LOADOUT_HAS_ONE.format(loadout="analytics")
    assert path.read_bytes() == before and not backups(path)
