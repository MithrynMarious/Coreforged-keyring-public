# INTENT: code does R1 'Restart the program you use to access your AI, so CoreForged reads the new key. ...' and R4 'Then start the program that sends this key to Anthropic: coreforged-mcp keyring proxy anthropic'; check expects 'Restart the gateway so it reads the new key, launched with COREFORGED_CALLER=claude.' and 'Then start the proxy, the one route that sends this key: ...'; spec says his approval of 2026-11-14, entries R1 and R4 (R4: his answer to call (d), 'They can')
"""The Anthropic API key leaves the lab's .env file for the KeyRing: the intake of `keyring proxy anthropic`.

cfkr_anthropic_intake.py finds the .env file python-dotenv's load_dotenv() would find from the current folder, or takes
--env-file, and reads ANTHROPIC_API_KEY from it as python-dotenv reads it, or takes the key at intake's hidden prompt.
It stores the key encrypted under anthropic-api-key, granted to anthropic-proxy, through intake's own path, and reads
the ring back. Only then, and only on a yes, it takes the lines that set the key out of the file, through a temporary
file that os.replace puts in its place. git is asked about the file by its path, never the key.

Everything here is made under tmp_path: the lab's folders and files, a scratch ring (s45_fixtures.scratch_ring), and git
repositories that run the git installed here under a configuration of their own, with no repository above tmp_path. The
search for a .env never looks outside tmp_path, and each .env sits at least one folder below it. Every key is made up,
shaped like a real one.
"""
import argparse
import ast
import builtins
import getpass
import importlib
import importlib.util
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import types
from pathlib import Path
from typing import NamedTuple

import pytest
from dotenv import dotenv_values

import s45_fixtures as fx
from checkout_fixtures import child_env
from coreforged_mcp import cfmcp_consolidate as consolidate

if str(fx.PLUGIN) not in sys.path:
    sys.path.insert(0, str(fx.PLUGIN))

import cfkr_anthropic_intake as anthropic_intake  # noqa: E402
import cfkr_intake as intake  # noqa: E402

KEY_NAME, PROXY, HOST, VAR = "anthropic-api-key", "anthropic-proxy", "api.anthropic.com", "ANTHROPIC_API_KEY"
TYPE_IT = "Nothing was stored. To type or paste the key at a hidden prompt instead, run this again with --prompt."
ROTATE = "Rotate the key in the Anthropic console, then run this command again with the new key and --replace."
BOM = b"\xef\xbb\xbf"

# Each made-up value goes on in letters and digits that start with its mark, so a test can tell none of it came out.
MARK, OTHER_MARK, CANARY_MARK = "S116intake", "S116other", "S116canary"


def made_up(mark: str, prefix: str = "sk-ant-api03-", length: int = 103) -> str:
    """A made-up value ``length`` characters long: ``prefix``, then ``mark`` and letters and digits."""
    body = mark + "Rk4Tz8Wq2Ly6Hn0Vc3Xb7Mf5Gd1Js9Pa"
    return prefix + (body * (length // len(body) + 1))[:length - len(prefix)]


KEY = made_up(MARK)  # "sk-ant-api03-" and 90 letters and digits
OTHER_KEY = made_up(OTHER_MARK)  # another key, for a ring or a file that holds a different one
CANARY = made_up(CANARY_MARK)  # what ANTHROPIC_API_KEY holds in the environment, which is never read
needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git isn't installed here")


# --- the lab, the ring, git and the terminal -------------------------------------------------------------------------

class Git:
    """Every git command the intake runs, by the folder and arguments it gives _git, run by the git installed here."""

    def __init__(self, real):
        self.real = real
        self.calls = []

    def __call__(self, folder, *args):
        self.calls.append([folder, *args])
        return self.real(folder, *args)

    def text(self) -> str:
        return "\n".join(" ".join(call) for call in self.calls)


class Terminal:
    """The person at a real terminal: getpass gives what they type at the hidden prompt, and input what they answer."""

    def __init__(self):
        self.typed, self.answers, self.questions = [], [], []

    def getpass(self, prompt="Password: ", stream=None):
        if not self.typed:
            raise AssertionError("the hidden prompt was shown, but nothing was typed")
        return self.typed.pop(0)

    def input(self, question=""):
        self.questions.append(question)
        if not self.answers:
            raise AssertionError("a question was asked, but no answer was given")
        return self.answers.pop(0)


class Run(NamedTuple):
    rc: int
    out: str
    err: str


@pytest.fixture
def ring(monkeypatch, tmp_path):
    return fx.scratch_ring(monkeypatch, tmp_path / "home", caller=None)


@pytest.fixture
def git(monkeypatch, tmp_path):
    """git with no system or global settings, and no repository above tmp_path, its commands recorded."""
    config = tmp_path / "gitconfig"
    config.write_bytes(b"")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
        monkeypatch.delenv(name, raising=False)
    recorder = Git(anthropic_intake._git)
    monkeypatch.setattr(anthropic_intake, "_git", recorder)
    return recorder


@pytest.fixture
def lab(monkeypatch, tmp_path, ring, git):
    """The folder a lab's notebook runs in, tmp_path/work/lab, as the current folder: no terminal, no ANTHROPIC_API_KEY,
    and a search for a .env that never looks outside tmp_path."""
    folder = tmp_path / "work" / "lab"
    folder.mkdir(parents=True)
    monkeypatch.chdir(folder)
    monkeypatch.delenv(VAR, raising=False)
    monkeypatch.setattr(intake, "_stdin_is_terminal", lambda: False)
    monkeypatch.setattr(getpass, "getpass",
                        lambda *a, **k: pytest.fail("the hidden prompt was shown, with no terminal"))
    monkeypatch.setattr(builtins, "input", lambda *a: pytest.fail("a question was asked, with no terminal"))
    inside = os.path.normcase(str(tmp_path)) + os.sep
    real = anthropic_intake._is_file
    monkeypatch.setattr(anthropic_intake, "_is_file",
                        lambda path: os.path.normcase(os.path.abspath(path)).startswith(inside) and real(path))
    return folder


@pytest.fixture
def terminal(monkeypatch, lab):
    t = Terminal()
    monkeypatch.setattr(intake, "_stdin_is_terminal", lambda: True)
    monkeypatch.setattr(getpass, "getpass", t.getpass)
    monkeypatch.setattr(builtins, "input", t.input)
    return t


@pytest.fixture
def run(capsys):
    """The intake, as `keyring proxy anthropic --setup-only` runs it: (exit code, stdout, stderr)."""
    def go(env_file=None, env_var=VAR, prompt=False, remove_from_file=False, replace=False) -> Run:
        args = argparse.Namespace(env_file=None if env_file is None else str(env_file), env_var=env_var,
                                  prompt=prompt, remove_from_file=remove_from_file, replace=replace)
        try:
            rc, refusal = anthropic_intake.cmd_intake(args), ""
        except intake.IntakeError as e:
            rc, refusal = 1, f"error: {e}\n"
        seen = capsys.readouterr()
        return Run(rc, seen.out, seen.err + refusal)
    return go


@pytest.fixture
def cli(monkeypatch):
    """`coreforged-mcp ...` through the gateway's own entry, loaded fresh, with its welcome page stood in for and
    sys.path put back after. Returns the exit code."""
    monkeypatch.setattr(sys, "path", list(sys.path))
    spec = importlib.util.spec_from_file_location("_s116_intake_cli", fx.SRC / "cfmcp_cli.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    welcome = types.ModuleType("coreforged_mcp.cfmcp_welcome")
    welcome.show_welcome = lambda quiet=False: False
    monkeypatch.setitem(sys.modules, "coreforged_mcp.cfmcp_welcome", welcome)

    def go(*args) -> int:
        monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "--quiet", *args])
        try:
            module.main()
        except SystemExit as e:
            return e.code
        return 0
    return go


def env(folder: Path, data, name: str = ".env") -> Path:
    """A .env file of exactly these bytes: a str is written as UTF-8, with its line ends as given."""
    path = folder / name
    path.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
    return path


def stored(ring) -> dict:
    if not ring.store_path.exists():
        return {}
    return importlib.import_module("cfkr_crypto").decrypt_store(ring.store_path.read_text(encoding="utf-8"))


def no_key_anywhere(ring, git, *seen) -> None:
    """None of the made-up values in what the test saw, the ledger, the ring's plain files or any git command."""
    text = "\n".join([*seen, ring.ledger_text(), ring.plain_files(), git.text()])
    for mark in (MARK, OTHER_MARK, CANARY_MARK):
        assert mark not in text
    fx.assert_no_value(text, [KEY, OTHER_KEY, CANARY])


# --- the file ---------------------------------------------------------------------------------------------------------

def test_the_env_in_this_folder_is_read_and_its_path_printed(lab, ring, git, run):
    path = env(lab, f"{VAR}={KEY}\n")
    r = run()
    assert r.rc == 0, r.err
    assert f"reading {path}" in r.out.splitlines() and "NOTE:" not in r.out
    assert stored(ring) == {KEY_NAME: KEY}
    no_key_anywhere(ring, git, r.out, r.err)


def test_the_walk_takes_the_first_env_above_and_says_so_loudly(lab, ring, git, run):
    """The search load_dotenv() makes: this folder, then each one above it, and the first .env that is a file, so a
    folder named .env is passed over and a farther .env is never reached. A line of its own says the file is a parent
    folder's, and that its key is the one being taken, before anything is stored."""
    (lab / ".env").mkdir()
    near = env(lab.parent, f"# the course's settings\n{VAR}={KEY}\n")
    env(lab.parent.parent, f"{VAR}={OTHER_KEY}\n")
    r = run()
    assert r.rc == 0, r.err
    lines = r.out.splitlines()
    note = f"NOTE: the .env came from a parent folder, not this one: {near}. The key it holds is the one being taken."
    assert f"reading {near}" in lines and note in lines
    assert lines.index(note) < next(n for n, line in enumerate(lines) if line.startswith(f"added '{KEY_NAME}'"))
    assert stored(ring) == {KEY_NAME: KEY}
    no_key_anywhere(ring, git, r.out, r.err)


def test_a_parents_env_without_the_variable_is_named_as_loudly(terminal, lab, ring, git, run):
    above = env(lab.parent, "MODEL=claude\n")
    terminal.typed.append(KEY)
    r = run()
    assert r.rc == 0, r.err
    assert f"NOTE: the .env came from a parent folder, not this one: {above}." in r.out.splitlines()
    assert "The key it holds" not in r.out and stored(ring) == {KEY_NAME: KEY}


def test_env_file_names_the_file_and_no_other_is_read(lab, ring, git, run, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    named = env(elsewhere, f"{VAR}={KEY}\n", name="lab.env")
    here = env(lab, f"{VAR}={OTHER_KEY}\n")
    before = here.read_bytes()
    r = run(env_file=os.path.relpath(named, lab), remove_from_file=True)
    assert r.rc == 0, r.err
    assert f"reading {named}" in r.out.splitlines() and "NOTE:" not in r.out
    assert stored(ring) == {KEY_NAME: KEY}
    assert named.read_bytes() == b"" and here.read_bytes() == before
    no_key_anywhere(ring, git, r.out, r.err)


@pytest.mark.parametrize("make", ["nothing", "a folder"])
def test_env_file_must_be_a_file(lab, ring, git, run, make):
    target = lab / "named.env"
    if make == "a folder":
        target.mkdir()
    r = run(env_file=target)
    assert r.rc == 1
    assert (f"'{target}' is not a file; --env-file names the .env file that holds the key. Nothing was read or "
            "stored.") in r.err
    assert stored(ring) == {} and ring.ledger() == []


# --- reading the variable as python-dotenv does -----------------------------------------------------------------------

# Each a .env file that python-dotenv reads as setting ANTHROPIC_API_KEY to the key.
ACCEPTED = {
    "plain": f"{VAR}={KEY}\n",
    "export": f"export {VAR}={KEY}\n",
    "leading whitespace": f"   \t{VAR}={KEY}\n",
    "spaces around =": f"{VAR} = {KEY}\n",
    "tabs around =": f"{VAR}\t=\t{KEY}\n",
    "single quotes": f"{VAR}='{KEY}'\n",
    "double quotes": f'{VAR}="{KEY}"\n',
    "a comment after it": f"{VAR}={KEY}  # the lab's key\n",
    "whitespace after it": f"{VAR}={KEY}   \t\n",
    "quotes, then a comment": f"{VAR}='{KEY}' # the lab's key\n",
    "quotes, then a comment against them": f'{VAR}="{KEY}"#lab\n',
    "export, spaces, quotes and a comment": f'  export  {VAR} = "{KEY}"   # lab\n',
    "CRLF": f"A=1\r\n{VAR}={KEY}\r\nB=2\r\n",
    "no line end after it": f"A=1\n{VAR}={KEY}",
    "among comments, blank lines and other settings": f"# the lab\n\nOPENAI_API_KEY=sk-other\n{VAR}={KEY}\n\n# end\n",
    "a byte-order mark, the key on a later line": "﻿MODEL=claude\n" + f"{VAR}={KEY}\n",
    "the same value twice": f"{VAR}={KEY}\nA=1\nexport {VAR}='{KEY}'\n",
    "after another setting's quoted value over lines": f'CERT="line one\nline two"\n{VAR}={KEY}\n',
    "after a commented-out setting": f"# {VAR}=sk-ant-api03-old\n{VAR}={KEY}\n",
    "the name in single quotes, which python-dotenv reads too": f"'{VAR}'={KEY}\n",
}


@pytest.mark.parametrize("text", ACCEPTED.values(), ids=ACCEPTED.keys())
def test_each_form_gives_the_value_python_dotenv_gives(lab, text):
    path = env(lab, text)
    assert anthropic_intake._read_var(str(path), path.read_bytes(), VAR) == dotenv_values(path)[VAR] == KEY


@pytest.mark.parametrize("text", ACCEPTED.values(), ids=ACCEPTED.keys())
def test_each_form_is_stored_and_its_settings_leave_the_file(lab, ring, git, run, text):
    path = env(lab, text)
    r = run(remove_from_file=True)
    assert r.rc == 0, r.err
    assert stored(ring) == {KEY_NAME: KEY}
    assert MARK not in path.read_bytes().decode("utf-8") and VAR not in dotenv_values(path)
    no_key_anywhere(ring, git, r.out, r.err)


def test_a_byte_order_mark_is_read_past(lab):
    """python-dotenv keeps a UTF-8 byte-order mark as part of the first name, so a key on the first line of such a file
    is set under a name the SDK never reads. The reader reads past the mark: the file meant ANTHROPIC_API_KEY."""
    path = env(lab, "﻿" + f"{VAR}={KEY}\n")
    assert dotenv_values(path) == {"﻿" + VAR: KEY}
    assert dotenv_values(stream=io.StringIO(f"{VAR}={KEY}\n")) == {VAR: KEY}
    assert anthropic_intake._read_var(str(path), path.read_bytes(), VAR) == KEY


def test_a_line_inside_another_settings_quoted_value_is_no_setting(lab):
    path = env(lab, f'NOTES="paste it below\n{VAR}={KEY}\n"\nA=1\n')
    assert VAR not in dotenv_values(path)
    assert anthropic_intake._read_var(str(path), path.read_bytes(), VAR) is None


# Each a .env file the key isn't taken from, and the words that say why, {path} standing for the file's path. Every
# refusal names --prompt.
REFUSED = {
    "a quote that never closes": (f"{VAR}='{KEY}\nA=1\n", f"{VAR} on line 1 of '{{path}}' opens a quote that "
                                                          "doesn't close on that line."),
    "a quote that closes on a later line": (f'{VAR}="{KEY}\n"\n', f"{VAR} on line 1 of '{{path}}' opens a quote "
                                                                  "that doesn't close on that line."),
    "double quotes with a backslash": (f'A=1\n{VAR}="{KEY}\\n"\n', f"{VAR} on line 2 of '{{path}}' is in double "
                                                                   "quotes with a backslash, which python-dotenv reads "
                                                                   "as an escape."),
    "${, bare": (f"{VAR}=${{LAB_KEY}}\nLAB_KEY={KEY}\n", f"{VAR} on line 1 of '{{path}}' holds '${{', so "
                                                          "python-dotenv would fill it in from another variable."),
    "${, in single quotes": (f"{VAR}='{KEY}${{X}}'\n", f"{VAR} on line 1 of '{{path}}' holds '${{'"),
    "two different values": (f"{VAR}={KEY}\nA=1\n{VAR}={OTHER_KEY}\n", f"'{{path}}' sets {VAR} to different values, "
                                                                        "on lines 1 and 3."),
    "something after the closing quote": (f"{VAR}='{KEY}' and more\n", "python-dotenv can't read line 1 of "
                                                                       f"'{{path}}', where {VAR} is set."),
    "no = after the name": (f"A=1\n{VAR} {KEY}\n", f"python-dotenv can't read line 2 of '{{path}}', where {VAR} is "
                                                   "set."),
    "UTF-16": (f"{VAR}={KEY}\n".encode("utf-16"), f"'{{path}}' is not UTF-8 text, so {VAR} can't be read from it."),
    "an Admin key": (f"{VAR}={made_up(MARK, 'sk-ant-admin01-', 105)}\n", f"{VAR} in '{{path}}' is not a key the "
                                                                          "KeyRing takes: this is an Admin API key"),
    "a login token": (f"{VAR}={made_up(MARK, 'sk-ant-oat01-')}\n", "this is a Claude login token (it starts "
                                                                    "sk-ant-oat), not an API key."),
    "a key too short": (f"{VAR}={KEY[:39]}\n", "expected an Anthropic API key: one word of letters, digits"),
    "another provider's key": (f"{VAR}={made_up(MARK, 'sk-proj-')}\n", "expected an Anthropic API key"),
    "nothing after =": (f"{VAR}=\n", "expected an Anthropic API key"),
}


@pytest.mark.parametrize("data, words", REFUSED.values(), ids=REFUSED.keys())
def test_each_setting_it_cant_take_as_python_dotenv_does_is_refused_and_names_prompt(lab, ring, git, run, data,
                                                                                     words):
    path = env(lab, data)
    before = path.read_bytes()
    r = run(remove_from_file=True)
    assert r.rc == 1
    assert words.replace("{path}", str(path)) in r.err and TYPE_IT in r.err
    assert stored(ring) == {} and ring.ledger() == [] and path.read_bytes() == before and git.calls == []
    no_key_anywhere(ring, git, r.out, r.err)


# --- the hidden prompt ------------------------------------------------------------------------------------------------

def test_no_file_and_no_terminal_refuses_and_stores_nothing(lab, ring, git, run):
    r = run()
    assert r.rc == 1
    assert f"No .env file was found in {lab} or any folder above it, so the key is typed at a hidden prompt." in r.out
    assert ("error: the hidden prompt needs a person at a real terminal, and stdin here is not one" in r.err
            and "Nothing was read or stored." in r.err)
    assert stored(ring) == {} and ring.ledger() == [] and git.calls == []


def test_at_a_terminal_the_typed_key_is_stored(terminal, lab, ring, git, run):
    terminal.typed.append(f"  {KEY}\n")
    r = run()
    assert r.rc == 0, r.err
    assert "Paste or type your Anthropic API key (it starts sk-ant-api) for 'anthropic-api-key'" in r.out
    assert stored(ring) == {KEY_NAME: KEY}
    [line] = ring.ledger()
    assert (line["status"], line["via"]) == ("added", "prompt")
    assert terminal.questions == [] and git.calls == []
    no_key_anywhere(ring, git, r.out, r.err)


def test_a_typed_key_the_check_refuses_is_not_stored(terminal, lab, ring, git, run):
    terminal.typed.append(made_up(MARK, "sk-ant-admin01-", 105))
    r = run()
    assert r.rc == 1 and "this is an Admin API key" in r.err and "Nothing was stored." in r.err
    assert stored(ring) == {} and ring.ledger() == []
    no_key_anywhere(ring, git, r.out, r.err)


def test_a_file_without_the_variable_means_the_prompt(terminal, lab, ring, git, run):
    path = env(lab, "OPENAI_API_KEY=sk-other\n# no Anthropic key in here\n")
    before = path.read_bytes()
    terminal.typed.append(KEY)
    r = run(remove_from_file=True)
    assert r.rc == 0, r.err
    assert (f"{path} doesn't set {VAR}, so the key is typed at a hidden prompt. If the file names the key otherwise, "
            "run this again with --env-var NAME.") in r.out
    assert stored(ring) == {KEY_NAME: KEY} and path.read_bytes() == before
    assert git.calls == [], "the file never held the key, so git has nothing to say of it"


def test_env_var_reads_a_variable_of_another_name(lab, ring, git, run):
    path = env(lab, f"MODEL=claude\nLAB_KEY={KEY}\n")
    r = run(env_var="LAB_KEY", remove_from_file=True)
    assert r.rc == 0, r.err
    assert stored(ring) == {KEY_NAME: KEY} and path.read_bytes() == b"MODEL=claude\n"


def test_with_prompt_a_file_it_cant_read_is_no_refusal_and_its_lines_with_the_typed_key_still_go(terminal, lab, ring,
                                                                                                  git, run):
    path = env(lab, f"{VAR}={OTHER_KEY}\n{VAR}={KEY}\nA=1\n")
    assert run().rc == 1, "two different values, without --prompt"
    terminal.typed.append(KEY)
    r = run(prompt=True, remove_from_file=True)
    assert r.rc == 0, r.err
    assert stored(ring) == {KEY_NAME: KEY}
    assert path.read_bytes() == f"{VAR}={OTHER_KEY}\nA=1\n".encode("ascii")
    assert f"removed from the file: line 2 of {path}, which sets {VAR} to the key" in r.out
    no_key_anywhere(ring, git, r.out, r.err)


def test_a_key_inside_another_settings_value_is_never_cut_out_of_it(terminal, lab, ring, git, run):
    text = f'NOTES="paste it below\n{VAR}={KEY}\n"\nA=1\n'
    path = env(lab, text)
    terminal.typed.append(KEY)
    r = run(remove_from_file=True)
    assert r.rc == 0, r.err
    assert stored(ring) == {KEY_NAME: KEY} and path.read_bytes() == text.encode("ascii")
    assert f"nothing in {path} sets {VAR} to the key, so nothing was removed from it" in r.out
    assert f"The key still appears in {path} on line 2; remove it there by hand." in r.out


# --- the environment --------------------------------------------------------------------------------------------------

def test_the_environments_key_is_never_read_used_or_changed(lab, ring, git, run, monkeypatch):
    monkeypatch.setenv(VAR, CANARY)
    before = dict(os.environ)
    env(lab, f"{VAR}={KEY}\n")
    r = run(remove_from_file=True)
    assert r.rc == 0, r.err
    assert stored(ring) == {KEY_NAME: KEY}
    assert f"{VAR} is set in this environment too. With the key on the ring, it can be removed from there." in (
        r.out.splitlines())
    assert dict(os.environ) == before
    no_key_anywhere(ring, git, r.out, r.err)


def test_with_no_file_the_environments_key_is_no_fallback(lab, ring, git, run, monkeypatch):
    monkeypatch.setenv(VAR, CANARY)
    r = run()
    assert r.rc == 1 and "needs a person at a real terminal" in r.err
    assert stored(ring) == {} and ring.ledger() == []
    no_key_anywhere(ring, git, r.out, r.err)


def test_without_the_variable_in_the_environment_there_is_no_note(lab, ring, git, run):
    env(lab, f"{VAR}={KEY}\n")
    r = run()
    assert r.rc == 0 and "environment" not in r.out


def test_the_module_asks_the_environment_only_whether_a_name_is_in_it():
    tree = ast.parse(Path(anthropic_intake.__file__).read_text(encoding="utf-8"))
    environ = {id(node) for node in ast.walk(tree) if isinstance(node, ast.Attribute) and node.attr == "environ"}
    asked = {id(node.comparators[0]) for node in ast.walk(tree)
             if isinstance(node, ast.Compare) and [type(op) for op in node.ops] == [ast.In]}
    assert environ and environ <= asked
    called = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    assert not called & {"getenv", "putenv", "unsetenv", "environb", "getenvb"}


# --- storing it -------------------------------------------------------------------------------------------------------

def test_the_key_is_stored_encrypted_bound_granted_to_the_proxy_and_ledgered(lab, ring, git, run):
    env(lab, f"{VAR}={KEY}\n")
    r = run()
    assert r.rc == 0, r.err
    assert stored(ring) == {KEY_NAME: KEY} and MARK not in ring.store_path.read_text(encoding="utf-8")
    entry = json.loads((ring.dir / "secret_manifest.json").read_text(encoding="utf-8"))["secrets"][KEY_NAME]
    assert entry["service"] == "anthropic" and entry["hosts"] == [HOST] and "custom" not in entry
    assert json.loads((ring.dir / "permissions.json").read_text(encoding="utf-8"))[PROXY] == [KEY_NAME]
    [line] = ring.ledger()
    assert {k: line[k] for k in ("status", "agent", "secret", "service", "via", "grant")} == {
        "status": "added", "agent": "intake", "secret": KEY_NAME, "service": "anthropic", "via": "env-file",
        "grant": PROXY}
    assert str(lab) not in ring.ledger_text() and ".env" not in ring.ledger_text()
    lines = r.out.splitlines()
    assert f"added '{KEY_NAME}' in the KeyRing store (encrypted): {ring.store_path}" in lines
    assert f"granted '{KEY_NAME}' to '{PROXY}'" in lines and "read back from the ring: it holds the key" in lines
    assert ("bound to api.anthropic.com (service anthropic); it goes only in the x-api-key header of an Anthropic API "
            "request") in lines
    no_key_anywhere(ring, git, r.out, r.err)


def test_the_same_key_again_writes_nothing(lab, ring, git, run):
    env(lab, f"{VAR}={KEY}\n")
    assert run().rc == 0
    before = fx.snapshot(ring.dir)
    r = run()
    assert r.rc == 0, r.err
    assert f"'{KEY_NAME}' is already on the KeyRing with this key; nothing was written." in r.out.splitlines()
    assert fx.snapshot(ring.dir) == before and len(ring.ledger()) == 1


def test_a_different_key_on_the_ring_is_refused_without_replace_and_replaced_with_it(lab, ring, git, run, monkeypatch):
    monkeypatch.setattr(intake, "_gate_a_replace", lambda *a, **k: None)  # a person at a terminal types the key's name
    monkeypatch.setattr(intake, "_ask_typed", lambda *a, **k: None)  # and the typed answer the other commands ask for
    ring.write(store={KEY_NAME: OTHER_KEY})
    path = env(lab, f"{VAR}={KEY}\n")
    before = path.read_bytes()
    r = run(remove_from_file=True)
    assert r.rc == 1
    assert (f"'{path}' holds a different key from the ring's '{KEY_NAME}'. To put it on the ring in its place, run "
            "this again with --replace. Nothing was stored.") in r.err
    assert stored(ring) == {KEY_NAME: OTHER_KEY} and ring.ledger() == [] and path.read_bytes() == before
    r = run(remove_from_file=True, replace=True)
    assert r.rc == 0, r.err
    assert f"replaced '{KEY_NAME}' in the KeyRing store (encrypted): {ring.store_path}" in r.out.splitlines()
    assert stored(ring) == {KEY_NAME: KEY} and [e["status"] for e in ring.ledger()] == ["replaced"]
    assert path.read_bytes() == b""
    no_key_anywhere(ring, git, r.out, r.err)


def test_a_typed_key_different_from_the_rings_is_refused_without_replace(terminal, lab, ring, git, run):
    ring.write(store={KEY_NAME: OTHER_KEY})
    terminal.typed.append(KEY)
    r = run()
    assert r.rc == 1 and f"the key you typed is a different key from the ring's '{KEY_NAME}'" in r.err
    assert "--replace" in r.err and stored(ring) == {KEY_NAME: OTHER_KEY}
    no_key_anywhere(ring, git, r.out, r.err)


def consolidated(ring, lab, line: str) -> dict:
    """The ring consolidate writes from a .env holding ``line``: the value its own parser reads for ANTHROPIC_API_KEY,
    under anthropic-api-key, with its manifest entry and its template of grants, which give admin a "*" and the proxy
    nothing. Returns the grants."""
    source = env(lab.parent, line + "\n", name="consolidated.env")
    [(name, value)] = consolidate.parse_env(str(source))
    source.unlink()
    slot = consolidate.KeySlot(keyring_name=consolidate.to_keyring_name(name), service=consolidate.classify(name),
                               description=f"{name} from .env", sources=[(".env", name, consolidate.vhash(value))],
                               _value=value)
    assert (slot.keyring_name, slot.service) == (KEY_NAME, "anthropic")
    ring.write(store=consolidate.gen_secrets([slot]))
    (ring.dir / "secret_manifest.json").write_text(json.dumps(consolidate.gen_manifest([slot])), encoding="utf-8")
    grants = consolidate.gen_permissions_template([slot])
    (ring.dir / "permissions.json").write_text(json.dumps(grants), encoding="utf-8")
    return grants


def test_a_key_consolidate_stored_is_kept_and_given_the_proxys_own_grant(lab, ring, git, run):
    """consolidate's template gives admin a "*" and the proxy nothing, and a "*" not the proxy's own never reaches the
    key. The same key from the lab's .env writes the proxy's grant, with a ledger line of its own, and nothing else: the
    store keeps its value and the manifest its entry."""
    grants = consolidated(ring, lab, f"{VAR}={KEY}")
    assert grants["_admin"] == ["*"] and PROXY not in grants
    manifest = (ring.dir / "secret_manifest.json").read_bytes()
    path = env(lab, f"A=1\n{VAR}={KEY}\n")
    r = run(remove_from_file=True)
    assert r.rc == 0, r.err
    assert (f"'{KEY_NAME}' is already on the KeyRing with this key; granted it to '{PROXY}', which had no grant of its "
            "own for it.") in r.out.splitlines()
    assert "nothing was written" not in r.out and f"added '{KEY_NAME}'" not in r.out
    assert json.loads((ring.dir / "permissions.json").read_text(encoding="utf-8")) == {
        "_default": [], **grants, PROXY: [KEY_NAME]}
    assert stored(ring) == {KEY_NAME: KEY} and (ring.dir / "secret_manifest.json").read_bytes() == manifest
    [line] = ring.ledger()
    assert {k: line[k] for k in ("status", "agent", "secret", "service", "via", "grant")} == {
        "status": "granted", "agent": "intake", "secret": KEY_NAME, "service": "anthropic", "via": "env-file",
        "grant": PROXY}
    assert path.read_bytes() == b"A=1\n", "read back, then taken out of the file as ever"
    no_key_anywhere(ring, git, r.out, r.err)

    path.write_bytes(f"{VAR}={KEY}\n".encode("ascii"))
    before = fx.snapshot(ring.dir)
    r = run()
    assert f"'{KEY_NAME}' is already on the KeyRing with this key; nothing was written." in r.out.splitlines()
    assert fx.snapshot(ring.dir) == before and len(ring.ledger()) == 1


# Grants on a ring that holds the key: whether the proxy's principal has a grant of its own for it.
GRANTS = {
    "the proxy's own grant of the key": ({PROXY: [KEY_NAME]}, False),
    "the proxy's own star": ({PROXY: ["*"]}, False),
    "only _default's star": ({"_default": ["*"]}, True),
    "only _default's grant of the key": ({"_default": [KEY_NAME]}, True),
    "another caller's grant of the key": ({"claude": [KEY_NAME], "_admin": ["*"]}, True),
    "an entry of the proxy's own without the key": ({PROXY: ["cf-another-key"]}, True),
}


@pytest.mark.parametrize("grants, written", GRANTS.values(), ids=GRANTS.keys())
def test_only_a_grant_in_the_proxys_own_entry_counts_as_its_grant(lab, ring, git, run, grants, written):
    ring.write(store={KEY_NAME: KEY})
    (ring.dir / "permissions.json").write_text(json.dumps(grants), encoding="utf-8")
    env(lab, f"{VAR}={KEY}\n")
    before = fx.snapshot(ring.dir)
    r = run()
    assert r.rc == 0, r.err
    perms = json.loads((ring.dir / "permissions.json").read_text(encoding="utf-8"))
    if written:
        assert f"granted it to '{PROXY}', which had no grant of its own for it." in r.out
        assert KEY_NAME in perms[PROXY] and [e["status"] for e in ring.ledger()] == ["granted"]
        assert {holder: names for holder, names in perms.items() if holder not in (PROXY, "_default")} == {
            holder: names for holder, names in grants.items() if holder not in (PROXY, "_default")}
    else:
        assert f"'{KEY_NAME}' is already on the KeyRing with this key; nothing was written." in r.out.splitlines()
        assert fx.snapshot(ring.dir) == before and ring.ledger() == []
    assert stored(ring) == {KEY_NAME: KEY}


def test_a_value_consolidate_stored_that_fails_the_check_is_reported_and_nothing_is_written(lab, ring, git, run, monkeypatch):
    """consolidate's own parser keeps a comment after the value, so the ring can hold the key and the comment, which the
    check refuses. Nothing is written, the proxy's grant included, until --replace puts the key in its place."""
    monkeypatch.setattr(intake, "_gate_a_replace", lambda *a, **k: None)  # a person at a terminal types the key's name
    monkeypatch.setattr(intake, "_ask_typed", lambda *a, **k: None)  # and the typed answer the other commands ask for
    consolidated(ring, lab, f"{VAR}={KEY} # the lab's key")
    assert stored(ring)[KEY_NAME] != KEY
    before = fx.snapshot(ring.dir)
    path = env(lab, f"{VAR}={KEY} # the lab's key\n")
    r = run(remove_from_file=True)
    assert r.rc == 1
    assert (f"the ring's '{KEY_NAME}' is not an Anthropic API key the KeyRing takes: it was stored before the KeyRing "
            "checked that name. To put this key in its place, run this again with --replace. Nothing was stored.") in (
        r.err)
    assert fx.snapshot(ring.dir) == before and path.read_bytes() == f"{VAR}={KEY} # the lab's key\n".encode("ascii")
    no_key_anywhere(ring, git, r.out, r.err)
    r = run(remove_from_file=True, replace=True)
    assert r.rc == 0, r.err
    assert stored(ring) == {KEY_NAME: KEY} and path.read_bytes() == b""
    assert json.loads((ring.dir / "permissions.json").read_text(encoding="utf-8"))[PROXY] == [KEY_NAME]
    assert [e["status"] for e in ring.ledger()] == ["replaced"]
    no_key_anywhere(ring, git, r.out, r.err)


def test_a_value_stored_before_the_check_is_replaced_whatever_the_key(terminal, lab, ring, git, run, monkeypatch):
    monkeypatch.setattr(intake, "_gate_a_replace", lambda *a, **k: None)  # a person at a terminal types the key's name
    monkeypatch.setattr(intake, "_ask_typed", lambda *a, **k: None)  # and the typed answer the other commands ask for
    ring.write(store={KEY_NAME: f"{OTHER_MARK} held from before the name was declared"})
    terminal.typed.extend([KEY, KEY])
    r = run()
    assert r.rc == 1 and f"the ring's '{KEY_NAME}' is not an Anthropic API key the KeyRing takes" in r.err
    r = run(replace=True)
    assert r.rc == 0, r.err
    assert stored(ring) == {KEY_NAME: KEY} and [e["via"] for e in ring.ledger()] == ["prompt"]
    no_key_anywhere(ring, git, r.out, r.err)


# --- the read-back, and a yes before anything leaves the file --------------------------------------------------------

def test_with_no_flag_and_no_terminal_the_file_is_left_byte_for_byte(lab, ring, git, run):
    path = env(lab, f"A=1\r\n{VAR}={KEY}\r\n")
    before = path.read_bytes()
    r = run()
    assert r.rc == 0, r.err
    assert path.read_bytes() == before
    assert (f"The key is still in {path}. To remove it from the file, run this again with --remove-from-file."
            in r.out.splitlines())


@pytest.mark.parametrize("answer", ["n", "", "no", "N", "yes please"])
def test_at_a_terminal_anything_but_yes_leaves_the_file(terminal, lab, ring, git, run, answer):
    path = env(lab, f"{VAR}={KEY}\n")
    before = path.read_bytes()
    terminal.answers.append(answer)
    r = run()
    assert r.rc == 0, r.err
    assert terminal.questions == [f"Remove line 1 of {path}, which sets {VAR} to the key? [y/N] "]
    assert path.read_bytes() == before and f"left {path} as it was; the key is still in it" in r.out.splitlines()


@pytest.mark.parametrize("answer", ["y", "Y", "yes", " Yes "])
def test_at_a_terminal_a_yes_takes_the_line_out(terminal, lab, ring, git, run, answer):
    path = env(lab, f"A=1\n{VAR}={KEY}\nB=2\n")
    terminal.answers.append(answer)
    r = run()
    assert r.rc == 0, r.err
    assert path.read_bytes() == b"A=1\nB=2\n"
    assert f"removed from the file: line 2 of {path}, which sets {VAR} to the key" in r.out.splitlines()
    no_key_anywhere(ring, git, r.out, r.err, *terminal.questions)


def test_the_flag_takes_the_line_out_without_asking(lab, ring, git, run):
    path = env(lab, f"{VAR}={KEY}\nA=1\n")
    r = run(remove_from_file=True)
    assert r.rc == 0, r.err
    assert path.read_bytes() == b"A=1\n"
    assert "removed from the file" in r.out and "erased" not in r.out and "securely" not in r.out


@pytest.mark.parametrize("read_back", [lambda name: OTHER_KEY, lambda name: None, lambda name: KEY + " "],
                         ids=["another key", "nothing", "not the same bytes"])
def test_a_read_back_that_fails_takes_nothing_out_even_with_the_flag(lab, ring, git, run, monkeypatch, read_back):
    path = env(lab, f"{VAR}={KEY}\n")
    before = path.read_bytes()
    monkeypatch.setattr(anthropic_intake, "_stored", read_back)
    r = run(remove_from_file=True)
    assert r.rc == 1
    assert (f"reading '{KEY_NAME}' back from the ring did not give this key, so nothing was taken out of any file. "
            "Run this command again.") in r.err
    assert path.read_bytes() == before and git.calls == []
    no_key_anywhere(ring, git, r.out, r.err)


def test_a_store_that_cant_be_read_back_takes_nothing_out(lab, ring, git, run, monkeypatch):
    path = env(lab, f"{VAR}={KEY}\n")
    before = path.read_bytes()

    def unreadable(name):
        raise intake.IntakeError("the store could not be read")
    monkeypatch.setattr(anthropic_intake, "_stored", unreadable)
    r = run(remove_from_file=True)
    assert r.rc == 1 and "did not give this key, so nothing was taken out of any file" in r.err
    assert path.read_bytes() == before


# --- every other byte stays -------------------------------------------------------------------------------------------

LINE = f"{VAR}={KEY}".encode("ascii")

# (the file, the file once the key's lines are out), byte for byte.
KEPT = {
    "CRLF": (b"A=1\r\n" + LINE + b"\r\nB=2\r\n", b"A=1\r\nB=2\r\n"),
    "a byte-order mark, the key first": (BOM + LINE + b"\nA=1\n", BOM + b"A=1\n"),
    "a byte-order mark, the key last": (BOM + b"A=1\n" + LINE + b"\n", BOM + b"A=1\n"),
    "no final line end": (b"A=1\n" + LINE + b"\nB=2", b"A=1\nB=2"),
    "comments and blank lines": (b"# lab settings\n\n" + LINE + b"\n\n# end\n", b"# lab settings\n\n\n# end\n"),
    "other settings": (b'OPENAI_API_KEY="sk-other"\n' + LINE + b"\nexport MODEL=claude\n",
                       b'OPENAI_API_KEY="sk-other"\nexport MODEL=claude\n'),
    "mixed line ends": (b"A=1\r\n" + LINE + b"\nB=2\rC=3\r\n", b"A=1\r\nB=2\rC=3\r\n"),
    "another setting's value over lines": (b'CERT="one\r\ntwo"\r\n' + LINE + b"\r\n", b'CERT="one\r\ntwo"\r\n'),
    "only the key": (LINE + b"\n", b""),
    "a byte-order mark and only the key": (BOM + LINE, BOM),
    "the key's line last, with no line end": (b"A=1\n" + LINE, b"A=1\n"),
}


@pytest.mark.parametrize("before, after", KEPT.values(), ids=KEPT.keys())
def test_only_the_keys_line_comes_out_and_every_other_byte_stays(lab, ring, git, run, before, after):
    path = env(lab, before)
    r = run(remove_from_file=True)
    assert r.rc == 0, r.err
    assert path.read_bytes() == after
    no_key_anywhere(ring, git, r.out, r.err)


def test_a_repeated_setting_loses_every_copy(lab, ring, git, run):
    path = env(lab, f"{VAR}={KEY}\nA=1\nexport {VAR}='{KEY}'\nB=2\n{VAR} = \"{KEY}\" # again\n")
    r = run(remove_from_file=True)
    assert r.rc == 0, r.err
    assert path.read_bytes() == b"A=1\nB=2\n"
    assert f"removed from the file: lines 1, 3 and 5 of {path}, which set {VAR} to the key" in r.out.splitlines()


def test_the_key_left_in_a_comment_is_named_by_its_line_and_left_there(lab, ring, git, run):
    path = env(lab, f"# my key: {KEY}\n{VAR}={KEY}\nA=1\n")
    r = run(remove_from_file=True)
    assert r.rc == 0, r.err
    assert path.read_bytes() == f"# my key: {KEY}\nA=1\n".encode("ascii")
    assert f"The key still appears in {path} on line 1; remove it there by hand." in r.out.splitlines()
    no_key_anywhere(ring, git, r.out, r.err)


# --- no copy of the key left behind -----------------------------------------------------------------------------------

def test_no_copy_of_the_key_is_left_beside_the_file(lab, ring, git, run, tmp_path):
    path = env(lab, f"A=1\n{VAR}={KEY}\nB=2\n")
    (lab / "notebook.ipynb").write_bytes(b"{}")
    names = sorted(p.name for p in lab.iterdir())
    r = run(remove_from_file=True)
    assert r.rc == 0, r.err
    assert path.read_bytes() == b"A=1\nB=2\n" and sorted(p.name for p in lab.iterdir()) == names
    work = "\n".join(p.read_bytes().decode("utf-8", "replace") for p in (tmp_path / "work").rglob("*") if p.is_file())
    assert MARK not in work
    fx.assert_no_value(work, [KEY])


def test_a_refused_replace_leaves_the_file_as_it_was_and_no_temporary_file(lab, ring, git, run, monkeypatch):
    """On Windows an editor or a notebook that has the file open refuses os.replace with a PermissionError."""
    path = env(lab, f"{VAR}={KEY}\nA=1\n")
    before = path.read_bytes()
    real = os.replace

    def replace(src, dst, *a, **k):
        if os.path.normcase(os.fspath(dst)) == os.path.normcase(str(path)):
            raise PermissionError(13, "The process cannot access the file because another process is using it")
        return real(src, dst, *a, **k)
    monkeypatch.setattr(os, "replace", replace)
    r = run(remove_from_file=True)
    assert r.rc == 1
    assert (f"the key is on the ring, but it could not be removed from '{path}' (permission was refused; on Windows, "
            "an editor or a notebook that has the file open refuses it). The file is exactly as it was.") in r.err
    assert "--remove-from-file" in r.err
    assert path.read_bytes() == before and sorted(p.name for p in lab.iterdir()) == [".env"]
    assert stored(ring) == {KEY_NAME: KEY}
    no_key_anywhere(ring, git, r.out, r.err)


def test_a_write_that_fails_leaves_the_file_as_it_was_and_no_temporary_file(lab, ring, git, run, monkeypatch):
    path = env(lab, f"{VAR}={KEY}\nA=1\n")
    before = path.read_bytes()
    made, real_mkstemp, real_fsync = [], tempfile.mkstemp, os.fsync

    def mkstemp(*a, **k):
        fd, name = real_mkstemp(*a, **k)
        if os.path.dirname(name) == str(lab):
            made.append((fd, name))
        return fd, name

    def fsync(fd):
        if any(fd == ours for ours, _ in made):
            raise OSError(5, "Input/output error")
        return real_fsync(fd)
    monkeypatch.setattr(tempfile, "mkstemp", mkstemp)
    monkeypatch.setattr(os, "fsync", fsync)
    r = run(remove_from_file=True)
    assert r.rc == 1
    assert f"it could not be removed from '{path}' (OSError: Input/output error). The file is exactly as it was." in (
        r.err)
    assert made and not os.path.exists(made[0][1])
    assert path.read_bytes() == before and sorted(p.name for p in lab.iterdir()) == [".env"]


def test_a_file_with_a_second_name_is_left_whole(lab, ring, git, run):
    path = env(lab, f"{VAR}={KEY}\nA=1\n")
    before = path.read_bytes()
    try:
        os.link(path, lab / "copy.env")
    except OSError as e:
        pytest.skip(f"no hard links here: {e}")
    r = run(remove_from_file=True)
    assert r.rc == 1 and "has another name on this disk (a hard link), which would still hold the key" in r.err
    assert path.read_bytes() == (lab / "copy.env").read_bytes() == before


def test_a_link_is_never_replaced(lab, ring, git, run):
    target = env(lab.parent, f"{VAR}={KEY}\nA=1\n", name="real.env")
    before = target.read_bytes()
    try:
        os.symlink(target, lab / ".env")
    except (OSError, NotImplementedError) as e:
        pytest.skip(f"no symbolic links here: {e}")
    r = run(remove_from_file=True)
    assert r.rc == 1 and "is a link to another file, which would still hold the key" in r.err
    assert (lab / ".env").is_symlink() and target.read_bytes() == before
    assert stored(ring) == {KEY_NAME: KEY}, "read through the link, as load_dotenv reads it"


def test_a_path_that_lstat_calls_a_link_is_never_replaced(lab, ring, git, run, monkeypatch):
    """The same refusal where this machine can't make a symbolic link: os.lstat says the .env is one."""
    path = env(lab, f"{VAR}={KEY}\nA=1\n")
    before = path.read_bytes()
    real = os.lstat

    def lstat(p, *a, **k):
        if os.path.normcase(os.fspath(p)) == os.path.normcase(str(path)):
            return os.stat_result((stat.S_IFLNK | 0o777, 0, 0, 1, 0, 0, 0, 0, 0, 0))
        return real(p, *a, **k)
    monkeypatch.setattr(os, "lstat", lstat)
    r = run(remove_from_file=True)
    assert r.rc == 1
    assert (f"the key is on the ring, but '{path}' is a link to another file, which would still hold the key. Remove "
            "line 1 of the file it points to by hand.") in r.err
    assert path.read_bytes() == before and sorted(p.name for p in lab.iterdir()) == [".env"]


def test_a_file_that_changed_while_the_question_waited_is_left_as_it_is_now(terminal, lab, ring, git, run,
                                                                            monkeypatch):
    path = env(lab, f"{VAR}={KEY}\n")
    edited = f"{VAR}={KEY}\nA=edited meanwhile\n".encode("ascii")

    def answer(question):
        path.write_bytes(edited)
        return "y"
    monkeypatch.setattr(builtins, "input", answer)
    r = run()
    assert r.rc == 1
    assert (f"the key is on the ring, but '{path}' changed after it was read, so nothing was removed from it. Run this "
            "again with --remove-from-file.") in r.err
    assert path.read_bytes() == edited


@pytest.mark.skipif(os.name == "nt", reason="Windows keeps a read-only flag, not POSIX permission bits")
def test_the_files_permission_bits_are_kept(lab, ring, git, run):
    path = env(lab, f"{VAR}={KEY}\nA=1\n")
    os.chmod(path, 0o640)
    r = run(remove_from_file=True)
    assert r.rc == 0, r.err
    assert path.read_bytes() == b"A=1\n" and stat.S_IMODE(os.stat(path).st_mode) == 0o640


# --- git, asked by the file's path ------------------------------------------------------------------------------------

def git_run(folder: Path, *args: str) -> None:
    """A git command of the test's own, for setting a repository up, with a made-up name on its commits."""
    subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True, timeout=60,
                   env=child_env(GIT_AUTHOR_NAME="s116", GIT_AUTHOR_EMAIL="s116@example.test",
                                 GIT_COMMITTER_NAME="s116", GIT_COMMITTER_EMAIL="s116@example.test"))


def asked_by_the_path_alone(git, path: Path, ring, *seen) -> None:
    folder = str(path.parent)
    assert [call[1:] for call in git.calls] == [
        ["rev-parse", "--show-toplevel"], ["--literal-pathspecs", "ls-files", "--error-unmatch", "--", ".env"],
        ["--literal-pathspecs", "log", "--all", "-n", "1", "--format=%H", "--", ".env"],
        ["check-ignore", "-q", "--", ".env"]]
    assert all(call[0] == folder for call in git.calls)
    assert not any(arg.startswith("-S") for call in git.calls for arg in call)
    no_key_anywhere(ring, git, *seen)


@needs_git
def test_a_file_git_tracks_has_the_key_in_its_history_so_the_key_is_rotated(lab, ring, git, run):
    work = lab.parent
    git_run(work, "init", "-q")
    path = env(lab, f"{VAR}={KEY}\nA=1\n")
    git_run(work, "add", "--", "lab/.env")
    git_run(work, "commit", "-q", "-m", "the lab")
    r = run(remove_from_file=True)
    assert r.rc == 0, r.err
    assert f"git tracks {path}, so git still has the key in its history, whatever the file holds now. {ROTATE}" in (
        r.out.splitlines())
    asked_by_the_path_alone(git, path, ring, r.out, r.err)


@needs_git
def test_a_file_git_committed_and_then_untracked_still_has_the_key_in_its_history(lab, ring, git, run):
    work = lab.parent
    git_run(work, "init", "-q")
    path = env(lab, f"{VAR}={KEY}\nA=1\n")
    git_run(work, "add", "--", "lab/.env")
    git_run(work, "commit", "-q", "-m", "the lab")
    git_run(work, "rm", "-q", "--cached", "--", "lab/.env")
    git_run(work, "commit", "-q", "-m", "untrack the lab's settings")
    r = run(remove_from_file=True)
    assert r.rc == 0, r.err
    assert (f"git has committed {path} before, so git still has the key in its history, whatever the file holds now. "
            f"{ROTATE}") in r.out.splitlines()
    asked_by_the_path_alone(git, path, ring, r.out, r.err)


@needs_git
def test_a_file_git_ignores_and_never_committed_needs_no_rotation(lab, ring, git, run):
    work = lab.parent
    git_run(work, "init", "-q")
    (work / ".gitignore").write_bytes(b".env\n")
    path = env(lab, f"{VAR}={KEY}\n")
    r = run(remove_from_file=True)
    assert r.rc == 0, r.err
    assert (f"git ignores {path} and has never committed it, so git's history of this file is clean: no rotation is "
            "needed.") in r.out.splitlines()
    assert "Rotate" not in r.out
    asked_by_the_path_alone(git, path, ring, r.out, r.err)


@needs_git
def test_a_file_git_neither_tracks_nor_ignores_is_clean_and_should_be_ignored(lab, ring, git, run):
    work = lab.parent
    git_run(work, "init", "-q")
    path = env(lab, f"{VAR}={KEY}\n")
    r = run()
    assert r.rc == 0, r.err
    assert (f"git has never committed {path}, so its history is clean. Add the file to .gitignore to keep it that way."
            in r.out.splitlines())
    assert "Rotate" not in r.out
    asked_by_the_path_alone(git, path, ring, r.out, r.err)


@needs_git
def test_a_name_git_could_read_as_a_pattern_is_matched_as_it_is(lab, ring, git, run):
    """lab[1].env, read as a pattern, would match lab1.env, which git tracks; the file itself git has never seen."""
    work = lab.parent
    git_run(work, "init", "-q")
    (lab / "lab1.env").write_bytes(b"MODEL=claude\n")
    git_run(work, "add", "--", "lab/lab1.env")
    git_run(work, "commit", "-q", "-m", "the model")
    path = env(lab, f"{VAR}={KEY}\n", name="lab[1].env")
    r = run(env_file=path, remove_from_file=True)
    assert r.rc == 0, r.err
    assert (f"git has never committed {path}, so its history is clean. Add the file to .gitignore to keep it that way."
            in r.out.splitlines())


@needs_git
def test_outside_any_repository_there_is_no_note(lab, ring, git, run):
    path = env(lab, f"{VAR}={KEY}\n")
    r = run(remove_from_file=True)
    assert r.rc == 0, r.err
    assert git.calls == [[str(lab), "rev-parse", "--show-toplevel"]]
    assert not [line for line in r.out.splitlines() if line.startswith("git ")]
    assert path.read_bytes() == b""


def test_without_git_there_is_no_note(lab, ring, git, run, monkeypatch):
    monkeypatch.setattr(git, "real", lambda folder, *args: None)
    env(lab, f"{VAR}={KEY}\n")
    r = run(remove_from_file=True)
    assert r.rc == 0, r.err
    assert len(git.calls) == 1 and not [line for line in r.out.splitlines() if line.startswith("git ")]


def test_a_git_that_cant_answer_is_never_taken_for_a_clean_history(lab, ring, git, run, monkeypatch):
    answers = {"rev-parse": (0, "top\n"), "ls-files": (128, ""), "log": (0, ""), "check-ignore": (1, "")}
    monkeypatch.setattr(git, "real", lambda folder, *args: answers[next(a for a in args if not a.startswith("-"))])
    path = env(lab, f"{VAR}={KEY}\n")
    r = run(remove_from_file=True)
    assert r.rc == 0, r.err
    assert (f"git couldn't say whether it has ever committed {path}. If it has, git still has the key: {ROTATE}"
            in r.out.splitlines())


# --- the command line -------------------------------------------------------------------------------------------------

def test_the_command_with_setup_only_stores_the_key_and_prints_none_of_it(lab, ring, git, cli, capsys):
    named = env(lab.parent, f"{VAR}={KEY}\n", name="lab.env")
    assert cli("keyring", "proxy", "anthropic", "--setup-only", "--env-file", str(named)) == 0
    seen = capsys.readouterr()
    assert stored(ring) == {KEY_NAME: KEY} and f"reading {named}" in seen.out.splitlines()
    assert [e["via"] for e in ring.ledger()] == ["env-file"]
    no_key_anywhere(ring, git, seen.out, seen.err)


def test_the_command_takes_the_key_out_of_the_file_with_the_flag(lab, ring, git, cli, capsys):
    path = env(lab, f"A=1\n{VAR}={KEY}\n")
    assert cli("keyring", "proxy", "anthropic", "--setup-only", "--remove-from-file") == 0
    seen = capsys.readouterr()
    assert path.read_bytes() == b"A=1\n" and stored(ring) == {KEY_NAME: KEY}
    no_key_anywhere(ring, git, seen.out, seen.err)


def test_without_setup_only_the_command_says_serving_isnt_in_this_build(lab, ring, git, cli, capsys):
    env(lab, f"{VAR}={KEY}\n")
    assert cli("keyring", "proxy", "anthropic") == 2
    seen = capsys.readouterr()
    assert seen.err.splitlines() == [
        "error: serving isn't in this build yet. The key is on the KeyRing; --setup-only ends the command there."]
    assert stored(ring) == {KEY_NAME: KEY}
    no_key_anywhere(ring, git, seen.out, seen.err)


def test_a_refusal_exits_1_with_its_message(lab, ring, git, cli, capsys):
    assert cli("keyring", "proxy", "anthropic", "--setup-only") == 1
    assert capsys.readouterr().err.startswith("error: the hidden prompt needs a person at a real terminal")
    assert stored(ring) == {}


@pytest.mark.parametrize("flag", ["--port", "--cap-tokens", "--cap-messages", "--max-tokens-ceiling"])
def test_the_proxys_numbers_are_whole_numbers_above_zero(lab, ring, git, cli, capsys, flag):
    for bad, why in (("0", "0 is not above zero"), ("-3", "-3 is not above zero"),
                     ("1.5", "'1.5' is not a whole number"), ("lots", "'lots' is not a whole number")):
        assert cli("keyring", "proxy", "anthropic", "--setup-only", flag, bad) == 2
        assert f"argument {flag}: {why}" in capsys.readouterr().err
    assert stored(ring) == {}
    env(lab, f"{VAR}={KEY}\n")
    assert cli("keyring", "proxy", "anthropic", "--setup-only", flag, "8080") == 0
    assert stored(ring) == {KEY_NAME: KEY}


def test_proxy_needs_a_service(lab, ring, git, cli, capsys):
    assert cli("keyring", "proxy") == 2
    assert "anthropic" in capsys.readouterr().err


# --- keyring add's last words for the Anthropic key -------------------------------------------------------------------

PROXY_LINE = "Then start the program that sends this key to Anthropic: coreforged-mcp keyring proxy anthropic"


def test_keyring_add_of_the_anthropic_key_ends_with_how_to_start_the_proxy(terminal, ring, cli, capsys):
    terminal.typed.append(KEY)
    assert cli("keyring", "add", KEY_NAME, "--prompt", "--grant", PROXY) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[-1] == PROXY_LINE and "Restart the gateway" not in out
    assert stored(ring) == {KEY_NAME: KEY}


def test_keyring_add_of_the_anthropic_key_from_a_file_says_to_delete_it_then_start_the_proxy(lab, ring, cli, capsys):
    source = env(lab.parent, KEY, name="key.txt")
    assert cli("keyring", "add", KEY_NAME, "--from-file", str(source), "--grant", PROXY) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[-2:] == [f"Delete the source file, which still holds the key: {source}", PROXY_LINE]
    assert "Restart the gateway" not in out


def test_keyring_add_of_any_other_name_ends_as_it_always_has(terminal, lab, ring, cli, capsys):
    terminal.typed.append("s116-a-plain-value")
    assert cli("keyring", "add", "s116-plain-name", "--prompt", "--grant", "claude") == 0
    assert capsys.readouterr().out.splitlines()[-1] == (
        "CoreForged reads the KeyRing on every call, so a gateway that already runs as the caller claude has the new key now. It sees the key only when it runs as that caller, which COREFORGED_CALLER names (or KEYRING_DEFAULT_CALLER, when COREFORGED_CALLER isn't set); to set it, run coreforged-mcp init --caller claude and restart the program you use to access your AI.")
    source = env(lab.parent, "s116-another-plain-value", name="value.txt")
    assert cli("keyring", "add", "s116-other-name", "--from-file", str(source), "--grant", "claude") == 0
    assert capsys.readouterr().out.splitlines()[-2:] == [
        "CoreForged reads the KeyRing on every call, so a gateway that already runs as the caller claude has the new key now. It sees the key only when it runs as that caller, which COREFORGED_CALLER names (or KEYRING_DEFAULT_CALLER, when COREFORGED_CALLER isn't set); to set it, run coreforged-mcp init --caller claude and restart the program you use to access your AI.",
        f"Then delete the source file: {source}"]
