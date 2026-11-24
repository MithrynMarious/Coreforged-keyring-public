"""Take the Anthropic API key from the .env file a lab keeps it in, or from a hidden prompt, onto the KeyRing.

A lab's setup keeps the key in a plaintext .env file (ANTHROPIC_API_KEY=...) that python-dotenv's load_dotenv() reads.
`coreforged-mcp keyring proxy anthropic` takes it from there into the KeyRing's encrypted store, for the KeyRing's
Anthropic proxy, the one route that sends it (adapters/cfkr_anthropic.py):

1. The file is the one load_dotenv() finds: --env-file when given, else ./.env, else the first .env in a folder above
   this one. The key is the value of its variable (--env-var, ANTHROPIC_API_KEY by default) as python-dotenv reads it.
   With no such file or variable, or with --prompt, the key is typed at intake's hidden prompt instead.
2. The key passes its declaration's check and is stored through intake's own path (cfkr_intake.py): encrypted, bound
   to its one host, granted to the proxy's principal, with intake's line in the checkout ledger. A ring that holds the
   key already keeps it as it is, and gets the proxy's own grant for it where that is missing.
3. The ring is read back from disk. Only once it holds the key, and only after a yes, do the lines that set the
   variable to the key leave the file: the rest of it is written to a temporary file in its folder, which then takes
   its place, so no copy of the key is left behind.
4. git is asked about the file by its path. A file git tracks, or once committed, has the key in git's history, which
   no change to the file reaches, so the key is rotated.

The key is never printed, logged or put in a command line. The environment is never read for it, and never changed.
"""
from __future__ import annotations

import codecs
import hmac
import os
import re
import stat
import subprocess
import sys
import tempfile
from typing import NamedTuple

_KEYRING_DIR = os.path.dirname(os.path.abspath(__file__))
if _KEYRING_DIR not in sys.path:
    sys.path.insert(0, _KEYRING_DIR)

import cfkr_declarations as declarations  # noqa: E402
import cfkr_intake as intake  # noqa: E402
from cfkr_intake import IntakeError  # noqa: E402

DEFAULT_VAR = "ANTHROPIC_API_KEY"  # what a lab's .env calls the key, and where the SDK looks for it
_GIT_TIMEOUT = 15  # seconds git may take to answer one question
_TYPE_IT = "Nothing was stored. To type or paste the key at a hidden prompt instead, run this again with --prompt."


# --- The file ---------------------------------------------------------------------------------

def _is_file(path: str) -> bool:
    """True for a regular file, or a link to one: what load_dotenv's search takes for a .env. A folder, a pipe or a
    device is never read."""
    return os.path.isfile(path)


def _env_file(given: str | None) -> tuple[str | None, bool]:
    """(the .env file to read, as an absolute path, or None; True when it is in a folder above this one). The search
    is load_dotenv's: this folder, then each folder above it, up to the root."""
    if given:
        path = os.path.abspath(given)
        if not _is_file(path):
            raise IntakeError(f"'{path}' is not a file; --env-file names the .env file that holds the key. Nothing "
                              "was read or stored.")
        return path, False
    here = folder = os.getcwd()
    while True:
        path = os.path.join(folder, ".env")
        if _is_file(path):
            return path, folder != here
        parent = os.path.dirname(folder)
        if parent == folder:
            return None, False
        folder = parent


# --- Reading the variable as python-dotenv does ------------------------------------------------
#
# python-dotenv reads a .env file as text, so each line ends in "\n" by the time it parses it, and it parses one
# statement at a time: whitespace (blank lines too), an optional `export `, a name (bare, or in single quotes), and
# after an `=` a value, in single or double quotes, either of which may run on over lines, or else bare to the end of
# the line, less a ` #` comment. Then an optional comment, and the end of the line. A statement it can't parse sets
# nothing, and it reads on from the next line. _statements() reads the same way, so a line inside another variable's
# quoted value is never taken for a statement of its own.

_INLINE = r"[^\S\n]"  # whitespace that doesn't end the line
_LEAD = re.compile(r"\s*")
_EXPORT = re.compile(rf"(?:export{_INLINE}+)?")
_QUOTED_NAME = re.compile(r"'([^']+)'")
_BARE_NAME = re.compile(r"([^=#\s]+)")
_GAP = re.compile(rf"{_INLINE}*")
_EQUALS = re.compile(rf"={_INLINE}*")
_QUOTED = {"'": re.compile(r"'((?:\\'|[^'])*)'"), '"': re.compile(r'"((?:\\"|[^"])*)"')}
_SINGLE_ESCAPE = re.compile(r"\\([\\'])")  # the two escapes python-dotenv reads in single quotes
_BARE = re.compile(r"[^\n]*")
_BARE_COMMENT = re.compile(r"\s+#.*")
_COMMENT = re.compile(rf"(?:{_INLINE}*#[^\n]*)?")
_END = re.compile(rf"{_INLINE}*(?:\n|$)")
_REST = re.compile(r"[^\n]*\n?")
_LINE = re.compile(rb"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+")  # a line of the file's bytes, with its own line end


class _Statement(NamedTuple):
    line: int  # the line it starts on
    name: str | None  # None for a comment, and where python-dotenv can't read a name
    quote: str  # the value's quote, "'" or '"', or "" for a bare value
    value: str | None  # as python-dotenv reads it, but for escapes in double quotes; None: no "=", or no closing quote
    parsed: bool  # False: python-dotenv can't parse the statement, so it sets nothing


def _text(data: bytes) -> str | None:
    """The file's bytes as the text python-dotenv parses: UTF-8, each line end "\\n". A byte-order mark is read past,
    where python-dotenv keeps it as part of the first name. None when the bytes aren't UTF-8."""
    try:
        text = data.removeprefix(codecs.BOM_UTF8).decode("utf-8")
    except UnicodeDecodeError:
        return None
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _statement(text: str, pos: int):
    """The statement at ``pos``: (its name, its value's quote, its value, whether python-dotenv parses it, where the
    next statement starts)."""
    name, quote, value = None, "", None
    pos = _EXPORT.match(text, pos).end()
    if not text.startswith("#", pos):
        found = (_QUOTED_NAME if text.startswith("'", pos) else _BARE_NAME).match(text, pos)
        if found is None:
            return name, quote, value, False, _REST.match(text, pos).end()
        name, pos = found.group(1), found.end()
    pos = _GAP.match(text, pos).end()
    if text.startswith("=", pos):
        pos = _EQUALS.match(text, pos).end()
        quote = text[pos:pos + 1] if text[pos:pos + 1] in _QUOTED else ""
        if quote:
            found = _QUOTED[quote].match(text, pos)
            if found is None:
                return name, quote, value, False, _REST.match(text, pos).end()
            value, pos = found.group(1), found.end()
            if quote == "'":
                value = _SINGLE_ESCAPE.sub(r"\1", value)
        else:
            found = _BARE.match(text, pos)
            value, pos = _BARE_COMMENT.sub("", found.group()).rstrip(), found.end()
    pos = _COMMENT.match(text, pos).end()
    found = _END.match(text, pos)
    if found is None:
        return name, quote, value, False, _REST.match(text, pos).end()
    return name, quote, value, True, found.end()


def _statements(text: str):
    """Each statement in ``text`` (from _text), in order, read as python-dotenv's parser reads it."""
    pos = 0
    while True:
        pos = _LEAD.match(text, pos).end()
        if pos >= len(text):
            return
        line = text.count("\n", 0, pos) + 1
        name, quote, value, parsed, pos = _statement(text, pos)
        yield _Statement(line, name, quote, value, parsed)


def _line_numbers(numbers) -> str:
    """'line 3', 'lines 3 and 5', 'lines 2, 4 and 6'."""
    words = [str(n) for n in numbers]
    if len(words) == 1:
        return f"line {words[0]}"
    return f"lines {', '.join(words[:-1])} and {words[-1]}"


def _read_var(path: str, data: bytes, var: str) -> str | None:
    """The value the .env file at ``path`` (its bytes, ``data``) sets ``var`` to, as python-dotenv reads it; None when
    it doesn't set it. A setting this can't take as python-dotenv does is refused, pointing to --prompt, and so is a
    file that sets ``var`` to two different values."""
    text = _text(data)
    if text is None:
        raise IntakeError(f"'{path}' is not UTF-8 text, so {var} can't be read from it. {_TYPE_IT}")
    found = []
    for s in _statements(text):
        if s.name != var:
            continue
        where = f"{var} on line {s.line} of '{path}'"
        if s.quote and (s.value is None or "\n" in s.value):
            raise IntakeError(f"{where} opens a quote that doesn't close on that line. {_TYPE_IT}")
        if not s.parsed:
            raise IntakeError(f"python-dotenv can't read line {s.line} of '{path}', where {var} is set. {_TYPE_IT}")
        if s.value is None:
            continue  # the name alone, with no "=": python-dotenv sets nothing
        if s.quote == '"' and "\\" in s.value:
            raise IntakeError(f"{where} is in double quotes with a backslash, which python-dotenv reads as an "
                              f"escape. {_TYPE_IT}")
        if "${" in s.value:
            raise IntakeError(f"{where} holds '${{', so python-dotenv would fill it in from another variable. "
                              f"{_TYPE_IT}")
        found.append(s)
    if len({s.value for s in found}) > 1:
        raise IntakeError(f"'{path}' sets {var} to different values, on {_line_numbers([s.line for s in found])}. "
                          f"{_TYPE_IT}")
    return found[0].value if found else None


def _setting_lines(data: bytes, var: str, key: str) -> list[int]:
    """The lines of the file (its bytes, ``data``) that set ``var`` to ``key``: each a statement python-dotenv reads,
    on a line of its own."""
    text = _text(data)
    if text is None:
        return []
    return [s.line for s in _statements(text) if s.parsed and s.name == var and s.value is not None
            and "\n" not in s.value and s.value.strip() == key]


def _lines(data: bytes) -> tuple[bytes, list[bytes]]:
    """(the file's byte-order mark, or b""; its lines after it, each with its own line end), numbered from 1 as
    _statements numbers them."""
    bom = codecs.BOM_UTF8 if data.startswith(codecs.BOM_UTF8) else b""
    return bom, _LINE.findall(data[len(bom):])


def _lines_holding(data: bytes, key: str) -> list[int]:
    """The lines of the file that hold the key's text anywhere, a comment included."""
    needle = key.encode("utf-8")
    return [n for n, line in enumerate(_lines(data)[1], 1) if needle in line]


# --- The key, checked and on the ring ----------------------------------------------------------

def _checked(declared, raw: str | None, var: str, path: str) -> str | None:
    """``raw``, the value the file sets ``var`` to, as its declaration's check stores it; None when the file doesn't
    set it. The check's refusal says what it expected, never what it read."""
    if raw is None:
        return None
    try:
        return declared.validate(raw)
    except ValueError as e:
        raise IntakeError(f"{var} in '{path}' is not a key the KeyRing takes: {e} {_TYPE_IT}") from None


def _typed(name: str, declared) -> str:
    """The key, typed at intake's hidden prompt and checked."""
    try:
        return declared.validate(intake._prompt_hidden(name, declared))
    except ValueError as e:
        raise IntakeError(f"{e} Nothing was stored.") from None


def _same(held, value: str) -> bool:
    return isinstance(held, str) and hmac.compare_digest(held.encode("utf-8"), value.encode("utf-8"))


def _ring_status(held, value: str, name: str, declared, replace: bool, path: str | None) -> str | None:
    """"added" or "replaced" for the key to store, or None when the ring holds it already. A value stored under the
    name before the KeyRing checked it (consolidate stores ANTHROPIC_API_KEY under it, an inline comment and all), and
    a different key, are replaced only with --replace. ``path`` is the file the key came from; None when typed."""
    if held is None:
        return "added"
    try:
        declared.validate(held)
    except ValueError:
        if replace:
            return "replaced"
        raise IntakeError(f"the ring's '{name}' is not an Anthropic API key the KeyRing takes: it was stored before "
                          "the KeyRing checked that name. To put this key in its place, run this again with "
                          "--replace. Nothing was stored.") from None
    if _same(held, value):
        return None
    if not replace:
        source = f"'{path}' holds" if path else "the key you typed is"
        raise IntakeError(f"{source} a different key from the ring's '{name}'. To put it on the ring in its place, "
                          "run this again with --replace. Nothing was stored.")
    return "replaced"


def _own_grant(perms: dict, principal: str, name: str) -> bool:
    """Whether ``principal``'s own entry in the grants holds ``name``, or a "*": the only grant the proxy's principal
    uses the key by. _default's never counts."""
    own = perms.get(principal)
    return isinstance(own, list) and ("*" in own or name in own)


def _stored(name: str):
    """The value the ring holds under ``name``, read from disk again, from the store the server reads."""
    return intake._load_store(intake._store_path()[0]).get(name)


def _reads_back(name: str, value: str) -> bool:
    try:
        return _same(_stored(name), value)
    except IntakeError:
        return False


# --- Taking the key out of the file ------------------------------------------------------------

def _yes(question: str) -> bool:
    """A y/N question at the terminal. Anything but y or yes, an empty answer included, is no. What was typed before it
    shows is dropped first, as for the gateway's own yes prompts (cfmcp_terminal._dropped_before_asking), so a key
    pressed early can't answer it; when that can't be done, nothing is asked and the answer is no."""
    from coreforged_mcp import cfmcp_terminal
    not_dropped = cfmcp_terminal._dropped_before_asking()
    if not_dropped:
        print(f"Error: {not_dropped}.", file=sys.stderr)
        return False
    try:
        return intake.ask_where_the_answer_is_read(question).strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        print()
        return False


def _cause(e: OSError) -> str:
    if isinstance(e, PermissionError):
        return "permission was refused; on Windows, an editor or a notebook that has the file open refuses it"
    return f"{type(e).__name__}: {e.strerror or 'the write failed'}"


def _replace(path: str, data: bytes, mode: int) -> None:
    """Put ``data`` in place of the file at ``path``: written to a temporary file in its folder with its permission
    bits, flushed to the disk, then moved over it by os.replace. The temporary file only ever holds what stays, and on
    any failure it is removed and the file is as it was."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".env-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            os.chmod(tmp, mode)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.chmod(tmp, stat.S_IREAD | stat.S_IWRITE)  # Windows won't remove a read-only file
            os.remove(tmp)
        except OSError:
            pass
        raise


def _remove(path: str, data: bytes, lines: list[int]) -> None:
    """Take ``lines`` out of the file at ``path``, whose bytes were ``data`` when they were found. Every other byte
    stays as it was: the other lines, each with its own line end, and a byte-order mark."""
    try:
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode):
            raise IntakeError(f"the key is on the ring, but '{path}' is a link to another file, which would still "
                              f"hold the key. Remove {_line_numbers(lines)} of the file it points to by hand.")
        if st.st_nlink > 1:
            raise IntakeError(f"the key is on the ring, but '{path}' has another name on this disk (a hard link), "
                              f"which would still hold the key. Remove {_line_numbers(lines)} by hand.")
        with open(path, "rb") as f:
            if f.read() != data:
                raise IntakeError(f"the key is on the ring, but '{path}' changed after it was read, so nothing was "
                                  "removed from it. Run this again with --remove-from-file.")
        bom, kept = _lines(data)
        _replace(path, bom + b"".join(line for n, line in enumerate(kept, 1) if n not in lines),
                 stat.S_IMODE(st.st_mode))
    except OSError as e:
        raise IntakeError(f"the key is on the ring, but it could not be removed from '{path}' ({_cause(e)}). The "
                          "file is exactly as it was. Close anything that has it open, then run this again with "
                          "--remove-from-file.") from None


def _take_out(path: str, var: str, key: str, flag: bool) -> bool:
    """With the ring holding ``key``, offer to take the lines of the .env file at ``path`` that set ``var`` to it out of
    the file, and take them out on a yes: --remove-from-file, or a y at the terminal. True when the file held the key's
    text, there or anywhere else in it."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        raise IntakeError(f"the key is on the ring, but '{path}' could not be read again ({type(e).__name__}), so "
                          "nothing was removed from it.") from None
    held = key.encode("utf-8") in data
    lines = _setting_lines(data, var, key)
    if lines:
        sets = f"{_line_numbers(lines)} of {path}, which set{'s' if len(lines) == 1 else ''} {var} to the key"
        if not flag and not intake._stdin_is_terminal():
            print(f"The key is still in {path}. To remove it from the file, run this again with --remove-from-file.")
            return held
        if not flag and not _yes(f"Remove {sets}? [y/N] "):
            print(f"left {path} as it was; the key is still in it")
            return held
        _remove(path, data, lines)
        print(f"removed from the file: {sets}")
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError:
            print(f"warning: {path} could not be read again to look for other copies of the key.", file=sys.stderr)
            return held
    elif flag:
        print(f"nothing in {path} sets {var} to the key, so nothing was removed from it")
    left = _lines_holding(data, key)
    if left:
        print(f"The key still appears in {path} on {_line_numbers(left)}; remove it there by hand.")
    return held


# --- What git's history holds ------------------------------------------------------------------

def _git(folder: str, *args: str):
    """One question to git about ``folder``: (its exit status, what it printed), or None when git isn't there or
    doesn't answer in time. Every git command runs through here, and none is given the key: only a file's path."""
    try:
        done = subprocess.run(["git", "-C", folder, *args], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=_GIT_TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.returncode, done.stdout


def _git_note(path: str) -> str | None:
    """What git's history means for the key the file at ``path`` held, asked by the file's path alone; None outside a
    repository, or where git isn't installed."""
    folder, file = os.path.split(path)
    top = _git(folder, "rev-parse", "--show-toplevel")
    if top is None or top[0] != 0:
        return None
    # The file's name is matched as it is, never as a pattern: a name with a * or a [ in it would otherwise match other
    # files too. check-ignore takes a path, not a pattern, and refuses the option.
    tracked = _git(folder, "--literal-pathspecs", "ls-files", "--error-unmatch", "--", file)
    committed = _git(folder, "--literal-pathspecs", "log", "--all", "-n", "1", "--format=%H", "--", file)
    ignored = _git(folder, "check-ignore", "-q", "--", file)
    rotate = "Rotate the key in the Anthropic console, then run this command again with the new key and --replace."
    if tracked is not None and tracked[0] == 0:
        return f"git tracks {path}, so git still has the key in its history, whatever the file holds now. {rotate}"
    if committed is not None and committed[0] == 0 and committed[1].strip():
        return (f"git has committed {path} before, so git still has the key in its history, whatever the file holds "
                f"now. {rotate}")
    if (tracked is None or tracked[0] != 1 or committed is None or committed[0] != 0
            or ignored is None or ignored[0] not in (0, 1)):
        return f"git couldn't say whether it has ever committed {path}. If it has, git still has the key: {rotate}"
    if ignored[0] == 0:
        return (f"git ignores {path} and has never committed it, so git's history of this file is clean: no "
                "rotation is needed.")
    return f"git has never committed {path}, so its history is clean. Add the file to .gitignore to keep it that way."


# --- keyring proxy anthropic: the intake -------------------------------------------------------

def _command(args) -> str:
    """The command to run at a terminal: this one, as it was given."""
    parts = ["coreforged-mcp keyring proxy anthropic"]
    for flag, key in (("--env-file", "env_file"), ("--env-var", "env_var")):
        value = getattr(args, key, None)
        if value and value != DEFAULT_VAR:
            parts += [flag, intake._quoted(value)]
    parts += [flag for flag, key in (("--prompt", "prompt"), ("--remove-from-file", "remove_from_file"),
                                     ("--replace", "replace")) if getattr(args, key, False)]
    return " ".join(parts)


def cmd_intake(args) -> int:
    """Put the Anthropic API key on the KeyRing for its proxy, from the lab's .env file or a hidden prompt, and offer to
    take it out of the file. Returns 0; a refusal is an IntakeError, whose message never holds the key."""
    adapter = declarations.anthropic()
    name = adapter.KEY_NAME
    declared = adapter.declared(name)
    var = getattr(args, "env_var", None) or DEFAULT_VAR
    prompt = bool(getattr(args, "prompt", False))
    # Writing over the key the ring holds, or over the name it held before, takes a terminal and a typed answer, as
    # `keyring add` does. It comes first: nothing is read before it, not the .env file, the store or the records.
    intake._gate_a_replace(name, bool(getattr(args, "replace", False)), _command(args))
    intake._intake_open(name)
    principal = intake._grant_principal(adapter.PROXY_PRINCIPAL)

    path, above = _env_file(getattr(args, "env_file", None))
    data = value = None
    if path is not None:
        print(f"reading {path}")
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError as e:
            raise IntakeError(f"'{path}' could not be read ({type(e).__name__}); nothing was stored.") from None
        if not prompt:
            value = _checked(declared, _read_var(path, data, var), var, path)
    if above:
        taken = " The key it holds is the one being taken." if value is not None else ""
        print(f"NOTE: the .env came from a parent folder, not this one: {path}.{taken}")
    if value is None:
        if path is None:
            print(f"No .env file was found in {os.getcwd()} or any folder above it, so the key is typed at a hidden "
                  "prompt.")
        elif not prompt:
            print(f"{path} doesn't set {var}, so the key is typed at a hidden prompt. If the file names the key "
                  "otherwise, run this again with --env-var NAME.")
        intake._require_terminal("the hidden prompt")

    # Read and check everything before writing anything, so a refusal leaves no half-intake, and a store or a manifest
    # that can't be read is refused before anyone types the key.
    store_source, store_target = intake._store_path()
    secrets = intake._load_store(store_source)
    manifest_source, manifest_target = intake._state_path("secret_manifest.json")
    manifest = intake._manifest_with(intake._read_json(manifest_source), name, declared.service, None, declared)
    perms_source, perms_target = intake._state_path("permissions.json")
    perms = intake._read_json(perms_source)
    granted = _own_grant(perms, principal, name)
    perms = intake._permissions_with(perms, principal, name)
    via = "prompt" if value is None else "env-file"
    if value is None:
        value = _typed(name, declared)
    status = _ring_status(secrets.get(name), value, name, declared, bool(getattr(args, "replace", False)),
                          path if via == "env-file" else None)
    entry = {"agent": "intake", "secret": name, "service": declared.service, "via": via, "grant": principal}
    if status is None and granted:
        print(f"'{name}' is already on the KeyRing with this key; nothing was written.")
    elif status is None:
        # The key is on the ring without a grant of the proxy's own, as consolidate leaves it: the grant is all that
        # is added, and the store keeps the value it holds.
        intake._commit(store_target, {}, [(perms_target, perms)], {"status": "granted", **entry}, seed=store_source)
        print(f"'{name}' is already on the KeyRing with this key; granted it to '{principal}', which had no grant of "
              "its own for it.")
    else:
        intake._commit(store_target, {name: value}, [(manifest_target, manifest), (perms_target, perms)],
                       {"status": status, **entry}, seed=store_source)
        print(f"{status} '{name}' in the KeyRing store (encrypted): {store_target}")
        print(f"granted '{name}' to '{principal}'")
        print(f"bound to {declared.host} (service {declared.service}); it goes only in {declared.destination}")
    if not _reads_back(name, value):
        raise IntakeError(f"reading '{name}' back from the ring did not give this key, so nothing was taken out of "
                          "any file. Run this command again.")
    print("read back from the ring: it holds the key")

    if data is not None and _take_out(path, var, value, bool(getattr(args, "remove_from_file", False))):
        note = _git_note(path)
        if note:
            print(note)
    named = [n for n in dict.fromkeys((DEFAULT_VAR, var)) if n in os.environ]
    if named:
        one = len(named) == 1
        print(f"{' and '.join(named)} {'is' if one else 'are'} set in this environment too. With the key on the "
              f"ring, {'it' if one else 'they'} can be removed from there.")
    return 0
