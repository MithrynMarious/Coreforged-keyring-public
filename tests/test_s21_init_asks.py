# INTENT: code does end init's gave-up line with the banner's two paths, 'then restart the program you use to access your AI' (SW3-04, SW3-05), and say 'Restart the program you use to access your AI, so it loads the gateway.' after init writes (SW3-01); check expects 'restart Claude Code' in both; spec says his third batch (answer 1).
# INTENT: code does the banner's 'Next: in Claude Code, run coreforged-mcp init to add the gateway to your project, then restart the program you use to access your AI. In Claude Desktop, run coreforged-mcp init --client claude-desktop, then restart the program you use to access your AI: quit Claude Desktop completely and open it again.'; check expects 'then restart Claude Code. ... then quit Claude Desktop completely and open it again.'; spec says his third batch (2026-11-14), answer 1, SW3-05 (TWO_PATHS stays for the CLI's lines, which are Weld's)
"""UNBOXING-228 S-21, bullet 21: init asks which app, and the first-run banner names both paths (the rulings of
2026-10-19: "Name both paths", and the choice of where else Claude Code, Claude Desktop or both is asked: init).

- The banner ends with both paths, in its own highlights: in Claude Code, coreforged-mcp init; in Claude Desktop,
  coreforged-mcp init --client claude-desktop, ending as that command does. Each command is whole on its line, and
  every line stays within the banner.
- init with neither --client nor --print asks a person at a terminal (cfmcp_terminal._at_a_terminal, the consent gate's
  test) which app first: Enter or 1 does what init has always done, 2 what init --client claude-desktop does, and 3
  both, Claude Code's first, each with its own lines. An answer that isn't 1, 2 or 3 is asked once more. A second one,
  no answer in time and the end of input write nothing, exit 1 and print the line naming both commands, which is the
  banner's two paths. The answer is read as the consent gate reads its own: one line, in a thread, for a limited time.
- With no person at a terminal (piped input, an agent's shell, a test runner), nothing is asked and init does what it
  always did. --client and --print never ask, and a --caller init refuses stops it before anything is asked. --caller
  and --loadout mean what they always did on every path.
- The question, the line before it is asked again and the line init gives up with are named constants beside init's
  other lines, each marked DRAFT for the wording pass.

The terminal is faked as the consent gate's tests fake it: _at_a_terminal says whether a person is there, and
_ask_the_terminal answers each question with the next line given. Each run is init in this process, under a scratch home
that holds every client's machine-wide folder, in a scratch project; the runs with input piped in, or none, are a
child's, with nothing about the terminal faked. Every name, caller and path here is made up.
"""
import json
import os
import re
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

from checkout_fixtures import child_env
from terminal_fixtures import HASH_SEED, first_run_done

from coreforged_mcp import cfmcp_cli as cli
from coreforged_mcp import cfmcp_terminal as terminal
from coreforged_mcp import cfmcp_welcome as welcome

# The two paths, as the banner names them after "Next: " and as init's last line for a person who chose no app does.
BANNER_PATHS = ("In Claude Code, run coreforged-mcp init to add the gateway to your project, then restart the program you "
               "use to access your AI. In Claude Desktop, run coreforged-mcp init --client claude-desktop, then restart "
               "the program you use to access your AI: quit Claude Desktop completely and open it again.")
COMMANDS = ("coreforged-mcp init", "coreforged-mcp init --client claude-desktop")
CALLER = "ops@example.test"
# The flags init takes beside the question, each kept on every path.
FLAGS = {
    "no flags": (),
    "a loadout that declares its caller": ("--loadout", "analytics"),
    "a loadout and a caller": ("--loadout", "default", "--caller", CALLER),
}
# What a person types, and the apps each sets up: "code", Claude Code's .mcp.json; "desktop", Claude Desktop's config.
TYPED = {
    "Enter": ("\n", ("code",)),
    "Enter, in a Windows console": ("\r\n", ("code",)),
    "1": ("1\n", ("code",)),
    "2": ("2\r\n", ("desktop",)),
    "3": (" 3 \n", ("code", "desktop")),
}
WRONG = ["4\n", "0\n", "x\n", "12\n", "1 2\n", "one\n", "Claude Code\n", "\t\x1b[A\n"]


# --- a scratch machine, and init run in it ----------------------------------------------------------------------------

def machine(tmp_path: Path, monkeypatch, name: str = "machine") -> types.SimpleNamespace:
    """A scratch home and project, with each client's machine-wide folder in that home, and this process in the
    project. Fails before anything runs unless both files init can write here are in the scratch folder."""
    home, project = tmp_path / name / "home", tmp_path / name / "proj"
    home.mkdir(parents=True)
    project.mkdir(parents=True)
    for key, value in {"HOME": home, "USERPROFILE": home, "APPDATA": home / "AppData" / "Roaming",
                       "LOCALAPPDATA": home / "AppData" / "Local", "XDG_CONFIG_HOME": home / ".config",
                       "CODEX_HOME": home / ".codex"}.items():
        monkeypatch.setenv(key, str(value))
    monkeypatch.chdir(project)
    files = {"code": Path(cli._client_config_path("claude-code")), "desktop": Path(cli._claude_desktop_config())}
    for path in files.values():
        assert path.resolve().is_relative_to(tmp_path.resolve()), f"{path} isn't a scratch file"
    return types.SimpleNamespace(home=home, project=project, files=files)


def written(m) -> dict:
    """Each client's file init has written in machine ``m``, by app, as JSON."""
    return {app: json.loads(path.read_text(encoding="utf-8")) for app, path in m.files.items() if path.exists()}


def clear(m) -> None:
    for path in m.files.values():
        path.unlink(missing_ok=True)


def everything_in(tmp_path: Path) -> list:
    return sorted(str(path) for path in tmp_path.rglob("*"))


def init(monkeypatch, capsys, *argv: str) -> types.SimpleNamespace:
    """`coreforged-mcp init <argv>` in this process, as the console script runs it: its exit status and what it
    printed to stdout and stderr."""
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "--quiet", "init", *argv])
    capsys.readouterr()
    try:
        cli.main()
        code = 0
    except SystemExit as exit_:
        code = exit_.code
    said = capsys.readouterr()
    return types.SimpleNamespace(code=code, out=said.out, err=said.err)


def no_one_at_the_terminal(monkeypatch) -> None:
    async def never(prompt, wait):
        raise AssertionError(f"init asked {prompt!r} with no one at the terminal")

    monkeypatch.setattr(terminal, "_at_a_terminal", lambda: False)
    monkeypatch.setattr(terminal, "_ask_the_terminal", never)


def someone_at_the_terminal(monkeypatch, *answers) -> types.SimpleNamespace:
    """A person at the terminal, as the consent gate's tests fake one, who answers each question init asks with the next
    of ``answers``: a line, None for no line within the wait, or "" for the end of input. With no answers left, a
    question fails the test."""
    asked, waits, left = [], [], list(answers)

    async def ask(prompt, wait):
        asked.append(prompt)
        waits.append(wait)
        assert left, f"init asked {prompt!r} once more than it was answered"
        return left.pop(0)

    monkeypatch.setattr(terminal, "_at_a_terminal", lambda: True)
    monkeypatch.setattr(terminal, "_ask_the_terminal", ask)
    return types.SimpleNamespace(asked=asked, waits=waits)


# --- each answer ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("flags", FLAGS.values(), ids=FLAGS.keys())
@pytest.mark.parametrize("typed, apps", TYPED.values(), ids=TYPED.keys())
def test_each_answer_writes_and_says_what_plain_init_and_init_client_claude_desktop_do(tmp_path, monkeypatch, capsys,
                                                                                       typed, apps, flags):
    m = machine(tmp_path, monkeypatch)
    no_one_at_the_terminal(monkeypatch)
    today = {}
    for app, argv in (("code", flags), ("desktop", ("--client", "claude-desktop", *flags))):
        ran = init(monkeypatch, capsys, *argv)
        assert (ran.code, ran.err) == (0, ""), ran.err
        today[app] = (ran.out, written(m)[app])
        clear(m)
    person = someone_at_the_terminal(monkeypatch, typed)
    ran = init(monkeypatch, capsys, *flags)
    assert person.asked == [cli.INIT_WHICH_APP] and person.waits == [cli._INIT_WAIT_S]
    assert (ran.code, ran.err) == (0, ""), ran.err
    assert ran.out == "".join(today[app][0] for app in apps), "each app's own lines, Claude Code's first"
    assert written(m) == {app: today[app][1] for app in apps}


def test_three_sets_up_claude_desktop_even_when_claude_codes_half_is_refused_and_exits_1(tmp_path, monkeypatch, capsys):
    """An entry init can't edit safely: Claude Code's half leaves it as it is and says so, and Desktop's still runs."""
    m = machine(tmp_path, monkeypatch)
    entry = {"mcpServers": {"coreforged": {"command": "coreforged-mcp", "args": ["run"], "env": ["not", "a", "table"]}}}
    m.files["code"].write_text(json.dumps(entry), encoding="utf-8")
    someone_at_the_terminal(monkeypatch, "3\n")
    ran = init(monkeypatch, capsys, "--caller", CALLER)
    assert ran.code == 1
    assert ran.out.startswith(cli.INIT_CALLER_CANT_EDIT.format(path=m.files["code"]))
    assert cli.INIT_CLIENTS not in ran.out and ran.out.endswith(cli.INIT_RELOAD_DESKTOP + "\n")
    assert written(m)["code"] == entry
    assert written(m)["desktop"]["mcpServers"]["coreforged"]["env"] == {"COREFORGED_CALLER": CALLER}


# --- answers that choose no app ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("first", WRONG)
def test_an_answer_that_isnt_1_2_or_3_is_asked_once_more_and_the_second_answer_counts(tmp_path, monkeypatch, capsys,
                                                                                      first):
    m = machine(tmp_path, monkeypatch)
    person = someone_at_the_terminal(monkeypatch, first, "2\n")
    ran = init(monkeypatch, capsys)
    assert person.asked == [cli.INIT_WHICH_APP] * 2 and person.waits == [cli._INIT_WAIT_S] * 2
    assert (ran.code, ran.err) == (0, cli.INIT_WHICH_APP_AGAIN + "\n")
    assert set(written(m)) == {"desktop"} and ran.out.endswith(cli.INIT_RELOAD_DESKTOP + "\n")


# What init says on stderr before the line naming both commands: the line before it asks again, after a wrong answer,
# and the end of the question's line, which no Enter ended, when no line came.
NO_APP = {
    "two wrong answers": (["4\n", "x\n"], cli.INIT_WHICH_APP_AGAIN + "\n"),
    "two other wrong answers": (["Claude Desktop\n", "2 3\n"], cli.INIT_WHICH_APP_AGAIN + "\n"),
    "no answer in time": ([None], "\n"),
    "the end of input": ([""], "\n"),
    "a wrong answer, then none in time": (["4\n", None], cli.INIT_WHICH_APP_AGAIN + "\n\n"),
    "a wrong answer, then the end of input": (["4\n", ""], cli.INIT_WHICH_APP_AGAIN + "\n\n"),
}


@pytest.mark.parametrize("answers, before_the_line", NO_APP.values(), ids=NO_APP.keys())
def test_no_app_chosen_writes_nothing_exits_1_and_prints_the_line_naming_both_commands(tmp_path, monkeypatch, capsys,
                                                                                       answers, before_the_line):
    machine(tmp_path, monkeypatch)
    before = everything_in(tmp_path)
    person = someone_at_the_terminal(monkeypatch, *answers)
    ran = init(monkeypatch, capsys, "--loadout", "analytics")
    assert person.asked == [cli.INIT_WHICH_APP] * len(answers)
    assert (ran.code, ran.out) == (1, "")
    assert ran.err == before_the_line + cli.INIT_WHICH_APP_GAVE_UP + "\n"
    assert everything_in(tmp_path) == before, "nothing was written"
    assert all(command in cli.INIT_WHICH_APP_GAVE_UP for command in COMMANDS)


class _Stream:
    def __init__(self, fd: int):
        self._fd = fd

    def fileno(self) -> int:
        return self._fd


@pytest.mark.parametrize("typed", ["2\n", None, ""], ids=["a line", "no line in time", "the end of input"])
def test_init_reads_the_answer_as_the_consent_gate_reads_its_own(tmp_path, monkeypatch, capsys, typed):
    """The real read, from a pipe standing in for the terminal (_at_a_terminal alone is faked): the question on stderr,
    then one line, read in a thread, so the wait ends on time while the read goes on."""
    m = machine(tmp_path, monkeypatch)
    monkeypatch.setattr(terminal, "_at_a_terminal", lambda: True)
    monkeypatch.setattr(cli, "_INIT_WAIT_S", 0.3)
    read_end, write_end = os.pipe()
    try:
        monkeypatch.setattr(sys, "stdin", _Stream(read_end))
        if typed == "":
            os.close(write_end)
            write_end = None
        elif typed:
            os.write(write_end, typed.encode("utf-8"))
        started = time.monotonic()
        ran = init(monkeypatch, capsys)
        assert time.monotonic() - started < 5
    finally:
        if write_end is not None:
            os.close(write_end)  # the read a wait left behind ends at the end of input
        time.sleep(0.2)
        os.close(read_end)
    if typed:
        assert (ran.code, ran.err) == (0, cli.INIT_WHICH_APP) and set(written(m)) == {"desktop"}
    else:
        assert (ran.code, ran.out) == (1, "") and written(m) == {}
        assert ran.err == cli.INIT_WHICH_APP + "\n" + cli.INIT_WHICH_APP_GAVE_UP + "\n"


# --- no question ------------------------------------------------------------------------------------------------------

def test_with_no_one_at_the_terminal_init_asks_nothing_and_does_what_it_always_did(tmp_path, monkeypatch, capsys):
    m = machine(tmp_path, monkeypatch)
    no_one_at_the_terminal(monkeypatch)
    ran = init(monkeypatch, capsys)
    assert (ran.code, ran.err) == (0, "")
    assert ran.out == (f"Added CoreforgedMCP to {os.path.join(os.getcwd(), '.mcp.json')}\n"
                       "Restart the program you use to access your AI, so it loads the gateway.\n" + cli.INIT_CLIENTS + "\n")
    assert written(m) == {"code": {"mcpServers": {"coreforged": {"command": "coreforged-mcp", "args": ["run"]}}}}


@pytest.mark.parametrize("stdin", [{"input": "2\n"}, {"input": "3\n2\n"}, {"stdin": subprocess.DEVNULL}],
                         ids=["2 piped in", "3 and 2 piped in", "no input"])
def test_a_script_or_an_agents_shell_is_never_asked_and_init_writes_mcp_json_as_it_always_did(tmp_path, stdin):
    home, project = tmp_path / "home", tmp_path / "proj"
    project.mkdir()
    first_run_done(home)
    env = {"APPDATA": str(home / "AppData" / "Roaming"), "LOCALAPPDATA": str(home / "AppData" / "Local"),
           "XDG_CONFIG_HOME": str(home / ".config"), "CODEX_HOME": str(home / ".codex"),
           "PYTHONIOENCODING": "utf-8", "PYTHONHASHSEED": HASH_SEED}
    before = everything_in(home)
    ran = subprocess.run([sys.executable, "-m", "coreforged_mcp.cfmcp_cli", "init", "--loadout", "analytics"],
                         cwd=str(project), capture_output=True, text=True, encoding="utf-8", errors="replace",
                         timeout=240, env=child_env(home, **env), **stdin)
    assert (ran.returncode, ran.stderr) == (0, "")
    assert cli.INIT_WHICH_APP.strip() not in ran.stdout and ran.stdout.endswith(cli.INIT_CLIENTS + "\n")
    assert json.loads((project / ".mcp.json").read_text(encoding="utf-8")) == {"mcpServers": {"coreforged": {
        "command": "coreforged-mcp", "args": ["run"],
        "env": {"COREFORGED_LOADOUT": "analytics", "COREFORGED_CALLER": "dam"}}}}
    assert everything_in(home) == before, "no client's machine-wide file"


@pytest.mark.parametrize("argv", [("--client", "claude-code"), ("--client", "claude-desktop"), ("--print",),
                                  ("--client", "claude-desktop", "--print"), ("--client", "cursor", "--loadout",
                                                                               "analytics")])
def test_client_and_print_never_ask(tmp_path, monkeypatch, capsys, argv):
    machine(tmp_path, monkeypatch)
    person = someone_at_the_terminal(monkeypatch)
    ran = init(monkeypatch, capsys, *argv)
    assert (ran.code, ran.err, person.asked) == (0, "", [])


REFUSED = {
    "not a name": (("--caller", "default"), cli.INIT_CALLER_NOT_A_NAME),
    "a product's": (("--caller", "dam"), cli.INIT_CALLER_A_PRODUCTS),
    "beside a loadout that names its own": (("--loadout", "analytics", "--caller", CALLER),
                                            cli.INIT_CALLER_LOADOUT_HAS_ONE.format(loadout="analytics")),
}


@pytest.mark.parametrize("argv, refusal", REFUSED.values(), ids=REFUSED.keys())
def test_a_refused_caller_stops_init_before_anything_is_asked(tmp_path, monkeypatch, capsys, argv, refusal):
    machine(tmp_path, monkeypatch)
    before = everything_in(tmp_path)
    person = someone_at_the_terminal(monkeypatch)
    ran = init(monkeypatch, capsys, *argv)
    assert (ran.code, ran.out, ran.err, person.asked) == (1, "", refusal + "\n", [])
    assert everything_in(tmp_path) == before


# --- the banner -------------------------------------------------------------------------------------------------------

def banner_with(tmp_path, monkeypatch, plugins, use_color: bool) -> str:
    """The first-run banner as a gateway whose plugins folder holds ``plugins`` shows it, with no plugin of the
    buyer's."""
    folder = tmp_path / "plugins"
    for name in plugins:
        (folder / name).mkdir(parents=True, exist_ok=True)
        (folder / name / "plugin.json").write_text(json.dumps({"name": name}), encoding="utf-8")
    monkeypatch.setattr(welcome, "_PLUGIN_DIR", str(folder))
    monkeypatch.setattr(welcome, "_USER_PLUGIN_DIR", str(tmp_path / "no-plugins-of-the-buyers"))
    return welcome._build_welcome(use_color=use_color)


def plain(text: str) -> str:
    return re.sub(r"\033\[[0-9;]*m", "", text)


def after_the_box(banner: str) -> list[str]:
    """The banner's lines after its bottom bar, with no colour, up to its last line of text."""
    lines = plain(banner).split("\n")
    bars = [at for at, line in enumerate(lines) if set(line.strip()) <= {"═", "="} and line.strip()]
    return [line for line in lines[bars[-1] + 1:] if line.strip()]


PLUGINS = {"the KeyRing alone": ("keyring",), "none": (), "several": ("keyring", "paid-media")}


@pytest.mark.parametrize("plugins", PLUGINS.values(), ids=PLUGINS.keys())
def test_the_banner_ends_with_both_paths_naming_both_apps_and_both_commands(tmp_path, monkeypatch, plugins):
    said = " ".join(" ".join(after_the_box(banner_with(tmp_path, monkeypatch, plugins, False))).split())
    assert said == "Next: " + BANNER_PATHS[0].lower() + BANNER_PATHS[1:]


def test_the_banner_highlights_next_each_apps_name_and_each_command_as_it_highlights_its_others(tmp_path, monkeypatch):
    coloured = banner_with(tmp_path, monkeypatch, ("keyring",), True)
    white, cyan, reset = "\033[37;1m", "\033[36m", "\033[0m"
    for word in ("Next:", "Claude Code", "Claude Desktop"):
        assert coloured.count(f"{white}{word}{reset}") == 1, word
    for command in COMMANDS:
        assert coloured.count(f"{cyan}{command}{reset}") == 1, command
    assert plain(coloured) == banner_with(tmp_path, monkeypatch, ("keyring",), False)


def test_the_banners_last_lines_stay_within_it_and_each_command_is_whole_on_its_line(tmp_path, monkeypatch):
    banner = plain(banner_with(tmp_path, monkeypatch, ("keyring",), True))
    width = max(len(line) for line in banner.split("\n") if set(line.strip()) in ({"═"}, {"="}))
    paths = after_the_box(banner)
    assert len(paths) >= 2 and all(len(line) <= width and line.startswith("  ") for line in paths)
    for command in COMMANDS:
        assert any(command in line for line in paths), f"{command} is split across two lines"


def test_init_gives_up_with_the_banners_two_paths_and_desktops_half_ends_as_init_client_claude_desktop_does():
    assert cli.INIT_WHICH_APP_GAVE_UP.endswith(" " + BANNER_PATHS)
    reload = cli.INIT_RELOAD_DESKTOP.lower()
    assert "quit claude desktop completely" in reload and "open it again" in reload
    assert BANNER_PATHS.endswith("quit Claude Desktop completely and open it again.")


# --- the words --------------------------------------------------------------------------------------------------------

def test_the_question_and_its_two_lines_are_named_constants_beside_inits_others_each_under_a_comment_with_no_draft_mark():
    source = Path(cli.__file__).read_text(encoding="utf-8").replace("\r\n", "\n").split("\n")
    names = ("INIT_WHICH_APP", "INIT_WHICH_APP_AGAIN", "INIT_WHICH_APP_GAVE_UP")
    at = {name: next(n for n, line in enumerate(source) if line.startswith(name + " = ")) for name in names}
    reload_at = next(n for n, line in enumerate(source) if line.startswith("INIT_RELOAD_ZED = "))
    assert reload_at < at[names[0]] < at[names[1]] < at[names[2]] < reload_at + 20, "beside init's other lines"
    for name in names:
        above = source[at[name] - 1]
        assert above.startswith("# "), name  # a comment of one line or two
        assert "DRAFT" not in above + source[at[name] - 2], name
    assert cli.INIT_WHICH_APP == ("Set up the gateway for which app? 1. Claude Code (this project), 2. Claude Desktop, "
                                  "3. Both [1]: ")
