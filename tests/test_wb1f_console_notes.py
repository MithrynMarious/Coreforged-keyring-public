"""wb1e's notes: a stdout that passes os.isatty without being the console, two hints that put a value from outside in a command, and
five docstrings that claim more than the code does.

INTENT: code does: writes the question with input() whenever os.isatty says stdout is a terminal, which it says for NUL on Windows and
for any other terminal, and decides nothing about stderr, so a plain redirect (`< CONIN$ > NUL`) shows the question where the person at
the console can't see it; opens /dev/tty, the controlling terminal, instead of the terminal stdin is; puts a license record's product
and a secret's name into a command unchecked; and describes five behaviours more strongly than it has them; check expects: none pins
these (the console tests supply the seam os.isatty and never try a real NUL, and the docstring test is a list of phrases); spec says:
CipherWard's W1 to W4 on wb1e: the question appears on the console the answer is read from whatever stdout is, and where that console
can't be opened nothing is asked; a product or a name goes into a command only as a plain word; and a docstring says only what the
code does.

Every test runs under a scratch HOME with invented values only.
"""
import io
import json
import os
import subprocess
import sys
import types
import uuid
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
PLUGIN = SRC / "coreforged_mcp" / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_intake as intake  # noqa: E402
import cfkr_remove  # noqa: E402
import cfkr_server  # noqa: E402
from coreforged_mcp import cfmcp_consolidate, cfmcp_terminal  # noqa: E402
from remove_console import a_person_at_the_terminal_for_remove  # noqa: E402,F401  (a person at the terminal, for the one removal here)
from test_keyring_gates_last import file_backend, home, ring  # noqa: E402,F401  (the KeyRing fixtures these tests share)
import real_console  # noqa: E402  (COREFORGED_REQUIRE_CONSOLE=1: a console that could not be made fails the test)
from checkout_fixtures import child_env  # noqa: E402

WINDOWS = os.name == "nt"


def _said(thing):
    return " ".join((thing.__doc__ or "").split())


class _Console:
    """The console the answer comes from, open for writing."""

    def __init__(self):
        self.text = ""

    def write(self, text):
        self.text += text

    def flush(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _Stream(io.StringIO):
    """A stream that has a file descriptor, as the process's own stdin, stdout and stderr have."""

    def __init__(self, fd, text=""):
        super().__init__(text)
        self._fd = fd

    def fileno(self):
        return self._fd


def _own_streams(monkeypatch):
    """The process's own stdin, stdout and stderr, as the seams see them: the same objects as sys.__stdin__ and the rest. Called in the
    test itself, since pytest puts its capture back on sys.stdout and sys.stderr when a test's call begins."""
    streams = {"stdin": _Stream(0, "k1\n"), "stdout": _Stream(1), "stderr": _Stream(2)}
    for name, stream in streams.items():
        monkeypatch.setattr(sys, name, stream)
        monkeypatch.setattr(sys, f"__{name}__", stream)
    return streams


# --- W1: the question shows on the console the answer is read from, whatever stdout is ---

_NUL_CHILD = r'''
import json, sys
sys.path.insert(0, @PLUGIN@); sys.path.insert(0, @SRC@)
import cfkr_intake as intake
from coreforged_mcp import cfmcp_terminal


class Console:
    def __init__(self):
        self.text = ""

    def write(self, text):
        self.text += text

    def flush(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


console = Console()
intake._stdin_is_terminal = lambda: True
cfmcp_terminal._dropped_before_asking = lambda: None
intake._console_writer = lambda: console
answer = intake._console_answer("Type k1: ")
with open(@RESULT@, "w", encoding="utf-8") as f:
    json.dump({"answer": answer, "console": console.text}, f)
'''


def _filled(template, **values):
    for key, value in values.items():
        template = template.replace(f"@{key}@", repr(str(value)))
    return template


def test_a_child_whose_stdout_is_a_real_nul_still_has_its_question_written_to_the_console(tmp_path):
    result = tmp_path / "result.json"
    code = _filled(_NUL_CHILD, PLUGIN=PLUGIN, SRC=SRC, RESULT=result)
    with open(tmp_path / "err.txt", "wb") as err:
        done = subprocess.run([sys.executable, "-c", code], input=b"k1\n", stdout=subprocess.DEVNULL, stderr=err, env=child_env(), timeout=120)
    said = (tmp_path / "err.txt").read_text(errors="replace")
    assert done.returncode == 0 and result.exists(), said
    child = json.loads(result.read_text(encoding="utf-8"))
    assert child == {"answer": "k1", "console": "Type k1: "}, (child, said)


@pytest.mark.skipif(not WINDOWS, reason="NUL passes os.isatty on Windows only")
def test_a_real_nul_passes_isatty_and_is_still_not_a_console_output():
    with open(os.devnull, "w") as nul:
        assert os.isatty(nul.fileno()), "os.isatty is true for NUL here, which is the trap"
        assert intake._windows_console_output(nul.fileno()) is False
        assert intake._output_shows_on_the_console(nul.fileno()) is False
    reader, writer = os.pipe()
    try:
        assert intake._output_shows_on_the_console(writer) is False
    finally:
        os.close(reader)
        os.close(writer)


@pytest.mark.skipif(not WINDOWS, reason="the docstring speaks of Windows")
def test_the_stdout_hides_docstring_is_true_of_a_real_nul(tmp_path):
    """_stdout_hides_the_console says a stdout sent to NUL gives False. Run it in a child whose stdout is a real NUL."""
    code = _filled("import sys; sys.path.insert(0, @PLUGIN@); import cfkr_intake as i; "
                   "open(@RESULT@, 'w').write(repr(i._stdout_hides_the_console()))", PLUGIN=PLUGIN, RESULT=tmp_path / "r.txt")
    subprocess.run([sys.executable, "-c", code], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=child_env(), timeout=120)
    assert (tmp_path / "r.txt").read_text() == "False"
    assert "NUL" in _said(intake._stdout_hides_the_console) and "gives False" in _said(intake._stdout_hides_the_console)


@pytest.mark.parametrize("shows, misses", [({1: True, 2: True}, False), ({1: False, 2: True}, True), ({1: True, 2: False}, True),
                                           ({1: False, 2: False}, True)])
def test_the_question_misses_the_console_unless_stdout_and_stderr_are_both_it(monkeypatch, shows, misses):
    _own_streams(monkeypatch)
    monkeypatch.setattr(intake, "_isatty", lambda fd: True)  # as os.isatty is for NUL, and for any terminal
    monkeypatch.setattr(intake, "_output_shows_on_the_console", lambda fd: shows[fd])
    assert intake._question_misses_the_console() is misses


def test_a_stdout_that_hides_the_console_makes_the_question_miss_it(monkeypatch):
    monkeypatch.setattr(intake, "_stdout_hides_the_console", lambda: True)
    assert intake._question_misses_the_console() is True


def test_a_replaced_stream_is_a_test_capture_and_not_this_case(monkeypatch):
    _own_streams(monkeypatch)
    monkeypatch.setattr(intake, "_isatty", lambda fd: True)
    monkeypatch.setattr(intake, "_output_shows_on_the_console", lambda fd: False)
    monkeypatch.setattr(sys, "stderr", io.StringIO())  # not sys.__stderr__
    assert intake._question_misses_the_console() is False


def test_a_stream_with_no_file_descriptor_shows_nothing(monkeypatch):
    _own_streams(monkeypatch)
    monkeypatch.setattr(intake, "_isatty", lambda fd: True)
    monkeypatch.setattr(intake, "_output_shows_on_the_console", lambda fd: True)
    broken = _Stream(2)
    broken.fileno = lambda: (_ for _ in ()).throw(OSError("no descriptor"))
    monkeypatch.setattr(sys, "stderr", broken)
    monkeypatch.setattr(sys, "__stderr__", broken)
    assert intake._question_misses_the_console() is True


def test_a_stdout_that_passes_isatty_and_is_not_the_console_gets_the_question_on_the_console(monkeypatch):
    _own_streams(monkeypatch)
    console = _Console()
    monkeypatch.setattr(intake, "_stdin_is_terminal", lambda: True)
    monkeypatch.setattr(cfmcp_terminal, "_dropped_before_asking", lambda: None)
    monkeypatch.setattr(intake, "_isatty", lambda fd: True)  # as os.isatty is for NUL
    monkeypatch.setattr(intake, "_output_shows_on_the_console", lambda fd: fd != 1)  # stdout isn't the console, stderr is
    monkeypatch.setattr(intake, "_console_writer", lambda: console)
    monkeypatch.setattr("builtins.input", lambda *a, **k: pytest.fail("the question went through input(), to a stdout nobody sees"))
    assert intake._console_answer("Type k1: ") == "k1"
    assert console.text == "Type k1: "


def test_a_stderr_that_is_not_the_console_gets_the_question_on_the_console_too(monkeypatch):
    _own_streams(monkeypatch)
    console = _Console()
    monkeypatch.setattr(intake, "_stdin_is_terminal", lambda: True)
    monkeypatch.setattr(cfmcp_terminal, "_dropped_before_asking", lambda: None)
    monkeypatch.setattr(intake, "_isatty", lambda fd: True)
    monkeypatch.setattr(intake, "_output_shows_on_the_console", lambda fd: fd != 2)  # stdout is the console, stderr isn't
    monkeypatch.setattr(intake, "_console_writer", lambda: console)
    monkeypatch.setattr("builtins.input", lambda *a, **k: pytest.fail("the question went through input(), where stderr is sent"))
    assert intake._console_answer("Type k1: ") == "k1" and console.text == "Type k1: "


def test_where_the_console_cannot_be_opened_nothing_is_asked_whatever_stdout_is(monkeypatch):
    _own_streams(monkeypatch)
    monkeypatch.setattr(intake, "_stdin_is_terminal", lambda: True)
    monkeypatch.setattr(cfmcp_terminal, "_dropped_before_asking", lambda: None)
    monkeypatch.setattr(intake, "_isatty", lambda fd: True)
    monkeypatch.setattr(intake, "_output_shows_on_the_console", lambda fd: False)
    monkeypatch.setattr(intake, "_console_writer", lambda: None)
    monkeypatch.setattr("builtins.input", lambda *a, **k: pytest.fail("a question was asked where no console could be written to"))
    assert intake._console_answer("Type k1: ") is None


def test_the_posix_console_is_the_device_stdin_reads_and_never_dev_tty(monkeypatch):
    opened = []
    monkeypatch.setattr(intake, "_IS_WINDOWS", False)
    monkeypatch.setattr(intake.os, "ttyname", lambda fd: f"/dev/pts/{fd + 70}", raising=False)
    monkeypatch.setattr(sys, "stdin", _Stream(7))
    monkeypatch.setattr(intake, "open", lambda path, *a, **k: opened.append(path) or _Console(), raising=False)
    assert isinstance(intake._console_writer(), _Console)
    assert opened == ["/dev/pts/77"], opened


def test_the_windows_console_is_conout_and_a_console_that_cannot_be_opened_is_none(monkeypatch):
    opened = []
    monkeypatch.setattr(intake, "_IS_WINDOWS", True)
    monkeypatch.setattr(intake, "open", lambda path, *a, **k: opened.append(path) or _Console(), raising=False)
    assert isinstance(intake._console_writer(), _Console) and opened == ["CONOUT$"]

    def refuses(path, *a, **k):
        raise OSError("no console")

    monkeypatch.setattr(intake, "open", refuses, raising=False)
    assert intake._console_writer() is None
    monkeypatch.setattr(intake, "_IS_WINDOWS", False)
    monkeypatch.setattr(intake.os, "ttyname", lambda fd: (_ for _ in ()).throw(OSError("not a terminal")), raising=False)
    monkeypatch.setattr(sys, "stdin", _Stream(0))
    assert intake._console_writer() is None


def test_another_terminal_is_not_the_one_stdin_is(monkeypatch):
    monkeypatch.setattr(sys, "stdin", _Stream(0))
    devices, real_fstat = {0: 5, 1: 5, 2: 9}, os.fstat
    monkeypatch.setattr(intake.os, "fstat", lambda fd: types.SimpleNamespace(st_rdev=devices[fd]) if fd in devices else real_fstat(fd))
    assert intake._same_terminal_as_stdin(1) is True and intake._same_terminal_as_stdin(2) is False
    monkeypatch.setattr(intake, "_IS_WINDOWS", False)
    monkeypatch.setattr(intake, "_isatty", lambda fd: True)
    assert intake._output_shows_on_the_console(1) is True and intake._output_shows_on_the_console(2) is False
    monkeypatch.setattr(intake, "_isatty", lambda fd: False)
    assert intake._output_shows_on_the_console(1) is False


# The same, on a real console and a real pair of terminals. Neither needs a person: a console made for the test is hidden and driven from
# its own screen and keyboard buffers, and a pty pair is driven from its master ends.

_SUBJECT = r'''
import json, sys
sys.path.insert(0, @PLUGIN@); sys.path.insert(0, @SRC@)
import cfkr_intake as intake
answer = intake._console_answer(@PROMPT@)
with open(@RESULT@, "w", encoding="utf-8") as f:
    json.dump({"answer": answer}, f)
'''

_HARNESS = r'''
import ctypes, json, msvcrt, os, subprocess, sys, time
from ctypes import wintypes

SUBJECT, RESULT, TOKEN, ANSWER, WAIT = sys.argv[1:6]
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)


class COORD(ctypes.Structure):
    _fields_ = [("X", wintypes.SHORT), ("Y", wintypes.SHORT)]


class SMALL_RECT(ctypes.Structure):
    _fields_ = [("Left", wintypes.SHORT), ("Top", wintypes.SHORT), ("Right", wintypes.SHORT), ("Bottom", wintypes.SHORT)]


class CSBI(ctypes.Structure):
    _fields_ = [("dwSize", COORD), ("dwCursorPosition", COORD), ("wAttributes", wintypes.WORD), ("srWindow", SMALL_RECT),
                ("dwMaximumWindowSize", COORD)]


class KEY(ctypes.Structure):
    _fields_ = [("bKeyDown", wintypes.BOOL), ("wRepeatCount", wintypes.WORD), ("wVirtualKeyCode", wintypes.WORD),
                ("wVirtualScanCode", wintypes.WORD), ("uChar", ctypes.c_wchar), ("dwControlKeyState", wintypes.DWORD)]


class EVENT(ctypes.Union):
    _fields_ = [("KeyEvent", KEY)]


class RECORD(ctypes.Structure):
    _fields_ = [("EventType", wintypes.WORD), ("Event", EVENT)]


k32.GetConsoleScreenBufferInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(CSBI)]
k32.ReadConsoleOutputCharacterW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, COORD, ctypes.POINTER(wintypes.DWORD)]
k32.WriteConsoleInputW.argtypes = [wintypes.HANDLE, ctypes.POINTER(RECORD), wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
user32.VkKeyScanW.argtypes = [ctypes.c_wchar]
user32.VkKeyScanW.restype = ctypes.c_short
user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]


def done(**said):
    with open(RESULT, "w", encoding="utf-8") as f:
        json.dump(said, f)
    sys.exit(0)


try:
    fd_in = os.open("CONIN$", os.O_RDWR)
    fd_out = os.open("CONOUT$", os.O_RDWR)
except OSError as e:
    done(no_console=True, why=type(e).__name__)
hin, hout = msvcrt.get_osfhandle(fd_in), msvcrt.get_osfhandle(fd_out)


def screen():
    info = CSBI()
    if not k32.GetConsoleScreenBufferInfo(hout, ctypes.byref(info)):
        return ""
    cells = info.dwSize.X * min(info.dwSize.Y, 50)
    text = ctypes.create_unicode_buffer(cells + 1)
    got = wintypes.DWORD()
    k32.ReadConsoleOutputCharacterW(hout, text, cells, COORD(0, 0), ctypes.byref(got))
    return text.value


def type_line(line):
    records = []
    for ch in line + "\r":
        vk = 0x0D if ch == "\r" else user32.VkKeyScanW(ch) & 0xFF
        for down in (1, 0):
            record = RECORD()
            record.EventType = 1
            record.Event.KeyEvent = KEY(down, 1, vk, user32.MapVirtualKeyW(vk, 0), ch, 0)
            records.append(record)
    batch = (RECORD * len(records))(*records)
    written = wintypes.DWORD()
    k32.WriteConsoleInputW(hin, batch, len(records), ctypes.byref(written))


errors = open(os.path.join(os.path.dirname(RESULT), "subject.err"), "wb")
# The owner's console as stdin, NUL as stdout: what `keyring remove K < CONIN$ > NUL` gives, with no code of its own.
subject = subprocess.Popen([sys.executable, SUBJECT], stdin=fd_in, stdout=subprocess.DEVNULL, stderr=errors)
seen = False
deadline = time.time() + float(WAIT)
while time.time() < deadline and subject.poll() is None:
    if TOKEN in screen():
        seen = True
        break
    time.sleep(0.2)
code = None
if seen:
    type_line(ANSWER)
    try:
        code = subject.wait(timeout=20)
    except subprocess.TimeoutExpired:
        subject.kill()
else:
    subject.kill()
    subject.wait()
done(seen=seen, code=code, screen=" ".join(screen().split())[:300])
'''


@pytest.mark.skipif(not WINDOWS, reason="a console of its own is made for this test on Windows only")
def test_on_a_real_console_the_question_shows_there_though_stdout_is_a_real_nul(tmp_path):
    """Needs a console of its own. COREFORGED_REQUIRE_CONSOLE=1 makes a console that could not be made a failure (tests/real_console.py); without it the test skips."""
    token = "WELDQ" + uuid.uuid4().hex[:6]
    prompt = f"{token} Type k1 and press Enter: "
    (tmp_path / "subject.py").write_text(_filled(_SUBJECT, PLUGIN=PLUGIN, SRC=SRC, PROMPT=prompt, RESULT=tmp_path / "answer.json"),
                                         encoding="utf-8")
    (tmp_path / "harness.py").write_text(_HARNESS, encoding="utf-8")
    with open(tmp_path / "harness.err", "wb") as err:
        subprocess.run([sys.executable, str(tmp_path / "harness.py"), str(tmp_path / "subject.py"), str(tmp_path / "harness.json"),
                        token, "k1", "12"], creationflags=subprocess.CREATE_NO_WINDOW, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=err, env=child_env(), timeout=120)
    gone = f"harness: {(tmp_path / 'harness.err').read_text(errors='replace')}"
    assert (tmp_path / "harness.json").exists(), gone
    said = json.loads((tmp_path / "harness.json").read_text(encoding="utf-8"))
    if said.get("no_console"):
        real_console.missing(f"no console could be made here ({said.get('why')})")
    subject_err = (tmp_path / "subject.err").read_text(errors="replace") if (tmp_path / "subject.err").exists() else ""
    assert said["seen"], f"the question never showed on the console: {said} {gone} subject: {subject_err}"
    assert said["code"] == 0, (said, subject_err)
    assert json.loads((tmp_path / "answer.json").read_text(encoding="utf-8")) == {"answer": "k1"}


_POSIX_CHILD = r'''
import json, sys
sys.path.insert(0, @PLUGIN@); sys.path.insert(0, @SRC@)
import cfkr_intake as intake
answer = intake._console_answer(@PROMPT@)
with open(@RESULT@, "w", encoding="utf-8") as f:
    json.dump({"answer": answer}, f)
'''


@pytest.mark.skipif(WINDOWS, reason="needs a pty pair")
def test_on_real_terminals_the_question_shows_on_the_terminal_stdin_is_and_not_on_the_one_stdout_is(tmp_path):
    """Needs a console of its own. COREFORGED_REQUIRE_CONSOLE=1 makes a console that could not be made a failure (tests/real_console.py); without it the test skips."""
    import pty
    import select
    import time
    try:
        stdin_master, stdin_slave = pty.openpty()
        stdout_master, stdout_slave = pty.openpty()
    except OSError as e:
        real_console.missing(f"no pty here ({type(e).__name__})")
    token = "WELDQ" + uuid.uuid4().hex[:6]
    code = _filled(_POSIX_CHILD, PLUGIN=PLUGIN, SRC=SRC, PROMPT=f"{token} Type k1 and press Enter: ", RESULT=tmp_path / "answer.json")
    child = subprocess.Popen([sys.executable, "-c", code], stdin=stdin_slave, stdout=stdout_slave, stderr=stdout_slave, env=child_env())
    try:
        shown = b""
        deadline = time.time() + 20
        while token.encode() not in shown and time.time() < deadline and child.poll() is None:
            if select.select([stdin_master], [], [], 0.2)[0]:
                shown += os.read(stdin_master, 4096)
        assert token.encode() in shown, f"the question never showed on stdin's terminal: {shown!r}"
        os.write(stdin_master, b"k1\n")
        assert child.wait(timeout=30) == 0
        elsewhere = b""
        while select.select([stdout_master], [], [], 0.3)[0]:
            elsewhere += os.read(stdout_master, 4096)
        assert token.encode() not in elsewhere, "the question showed on the terminal stdout is sent to"
        assert json.loads((tmp_path / "answer.json").read_text(encoding="utf-8")) == {"answer": "k1"}
    finally:
        child.kill()
        for fd in (stdin_master, stdin_slave, stdout_master, stdout_slave):
            os.close(fd)


# --- W2: a product that came out of a name goes in an unclaim command only as a slug ---

@pytest.mark.parametrize("product", ["x$(id)", "a;b", "a b", "-rf", "`id`", "a|b", "a&b", "x" * 101, ".hidden"])
def test_a_product_that_is_not_a_slug_gets_no_unclaim_command(product):
    said = cfkr_remove.license_record_refusal(f"identity-product-{product}")
    assert said is not None and f"--product {product}" not in said and "no command is given" in said, said
    assert "`coreforged-mcp unclaim --product <product>`" in said, said


@pytest.mark.parametrize("product", ["acme", "acme.2", "my-product_1"])
def test_a_product_that_is_a_slug_still_gets_its_command(product):
    for name in (f"identity-product-{product}", f"identity-shard-{product}"):
        assert f"Run `coreforged-mcp unclaim --product {product}` to remove it" in cfkr_remove.license_record_refusal(name)


def test_the_command_door_gives_no_unclaim_command_for_a_product_that_is_not_a_slug(ring, capsys):
    intake.main(["remove", "identity-product-x$(id)"])
    said = " ".join(capsys.readouterr()).strip()
    assert "no command is given" in " ".join(said.split()) and "--product x$(id)" not in said, said


# --- W3: a name goes into a keyring add command only as a plain word ---

class _Refused:
    """A mint Google refused, as far as _dam_mint_refusal reads one."""

    def __init__(self, error):
        self.error = error

    def __str__(self):
        return self.error


@pytest.mark.parametrize("error", ["unusable_key", "invalid_grant", "invalid_client", "unauthorized_client"])
def test_the_mint_hint_gives_its_command_for_a_plain_name(error):
    said = cfkr_server._dam_mint_refusal(_Refused(error), "cf-ga4-credentials", "dam")
    assert ("coreforged-mcp keyring add cf-ga4-credentials --from-file <the service account's JSON key> --grant dam --replace"
            in said), said


@pytest.mark.parametrize("error", ["unusable_key", "invalid_grant", "invalid_client", "unauthorized_client"])
@pytest.mark.parametrize("name, caller", [("x$(id)", "dam"), ("cf-ga4-credentials", "a;b"), ("a b", "dam"), ("-rf", "dam")])
def test_the_mint_hint_gives_no_command_for_a_name_or_caller_that_is_not_plain(error, name, caller):
    said = cfkr_server._dam_mint_refusal(_Refused(error), name, caller)
    assert f"keyring add {name}" not in said and f"--grant {caller}" not in said and "no command is given" in said, said


def test_the_plain_replace_line_is_the_one_the_other_hint_gave_before():
    assert cfkr_server._replace_with_a_json_key("cf-gsc-credentials", "dam") == (
        "coreforged-mcp keyring add cf-gsc-credentials --from-file <the service account's JSON key> --grant dam --replace")
    assert "no command is given" in cfkr_server._replace_with_a_json_key("x$(id)", "dam")


def test_consolidates_two_hints_are_what_they_were_for_a_plain_name():
    assert cfmcp_consolidate._left_notice("k1", True, True) == (
        "  Left as it is: k1 is already on your KeyRing, and consolidate never writes over a key. To replace it, run this "
        "yourself in PowerShell, cmd or macOS Terminal:\n      coreforged-mcp keyring add k1 --prompt --grant CALLER --replace")
    assert cfmcp_consolidate._left_notice("k1", False, True) == (
        "  Not added: k1 was on your KeyRing before and was removed, and consolidate never puts a key back. To put it back, run "
        "this yourself in PowerShell, cmd or macOS Terminal:\n      coreforged-mcp keyring add k1 --prompt --grant CALLER")


@pytest.mark.parametrize("on_the_ring", [True, False])
@pytest.mark.parametrize("name", ["k$(id)", "a;b", "a b", "-rf", "k`id`"])
def test_consolidate_gives_no_keyring_add_command_for_a_name_that_is_not_plain(name, on_the_ring):
    said = cfmcp_consolidate._left_notice(name, on_the_ring, False)
    assert "keyring add " + name not in said and "--prompt --grant CALLER" not in said and "no command is given" in said, said


def test_consolidate_asks_whether_a_name_is_plain_before_it_puts_the_name_in_a_command():
    import inspect
    assert "_left_notice(name, on_the_ring, held.plain_word(name))" in inspect.getsource(cfmcp_consolidate.cmd_consolidate)


# --- W4: five docstrings say only what the code does ---

# (the thing, phrases it must no longer carry, phrases it must carry)
_FIVE = [
    (intake._console_answer,
     ["keeps a question from being answered by anything that isn't at this console"],
     ["doesn't tell a person from a program that holds the console", "code that runs as the owner", "stdout and stderr",
      "when that console can't be opened nothing is asked"]),
    (intake._console_writer,
     ["the console that stdin comes from", "/dev/tty elsewhere"],
     ["os.ttyname", "not /dev/tty", "controlling terminal", "doesn't check that anyone is looking"]),
    (intake._stdout_hides_the_console,
     ["is not one: a pipe or a file"],
     ["NUL", "another terminal", "gives False", "_question_misses_the_console"]),
    (intake.cmd_remove,
     ["That is the whole of the boundary", "there is no terminal, so the command asks nothing"],
     ["whatever stdout is", "a program that holds a console", "code that runs as the owner"]),
    (intake.standing_at_init,
     ["only when a person at a real terminal types its name", "With no person at a terminal"],
     ["doesn't tell a person from a program that holds the console", "code that runs as the owner",
      "typed in answer at this process's own console"]),
]


@pytest.mark.parametrize("thing, claims, limits", _FIVE, ids=[t[0].__name__ for t in _FIVE])
def test_the_docstring_claims_no_more_than_the_code_does(thing, claims, limits):
    said = _said(thing).lower()
    for claim in claims:
        assert claim.lower() not in said, (thing.__name__, claim)
    for limit in limits:
        assert limit.lower() in said, (thing.__name__, limit)
