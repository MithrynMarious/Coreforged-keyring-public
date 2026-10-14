"""UNBOXING-228 S-16: the email on file, kept encrypted by the operating system and never on the KeyRing.

cfmcp_email_on_file keeps the email the buyer bought with in ~/.coreforged/email-on-file: sealed by DPAPI on Windows, by
AES-GCM under a key held in the Keychain on macOS, and by AES-GCM under a 0600 key file anywhere else. DPAPI runs for
real on Windows. The Keychain is FakeKeychain, which stands in for the module's _security (or for subprocess.run under
the real one) and keeps its item in memory, so the real security program never runs here. The key-file scheme is
forced. Each test has a home folder of its own (conftest.py), and starts with no failure noted and nothing cached.

The masking cases follow the download service's maskEmail as deployed (verify-shard's index.ts, lines 12-21, at the
website repo's 4991bb1). The made-up email is the leak marker: it must turn up nowhere but inside ciphertext.
"""
import base64
import errno
import json
import logging
import os
import re
import shlex
import stat
import subprocess
import sys
import traceback
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_email_on_file as store
from s45_fixtures import dock_keyring, guard_network, scratch_ring

EMAIL = "quillon.marrowbeck@example.org"  # made up
LOCAL = "quillon.marrowbeck"
MASKED = "q***@e***.org"
MARKERS = ("quillon", "marrowbeck")  # what must never show outside ciphertext, in any case
ITEM = ("coreforged-email-on-file", "coreforged")
REAL_SECURITY = store._security  # taken before any test replaces it

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows' own")
posix_only = pytest.mark.skipif(os.name == "nt", reason="Windows' mode bits don't say who can read a file, and "
                                                        "making a symlink there needs a privilege")


class FakeKeychain:
    """macOS's security program as the store drives it, with one generic password per service and account, in memory.

    ``security`` stands in for the module's _security, and ``run`` for subprocess.run under the real one. After
    fail_reads(after, how), every lookup past the first ``after`` fails: "timeout" (the time limit reached) or "error"
    (a non-zero exit, as when access is denied)."""

    def __init__(self):
        self.items = {}
        self.calls = []  # (the arguments after the program, the stdin text or None), in order
        self.run_kwargs = []  # subprocess.run's keyword arguments, when this stands in for it
        self.reads = 0
        self.reads_ok = None
        self.how = None

    def fail_reads(self, after: int, how: str) -> None:
        self.reads_ok, self.how = after, how

    def _answer(self, args, stdin_text):
        """The finished run, or None for one that hit the time limit."""
        self.calls.append((list(args), stdin_text))
        if args == ["-i"]:
            words = shlex.split(stdin_text)
            assert words[:2] == ["add-generic-password", "-U"], words[:2]
            self.items[(words[words.index("-s") + 1], words[words.index("-a") + 1])] = words[words.index("-w") + 1]
            return self._done(args, 0)
        item = (args[args.index("-s") + 1], args[args.index("-a") + 1])
        if args[0] == "find-generic-password":
            self.reads += 1
            if self.reads_ok is not None and self.reads > self.reads_ok:
                return None if self.how == "timeout" else self._done(args, 51, stderr="security: denied")
            if item not in self.items:
                return self._done(args, 44, stderr="security: The specified item could not be found in the keychain.")
            return self._done(args, 0, stdout=self.items[item] + "\n")
        assert args[0] == "delete-generic-password", args
        return self._done(args, 0 if self.items.pop(item, None) is not None else 44)

    @staticmethod
    def _done(args, returncode, stdout="", stderr=""):
        return subprocess.CompletedProcess(["/usr/bin/security", *args], returncode, stdout, stderr)

    def security(self, args, stdin_text=None):
        done = self._answer(args, stdin_text)
        if done is None:
            raise store.EmailStoreUnavailable("keychain_timeout")
        return done

    def run(self, argv, **kwargs):
        self.run_kwargs.append(kwargs)
        assert argv[0] == "/usr/bin/security", argv
        done = self._answer(argv[1:], kwargs.get("input"))
        if done is None:
            raise subprocess.TimeoutExpired(argv, kwargs.get("timeout"))
        return done


@pytest.fixture(autouse=True)
def _a_fresh_store_that_never_runs_the_real_security_program(monkeypatch):
    """No failure noted and nothing cached when a test starts, and a FakeKeychain under _security, so that even on a
    Mac the platform's own scheme never reaches the real Keychain."""
    monkeypatch.setattr(store, "_store_failed", False)
    monkeypatch.setattr(store, "_status_cache", None)
    monkeypatch.setattr(store, "_security", FakeKeychain().security)


@pytest.fixture
def keychain(monkeypatch) -> FakeKeychain:
    fake = FakeKeychain()
    monkeypatch.setattr(store, "_scheme", lambda: store.KEYCHAIN)
    monkeypatch.setattr(store, "_security", fake.security)
    return fake


@pytest.fixture
def keyfile(monkeypatch):
    monkeypatch.setattr(store, "_scheme", lambda: store.KEYFILE)


def _folder() -> Path:
    return Path.home() / ".coreforged"


def _file() -> Path:
    return _folder() / "email-on-file"


def _key_file() -> Path:
    return _folder() / "email-on-file.key"


def _record() -> dict:
    return json.loads(_file().read_text(encoding="utf-8"))


def _write_record(record: dict) -> None:
    _folder().mkdir(parents=True, exist_ok=True)
    _file().write_text(json.dumps(record), encoding="utf-8")


def _files_under(folder: Path) -> list[str]:
    if not folder.exists():
        return []
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())


def _bytes_under(folder: Path) -> bytes:
    return b"".join(p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file())


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _absent(can_store: bool = True) -> dict:
    return {"present": False, "masked": None, "can_store": can_store, "scheme": store._scheme()}


def _plain_in(raw: bytes) -> list[str]:
    """Which of the email's forms (whole, the part before the "@", in any case, as UTF-8 or UTF-16) ``raw`` holds."""
    forms = [form for text in (EMAIL, LOCAL) for form in (text, text.upper())]
    return [form for form in forms if form.encode("utf-8") in raw or form.encode("utf-16-le") in raw]


# --- normalise_email ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("raw", ["  Quillon.Marrowbeck@Example.ORG ", "\tquillon.marrowbeck@EXAMPLE.org\r\n",
                                 "\N{NO-BREAK SPACE}quillon.marrowbeck@example.org\N{EM SPACE}", EMAIL])
def test_normalise_email_trims_both_ends_and_lower_cases(raw):
    assert store.normalise_email(raw) == EMAIL


BAD = {
    "empty": "",
    "only spaces": "   ",
    "no at sign": "quillon.example.org",
    "two at signs": "quillon@marrow@example.org",
    "nothing before the at": "@example.org",
    "nothing after the at": "quillon@",
    "a domain with no dot": "quillon@localhost",
    "a leading dot": "quillon@.example.org",
    "a trailing dot": "quillon@example.org.",
    "a doubled dot": "quillon@example..org",
    "a space inside": "quillon marrowbeck@example.org",
    "a tab in the domain": "quillon@exam\tple.org",
    "a no-break space": "quillon\N{NO-BREAK SPACE}marrowbeck@example.org",
    "a line separator": "quillon\N{LINE SEPARATOR}@example.org",
    "a NUL": "quillon\x00@example.org",
    "a DEL": "quillon\x7f@example.org",
    "a C1 control": "quillon\x9f@example.org",
    "255 characters": "q" * 243 + "@example.org",
}


@pytest.mark.parametrize("raw", BAD.values(), ids=BAD.keys())
def test_normalise_email_refuses_each_kind_of_bad_email_and_its_error_holds_nothing_of_it(raw):
    with pytest.raises(ValueError) as refused:
        store.normalise_email(raw)
    assert refused.value.args == ("bad_email",)
    assert refused.value.__context__ is None and refused.value.__cause__ is None


def test_normalise_email_takes_254_characters():
    longest = "q" * 242 + "@example.org"
    assert len(longest) == 254 and store.normalise_email(longest) == longest


@pytest.mark.parametrize("raw", [None, 42, b"quillon.marrowbeck@example.org"])
def test_normalise_email_refuses_what_is_not_text(raw):
    with pytest.raises(ValueError, match="^bad_email$"):
        store.normalise_email(raw)


# --- mask_email and looks_like -----------------------------------------------------------------------------------

# Each case worked through maskEmail's own steps: split on "@" and take the first two parts; "***" without a domain;
# a part of one character or none masks to "*", a longer one to its first character and "***"; the domain's first
# label is masked so and the rest joined back with ".", after the "." the template always writes.
@pytest.mark.parametrize("email, masked", [
    ("marta@gmail.com", "m***@g***.com"),
    ("a@gmail.com", "*@g***.com"),
    ("jo@x.io", "j***@*.io"),
    ("jane@mail.example.co.uk", "j***@m***.example.co.uk"),
    ("jane@ab.cd.ef", "j***@a***.cd.ef"),
    ("Jane@Example.COM", "J***@E***.COM"),
    ("@example.com", "*@e***.com"),
    ("jane@.com", "j***@*.com"),
    ("jane@localhost", "j***@l***."),
    ("a@b@c.com", "*@*."),
    ("jane@", "***"),
    ("nobody", "***"),
    (EMAIL, MASKED),
])
def test_mask_email_masks_as_the_download_service_does(email, masked):
    assert store.mask_email(email) == masked


@pytest.mark.parametrize("email, licence, expected", [
    ("marta@gmail.com", "m***@g***.com", True),
    ("  Marta@GMail.com ", "m***@g***.com", True),
    ("marta@gmail.com", "M***@G***.COM", True),
    ("narta@gmail.com", "m***@g***.com", False),
    ("marta@gmail.co.uk", "m***@g***.com", False),
    ("marta@hotmail.com", "m***@g***.com", False),
    ("not an email", "***", False),
    ("marta@gmail", "m***@g***.", False),
    (None, "m***@g***.com", False),
    ("marta@gmail.com", None, False),
])
def test_looks_like_compares_the_masked_forms_without_regard_to_case_and_never_raises(email, licence, expected):
    assert store.looks_like(email, licence) is expected


# --- Windows: DPAPI ----------------------------------------------------------------------------------------------

@windows_only
def test_dpapi_seals_the_email_for_this_user_and_opens_it_again_with_no_key_file_anywhere():
    assert store._scheme() == store.DPAPI
    assert store.save_email(" Quillon.Marrowbeck@Example.org") == MASKED
    assert store.load_email() == EMAIL
    record = _record()
    assert set(record) == {"v", "scheme", "data"} and (record["v"], record["scheme"]) == (1, "dpapi")
    raw = _file().read_bytes()
    assert _plain_in(raw) == [] and MASKED.encode("ascii") not in raw
    assert _files_under(_folder()) == ["email-on-file"]
    assert store.status() == {"present": True, "masked": MASKED, "can_store": True, "scheme": "dpapi"}


@windows_only
def test_a_dpapi_blob_sealed_with_another_entropy_does_not_open():
    other = b"another program's entropy"
    blob = store._dpapi(EMAIL.encode("utf-8"), protect=True, entropy=other)
    assert store._dpapi(blob, protect=False, entropy=other) == EMAIL.encode("utf-8")  # it opens with its own
    _write_record({"v": 1, "scheme": "dpapi", "data": _b64(blob)})
    with pytest.raises(store.EmailStoreUnavailable) as failed:
        store.load_email()
    assert failed.value.reason == "corrupt"
    assert store.status() == _absent()
    assert store.save_email(EMAIL) == MASKED and store.load_email() == EMAIL  # the next save mends it


# --- macOS: AES-GCM under a key in the Keychain --------------------------------------------------------------------

def test_the_keychain_scheme_seals_under_a_key_it_keeps_in_the_keychain_and_reuses(keychain):
    assert store.save_email(EMAIL) == MASKED
    assert store.load_email() == EMAIL
    record = _record()
    assert set(record) == {"v", "scheme", "data", "nonce"} and record["scheme"] == "keychain-aesgcm"
    assert len(base64.b64decode(record["nonce"])) == 12
    assert list(keychain.items) == [ITEM]
    key = keychain.items[ITEM]
    assert re.fullmatch(r"[0-9a-f]{64}", key)
    raw = _file().read_bytes()
    assert _plain_in(raw) == [] and key.encode("ascii") not in raw and MASKED.encode("ascii") not in raw
    # A second save uses the key that is there and reads back: only the first save made one.
    assert store.save_email("second@example.org") == "s***@e***.org"
    assert keychain.items == {ITEM: key} and [args for args, _ in keychain.calls].count(["-i"]) == 1
    assert store.load_email() == "second@example.org"
    assert store.forget_email() is True
    assert keychain.items == {} and _files_under(_folder()) == []
    assert store.forget_email() is False


def test_the_key_reaches_the_keychain_only_on_the_stdin_of_security_i(keychain):
    store.save_email(EMAIL)
    key = keychain.items[ITEM]
    store.load_email()
    store.forget_email()
    assert all(key not in " ".join(args) and "quillon" not in " ".join(args) for args, _ in keychain.calls)
    assert [args for args, stdin in keychain.calls if stdin is not None] == [["-i"]]
    assert [args for args, stdin in keychain.calls if stdin and key in stdin] == [["-i"]]
    assert all("quillon" not in (stdin or "") for _, stdin in keychain.calls)
    words = [word for args, stdin in keychain.calls for word in [*args, *shlex.split(stdin or "")]]
    assert "-A" not in words and "-T" not in words


def test_the_key_is_added_and_read_only_through_usr_bin_security_named_by_its_full_path(monkeypatch):
    """The Keychain item trusts only the program that made it, so any other reader may raise a dialog: every call is
    /usr/bin/security by that path, never one found on PATH or through a shell, and the key travels on stdin alone."""
    fake = FakeKeychain()
    argvs = []

    def run(argv, **kwargs):
        argvs.append((list(argv), kwargs.get("input")))
        return fake.run(argv, **kwargs)

    monkeypatch.setattr(store, "_scheme", lambda: store.KEYCHAIN)
    monkeypatch.setattr(store, "_security", REAL_SECURITY)
    monkeypatch.setattr(store.subprocess, "run", run)
    store.save_email(EMAIL)
    assert store.load_email() == EMAIL
    key = fake.items[ITEM]
    assert len(argvs) == 4 and [argv[0] for argv, _ in argvs] == ["/usr/bin/security"] * 4
    assert all("shell" not in kwargs and "executable" not in kwargs for kwargs in fake.run_kwargs)
    assert [argv[1:] for argv, stdin in argvs if stdin is not None] == [["-i"]]
    assert [stdin.split()[0] for argv, stdin in argvs if stdin is not None and key in stdin] == ["add-generic-password"]
    assert not [argv for argv, _ in argvs if any(key in word or "add-generic-password" in word for word in argv)]


def test_every_keychain_call_runs_in_a_session_of_its_own_with_no_terminal_and_a_timeout(monkeypatch):
    fake = FakeKeychain()
    monkeypatch.setattr(store, "_scheme", lambda: store.KEYCHAIN)
    monkeypatch.setattr(store, "_security", REAL_SECURITY)
    monkeypatch.setattr(store.subprocess, "run", fake.run)
    store.save_email(EMAIL)
    assert store.load_email() == EMAIL
    assert store.status()["present"] is True
    assert store.forget_email() is True
    assert [args[0] for args, _ in fake.calls] == ["find-generic-password", "-i", "find-generic-password",
                                                   "find-generic-password", "find-generic-password",
                                                   "delete-generic-password"]
    assert len(fake.run_kwargs) == len(fake.calls)
    for (args, stdin), kwargs in zip(fake.calls, fake.run_kwargs):
        assert kwargs["start_new_session"] is True and kwargs["timeout"] == 15
        assert kwargs["capture_output"] is True and kwargs["text"] is True
        if args == ["-i"]:
            assert kwargs["input"] == stdin and "stdin" not in kwargs
        else:
            assert kwargs["stdin"] is subprocess.DEVNULL and "input" not in kwargs


@pytest.mark.parametrize("failure, reason", [
    (subprocess.TimeoutExpired(["/usr/bin/security"], 15, output="ab" * 32), "keychain_timeout"),
    (FileNotFoundError(errno.ENOENT, "No such file or directory"), "keychain_failed"),
], ids=["a timeout", "no program"])
def test_security_turns_a_timeout_and_a_program_that_wont_start_into_their_codes(monkeypatch, failure, reason):
    def run(argv, **kwargs):
        raise failure

    monkeypatch.setattr(store.subprocess, "run", run)
    with pytest.raises(store.EmailStoreUnavailable) as failed:
        REAL_SECURITY(["find-generic-password", "-s", ITEM[0], "-a", ITEM[1], "-w"])
    assert failed.value.reason == reason
    assert failed.value.__context__ is None  # so the timeout's partial output goes no further


@pytest.mark.parametrize("had_key", [False, True], ids=["the save made the key", "the key was there"])
@pytest.mark.parametrize("how", ["timeout", "error"])
def test_a_read_back_that_times_out_or_fails_removes_what_the_save_wrote(keychain, how, had_key):
    if had_key:
        keychain.items[ITEM] = "ab" * 32
    keychain.fail_reads(after=1, how=how)  # the save's own lookup of the key passes; its read-back fails
    with pytest.raises(store.EmailStoreUnavailable) as failed:
        store.save_email(EMAIL)
    assert failed.value.reason == "read_back_failed"
    assert _files_under(_folder()) == []
    assert keychain.items == ({ITEM: "ab" * 32} if had_key else {})
    assert store.status() == _absent(can_store=False)


def test_a_keychain_read_that_times_out_ends_the_offer_to_keep_the_email(keychain):
    store.save_email(EMAIL)
    keychain.fail_reads(after=keychain.reads, how="timeout")
    with pytest.raises(store.EmailStoreUnavailable) as failed:
        store.load_email()
    assert failed.value.reason == "keychain_timeout"
    assert store.status() == _absent(can_store=False)
    assert _files_under(_folder()) == ["email-on-file"]  # a read that fails changes nothing on disk


def test_a_file_whose_keychain_item_is_gone_reads_as_corrupt_and_the_next_save_makes_a_new_key(keychain):
    store.save_email(EMAIL)
    keychain.items.clear()
    with pytest.raises(store.EmailStoreUnavailable) as failed:
        store.load_email()
    assert failed.value.reason == "corrupt"
    assert store.status() == _absent()
    assert store.save_email(EMAIL) == MASKED and store.load_email() == EMAIL and list(keychain.items) == [ITEM]


# --- anything else: AES-GCM under a key file ---------------------------------------------------------------------

def test_the_key_file_scheme_seals_under_its_key_file_and_reuses_it(keyfile):
    assert store.save_email(EMAIL) == MASKED and store.load_email() == EMAIL
    key = _key_file().read_text(encoding="ascii")
    assert re.fullmatch(r"[0-9a-f]{64}", key)
    record = _record()
    assert set(record) == {"v", "scheme", "data", "nonce"} and record["scheme"] == "keyfile-aesgcm"
    raw = _file().read_bytes()
    assert _plain_in(raw) == [] and key.encode("ascii") not in raw
    assert store.save_email("second@example.org") == "s***@e***.org"
    assert _key_file().read_text(encoding="ascii") == key and store.load_email() == "second@example.org"
    assert store.forget_email() is True and _files_under(_folder()) == []
    assert store.forget_email() is False


@posix_only
def test_the_key_file_and_the_email_file_are_made_for_their_owner_alone(keyfile):
    store.save_email(EMAIL)
    assert stat.S_IMODE(_key_file().stat().st_mode) == 0o600
    assert stat.S_IMODE(_file().stat().st_mode) == 0o600


@posix_only
@pytest.mark.parametrize("mode", [0o640, 0o604], ids=["group", "others"])
def test_a_key_file_that_group_or_others_can_read_is_refused(keyfile, mode):
    store.save_email(EMAIL)
    _key_file().chmod(mode)
    for attempt in (store.load_email, lambda: store.save_email(EMAIL)):
        with pytest.raises(store.EmailStoreUnavailable) as failed:
            attempt()
        assert failed.value.reason == "keyfile_unsafe"
    assert store.status() == _absent(can_store=False)


@posix_only
def test_a_key_file_that_is_a_symlink_is_refused(keyfile, tmp_path):
    elsewhere = tmp_path / "elsewhere.key"
    elsewhere.write_text("ab" * 32, encoding="ascii")
    elsewhere.chmod(0o600)
    _folder().mkdir(parents=True)
    _key_file().symlink_to(elsewhere)
    with pytest.raises(store.EmailStoreUnavailable) as failed:
        store.save_email(EMAIL)
    assert failed.value.reason == "keyfile_unsafe"
    assert not _file().exists() and _key_file().is_symlink() and elsewhere.read_text(encoding="ascii") == "ab" * 32


def test_a_key_file_that_holds_no_key_reads_as_corrupt_and_the_next_save_replaces_it(keyfile):
    store.save_email(EMAIL)
    _key_file().write_text("not a key", encoding="ascii")
    with pytest.raises(store.EmailStoreUnavailable) as failed:
        store.load_email()
    assert failed.value.reason == "corrupt"
    assert store.status() == _absent()
    assert store.save_email(EMAIL) == MASKED and store.load_email() == EMAIL
    assert re.fullmatch(r"[0-9a-f]{64}", _key_file().read_text(encoding="ascii"))


# --- status() ----------------------------------------------------------------------------------------------------

def test_status_with_no_email_on_file_says_none_and_offers_to_keep_one():
    assert store.status() == _absent()


def test_status_shows_the_masked_form_of_the_email_on_file():
    store.save_email(EMAIL)
    assert store.status() == {"present": True, "masked": MASKED, "can_store": True, "scheme": store._scheme()}


CORRUPT = {
    "not JSON": lambda scheme: b"\x00\x01 not json",
    "JSON that isn't an object": lambda scheme: b"[1, 2, 3]",
    "another version": lambda scheme: json.dumps({"v": 2, "scheme": scheme, "data": "AAAA"}).encode(),
    "no scheme": lambda scheme: json.dumps({"v": 1, "data": "AAAA"}).encode(),
    "data that isn't base64": lambda scheme: json.dumps({"v": 1, "scheme": scheme, "data": "%%%%",
                                                         "nonce": _b64(bytes(12))}).encode(),
    "a nonce of the wrong length": lambda scheme: json.dumps({"v": 1, "scheme": scheme, "data": _b64(bytes(48)),
                                                              "nonce": _b64(bytes(5))}).encode(),
    "a sealed blob that doesn't open": lambda scheme: json.dumps({"v": 1, "scheme": scheme, "data": _b64(bytes(64)),
                                                                  "nonce": _b64(bytes(12))}).encode(),
}


@pytest.mark.parametrize("content", CORRUPT.values(), ids=CORRUPT.keys())
def test_a_corrupt_file_is_not_present_reads_as_corrupt_and_the_store_can_still_save(content):
    _folder().mkdir(parents=True)
    _file().write_bytes(content(store._scheme()))
    with pytest.raises(store.EmailStoreUnavailable) as failed:
        store.load_email()
    assert failed.value.reason == "corrupt"
    assert store.status() == _absent()
    assert store.save_email(EMAIL) == MASKED and store.status()["present"] is True


def test_a_file_another_scheme_wrote_counts_as_no_email_on_file():
    other = store.KEYCHAIN if store._scheme() != store.KEYCHAIN else store.DPAPI
    _write_record({"v": 1, "scheme": other, "data": _b64(os.urandom(48)), "nonce": _b64(os.urandom(12))})
    assert store.load_email() is None
    assert store.status() == _absent()
    assert store.save_email(EMAIL) == MASKED and store.load_email() == EMAIL


def test_status_decrypts_once_for_each_change_of_the_file(monkeypatch):
    store.save_email("first@example.org")
    first = _file().read_bytes()
    store.save_email("a.much.longer.second.address@example.org")
    second = _file().read_bytes()
    assert len(first) != len(second)
    opened = []
    real = store._read_email
    monkeypatch.setattr(store, "_read_email", lambda scheme: opened.append(scheme) or real(scheme))
    _file().write_bytes(first)  # as another process would
    assert store.status()["masked"] == "f***@e***.org" and len(opened) == 1
    assert store.status()["masked"] == "f***@e***.org" and len(opened) == 1
    _file().write_bytes(second)
    assert store.status()["masked"] == "a***@e***.org" and len(opened) == 2
    assert store.status()["masked"] == "a***@e***.org" and len(opened) == 2
    assert all(EMAIL not in repr(part) and "first@" not in repr(part) for part in store._status_cache)


def test_status_never_raises(monkeypatch):
    store.save_email(EMAIL)

    def broken(scheme):
        raise RuntimeError("something unforeseen")

    monkeypatch.setattr(store, "_read_email", broken)
    assert store.status() == _absent()


# --- forget_email, and a save that fails while writing -------------------------------------------------------------

def test_forget_email_removes_the_file_and_says_whether_there_was_one():
    assert store.forget_email() is False
    store.save_email(EMAIL)
    assert store.forget_email() is True
    assert store.load_email() is None and _files_under(_folder()) == [] and store.status() == _absent()
    assert store.forget_email() is False


@pytest.mark.parametrize("step", ["fsync", "replace"])
def test_a_save_that_fails_while_writing_leaves_the_earlier_file_as_it_was_and_no_temporary_file(monkeypatch, step):
    store.save_email(EMAIL)
    before, files = _file().read_bytes(), _files_under(_folder())

    def fail(*args, **kwargs):
        raise OSError(errno.EIO, "the disk said no")

    with monkeypatch.context() as patched:
        patched.setattr(store.os, step, fail)
        with pytest.raises(store.EmailStoreUnavailable) as failed:
            store.save_email("second@example.org")
    assert failed.value.reason == "write_failed"
    assert _file().read_bytes() == before and _files_under(_folder()) == files
    assert store.load_email() == EMAIL
    assert store.status()["can_store"] is False


# --- nothing leaks, and the KeyRing knows nothing of it ------------------------------------------------------------

@pytest.mark.parametrize("scheme", [pytest.param(store.DPAPI, marks=windows_only), store.KEYCHAIN, store.KEYFILE])
def test_the_email_turns_up_in_no_log_output_exception_or_file_except_as_ciphertext(scheme, monkeypatch, caplog,
                                                                                    capsys):
    monkeypatch.setattr(store, "_scheme", lambda: scheme)
    caplog.set_level(logging.DEBUG)
    assert store.save_email(EMAIL.upper()) == MASKED
    assert store.load_email() == EMAIL
    assert _plain_in(_bytes_under(Path.home())) == []
    record = _record()
    sealed = bytearray(base64.b64decode(record["data"]))
    sealed[-1] ^= 0x01
    _write_record({**record, "data": _b64(bytes(sealed))})
    with pytest.raises(store.EmailStoreUnavailable) as failed:
        store.load_email()
    assert failed.value.reason == "corrupt"
    failure = "".join(traceback.format_exception(failed.value))
    after = store.status()
    assert store.forget_email() is True
    out = capsys.readouterr()
    logged = caplog.text + "".join(f"{r.getMessage()} {r.args!r} {r.exc_text}" for r in caplog.records)
    assert "corrupt" in caplog.text  # the log does speak, in reason codes
    for text in (logged, out.out, out.err, failure, json.dumps(after)):
        assert not [marker for marker in MARKERS if marker in text.lower()], text
    assert _files_under(_folder()) == []


def test_the_keyrings_listing_shows_neither_the_email_nor_its_file(monkeypatch, tmp_path):
    ring = scratch_ring(monkeypatch, tmp_path / "home", caller="dam")
    ring.write(grants={"dam": ["*"]}, manifest={"ga4-reader": {"service": "ga4", "description": "GA4 reader"}})
    on_the_ring = _files_under(ring.dir)
    assert store.save_email(EMAIL) == MASKED
    assert _file().exists() and _files_under(ring.dir) == on_the_ring  # nothing was written on the ring
    keyring = dock_keyring(monkeypatch, guard_network(monkeypatch), "_s16_email_on_file_keyring")
    listed = keyring.keyring_list_available()
    assert listed["agent"] == "dam" and list(listed["available_secrets"]) == ["ga4-reader"]
    text = json.dumps(listed).lower()
    assert not [leak for leak in (*MARKERS, MASKED, "email-on-file", "email_on_file") if leak in text], text
