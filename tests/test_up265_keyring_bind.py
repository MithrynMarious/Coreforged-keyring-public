"""`coreforged-mcp keyring bind SECRET HOST [HOST ...] [--custom]` and `keyring unbind SECRET [HOST ...]`
(LAUNCHTRAIN-266 S-08, bullets S08w and S08x).

The Magistrate ruled that the subcommand goes into 1.4.0 if it sized small, reusing cfkr_hostbind_cli: a pipx install
can't run `python -m coreforged_mcp.plugins.keyring.hostbind_cli`, and `coreforged-mcp` always reaches its own package.
It runs that module's own bind on the manifest the server reads, so its checks and its messages are the module's, and
its --help reuses the sentence he approved for the command's README row. He approved the addendum's clean refusal
(item 12): a manifest the command can't read, that isn't a JSON object or that it can't write is refused in one line,
the first two in cfkr_intake.py's existing sentences and the write in the one new sentence, and a failed write leaves no
.tmp beside the manifest. He approved unbind too (item 13), with its own help line, through the same helper, so the
refusals hold for both commands; and the module fix that makes unbind's line true: naming every bound host leaves an
empty list, which binds the secret to no host at all, and the line now shows `-> []`. Unbind never creates a binding:
naming a host on a secret that has none leaves it with none (the lead's fix under the same answer). Each write goes
through a temp file of its own beside the manifest, so two writes at once can't share one half-written file. Every test
runs under a scratch HOME with fabricated names; no store is decrypted.
"""
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from checkout_fixtures import child_env

SRC = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp"
PLUGIN = SRC / "plugins" / "keyring"
TEMPLATE = PLUGIN / "cfkr_secret_manifest.json"
# The approved sentence, as --help shows it (the README's row has backticks around --custom).
SENTENCE = "Bind a secret to the hosts you name; add --custom for a service KeyRing does not know"
UNBIND_SENTENCE = "Remove the hosts you name from a secret's binding; name none to clear it"
PLAIN = {"secrets": {"acme-tok": {"service": "acme"}}}
BOUND = {"secrets": {"acme-tok": {"service": "acme", "hosts": ["a.example.test", "b.example.test"]}}}
CUSTOM = {"secrets": {"acme-tok": {"service": "acme", "custom": True, "hosts": ["api.example.test"]}}}
# Each command on a manifest it changes: the manifest, the command's arguments, and the hosts it leaves.
CHANGES = {"bind": (PLAIN, ["acme-tok", "api.example.test"], ["api.example.test"]),
           "unbind": (BOUND, ["acme-tok", "b.example.test"], ["a.example.test"])}


def _load(path, name):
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
    for var in ("COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER", "KEYRING_SECRET_STORE"):
        monkeypatch.delenv(var, raising=False)
    _a_person_answers(monkeypatch)
    return h


def _a_person_answers(monkeypatch):
    """The person at the console: a bind (or an unbind that clears the binding) asks for the key's name, and the stand-in
    types the name the question asks for."""
    if str(PLUGIN) not in sys.path:
        sys.path.insert(0, str(PLUGIN))
    import cfkr_intake
    monkeypatch.setattr(cfkr_intake, "_stdin_is_terminal", lambda: True)
    monkeypatch.setattr(cfkr_intake, "_console_answer", lambda prompt: prompt.split("type the key's name, ", 1)[1].split(", and press Enter", 1)[0], raising=False)


def _manifest(home, doc=PLAIN) -> Path:
    path = home / ".coreforged" / "keyring" / "secret_manifest.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def _keyring(monkeypatch, *args) -> int:
    """`coreforged-mcp keyring <args>` in this process; its exit code."""
    cli = _load(SRC / "cfmcp_cli.py", "_up265_bind_cli")
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "--quiet", "keyring", *args])
    try:
        cli.main()
    except SystemExit as exited:
        return exited.code
    return 0


def _bind(monkeypatch, *args) -> int:
    """`coreforged-mcp keyring bind <args>` in this process; its exit code."""
    return _keyring(monkeypatch, "bind", *args)


def test_the_command_binds_the_hosts_named_on_the_manifest_the_server_reads(home):
    manifest = _manifest(home)
    code = ("import sys; sys.argv = ['coreforged-mcp', '--quiet', *sys.argv[1:]]; "
            "import os, coreforged_mcp; sys.path.insert(0, os.path.join(os.path.dirname(coreforged_mcp.__file__), "
            "'plugins', 'keyring')); import cfkr_intake; cfkr_intake._stdin_is_terminal = lambda: True; "
            "cfkr_intake._console_answer = lambda prompt: 'acme-tok'; "  # the person at the console types the name
            "from coreforged_mcp.cfmcp_cli import main; main()")
    ran = subprocess.run([sys.executable, "-c", code, "keyring", "bind", "acme-tok", "b.example.test", "a.example.test"],
                         capture_output=True, text=True, env=child_env(home, drop=("KEYRING_SECRET_STORE",)),
                         cwd=str(home), timeout=120)
    assert ran.returncode == 0, ran.stderr
    assert ran.stdout.strip() == "bound acme-tok: (none) -> ['a.example.test', 'b.example.test'] (custom: unchanged)"
    assert json.loads(manifest.read_text(encoding="utf-8"))["secrets"]["acme-tok"] == {
        "service": "acme", "hosts": ["a.example.test", "b.example.test"]}
    server = _load(PLUGIN / "cfkr_server.py", "_up265_bind_server")
    assert server._host_binding("acme-tok") == ["a.example.test", "b.example.test"]
    assert not server._service_is_custom("acme-tok")


def test_custom_marks_the_secret_custom(home, monkeypatch, capsys):
    manifest = _manifest(home)
    assert _bind(monkeypatch, "acme-tok", "api.example.test", "--custom") == 0
    assert capsys.readouterr().out.strip() == "bound acme-tok: (none) -> ['api.example.test'] (custom: true)"
    assert json.loads(manifest.read_text(encoding="utf-8"))["secrets"]["acme-tok"]["custom"] is True
    assert _load(PLUGIN / "cfkr_server.py", "_up265_bind_server_custom")._service_is_custom("acme-tok")


@pytest.mark.parametrize("doc,args", [
    (PLAIN, ["acme-tok", "*.example.test", "--custom"]),
    ({"secrets": {"acme-tok": {"service": "acme", "custom": True, "hosts": ["api.example.test"]}}},
     ["acme-tok", "*.example.test"]),
], ids=["made custom here", "already custom"])
def test_a_wildcard_for_a_custom_secret_is_refused_and_nothing_is_written(home, monkeypatch, capsys, doc, args):
    manifest = _manifest(home, doc)
    before = manifest.read_bytes()
    assert _bind(monkeypatch, *args) == 1
    assert capsys.readouterr().err == "error: a custom secret must be bound to exact hosts, not a wildcard.\n"
    assert manifest.read_bytes() == before


def test_an_unknown_secret_is_refused_and_nothing_is_written(home, monkeypatch, capsys):
    manifest = _manifest(home)
    before = manifest.read_bytes()
    assert _bind(monkeypatch, "nope", "api.example.test") == 1
    assert capsys.readouterr().err == "error: 'nope' is not in the manifest.\n"
    assert manifest.read_bytes() == before


def test_with_no_manifest_anywhere_nothing_is_written_not_even_the_packaged_template(home, monkeypatch, capsys):
    before = TEMPLATE.read_bytes()
    assert _bind(monkeypatch, "acme-tok", "api.example.test") == 1
    assert capsys.readouterr().err == "error: 'acme-tok' is not in the manifest.\n"
    assert TEMPLATE.read_bytes() == before
    assert not (home / ".coreforged" / "keyring" / "secret_manifest.json").exists()


def test_a_host_that_is_not_one_is_refused(home, monkeypatch, capsys):
    manifest = _manifest(home)
    before = manifest.read_bytes()
    assert _bind(monkeypatch, "acme-tok", "https://api.example.test/x") == 1
    assert capsys.readouterr().err == "error: not valid host(s): https://api.example.test/x\n"
    assert manifest.read_bytes() == before


def test_a_host_already_bound_is_kept_once(home, monkeypatch, capsys):
    manifest = _manifest(home, {"secrets": {"acme-tok": {"service": "acme", "hosts": ["api.example.test"]}}})
    assert _bind(monkeypatch, "acme-tok", "api.example.test") == 0
    assert capsys.readouterr().out.strip() == (
        "bound acme-tok: ['api.example.test'] -> ['api.example.test'] (custom: unchanged)")
    assert json.loads(manifest.read_text(encoding="utf-8"))["secrets"]["acme-tok"]["hosts"] == ["api.example.test"]


def test_bind_never_opens_the_store(home, monkeypatch):
    manifest = _manifest(home)
    store = manifest.parent / ".secrets.json"
    store.write_text('{"__coreforged_encrypted__": true, "v": 1, "data": "x",}', encoding="utf-8")  # won't decrypt
    before = store.read_bytes()
    assert _bind(monkeypatch, "acme-tok", "api.example.test") == 0
    assert store.read_bytes() == before
    assert "api.example.test" in json.loads(manifest.read_text(encoding="utf-8"))["secrets"]["acme-tok"]["hosts"]


@pytest.mark.parametrize("command", ["bind", "unbind"])
def test_the_manifest_is_the_one_the_server_reads_when_the_command_runs(home, monkeypatch, tmp_path, command):
    # The module resolves its default once, when it is first imported. Here that happens under another HOME,
    # with no manifest of its own, so its default is the packaged template.
    other = tmp_path / "other-home"
    other.mkdir()
    monkeypatch.setenv("HOME", str(other))
    monkeypatch.setenv("USERPROFILE", str(other))
    if str(PLUGIN) not in sys.path:
        sys.path.insert(0, str(PLUGIN))
    monkeypatch.delitem(sys.modules, "cfkr_hostbind_cli", raising=False)
    import cfkr_hostbind_cli  # noqa: F401
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    doc, args, left = CHANGES[command]
    manifest = _manifest(home, doc)
    template = TEMPLATE.read_bytes()
    assert _keyring(monkeypatch, command, *args) == 0
    assert json.loads(manifest.read_text(encoding="utf-8"))["secrets"]["acme-tok"]["hosts"] == left
    assert TEMPLATE.read_bytes() == template


def test_help_uses_the_approved_sentence(monkeypatch, capsys):
    cli = _load(SRC / "cfmcp_cli.py", "_up265_bind_help")
    assert cli.KEYRING_BIND_HELP == SENTENCE
    for argv in (["keyring", "--help"], ["keyring", "bind", "--help"]):
        monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "--quiet", *argv])
        with pytest.raises(SystemExit):
            cli.main()
        out = " ".join(capsys.readouterr().out.split())
        assert SENTENCE in out, argv
    # The module's own help for --custom, and the usage the README's row abbreviates.
    assert ("also mark the secret custom, opening the generic caller-directed path (off by default; refused with "
            "a wildcard host)") in out
    assert "usage: coreforged-mcp keyring bind [-h] [--custom] SECRET HOST [HOST ...]" in out


# --- a manifest the command can't read or write ---------------------------------------------------------------------

def _refuse_replace(monkeypatch):
    """The manifest's replace is refused, as a read-only manifest refuses it on Windows."""
    def refuse(src, dst):
        raise PermissionError(13, "Access is denied", str(dst))
    monkeypatch.setattr(os, "replace", refuse)


@pytest.mark.parametrize("command", ["bind", "unbind"])
@pytest.mark.parametrize("raw,error", [
    (b"{not json", "JSONDecodeError"),
    (json.dumps(PLAIN).encode("utf-16"), "UnicodeDecodeError"),
], ids=["not JSON", "not UTF-8"])
def test_a_manifest_the_command_cannot_read_is_refused_in_one_line(home, monkeypatch, capsys, raw, error, command):
    manifest = _manifest(home)
    manifest.write_bytes(raw)
    assert _keyring(monkeypatch, command, *CHANGES[command][1]) == 1
    printed = capsys.readouterr()
    assert printed.err == f"error: '{manifest}' could not be read ({error}); nothing was written.\n"
    assert printed.out == ""
    assert manifest.read_bytes() == raw


@pytest.mark.parametrize("command", ["bind", "unbind"])
def test_a_manifest_that_is_not_a_json_object_is_refused_in_one_line(home, monkeypatch, capsys, command):
    manifest = _manifest(home, ["acme-tok"])
    before = manifest.read_bytes()
    assert _keyring(monkeypatch, command, *CHANGES[command][1]) == 1
    printed = capsys.readouterr()
    assert printed.err == f"error: '{manifest}' is not a JSON object; nothing was written.\n"
    assert printed.out == ""
    assert manifest.read_bytes() == before


@pytest.mark.parametrize("command", ["bind", "unbind"])
def test_a_manifest_the_command_cannot_write_is_refused_in_one_line_and_nothing_is_left_beside_it(
        home, monkeypatch, capsys, command):
    doc, args, _ = CHANGES[command]
    manifest = _manifest(home, doc)
    before = manifest.read_bytes()
    _refuse_replace(monkeypatch)
    assert _keyring(monkeypatch, command, *args) == 1
    printed = capsys.readouterr()
    assert printed.err == (f"error: the manifest at '{manifest}' could not be written (PermissionError); "
                           "nothing was changed.\n")
    assert printed.out == ""
    assert manifest.read_bytes() == before
    assert sorted(p.name for p in manifest.parent.iterdir()) == ["secret_manifest.json"]


@pytest.mark.parametrize("command", ["bind", "unbind"])
def test_the_module_run_by_itself_leaves_no_tmp_when_its_write_fails(home, monkeypatch, tmp_path, command):
    hostbind = _load(PLUGIN / "cfkr_hostbind_cli.py", "_up265_bind_module")
    doc, args, _ = CHANGES[command]
    folder = tmp_path / "ring"
    folder.mkdir()
    manifest = folder / "secret_manifest.json"
    manifest.write_text(json.dumps(doc), encoding="utf-8")
    _refuse_replace(monkeypatch)
    with pytest.raises(PermissionError):  # run by itself, the module still reports with a traceback
        hostbind.main(["--manifest", str(manifest), command, *args])
    assert sorted(p.name for p in folder.iterdir()) == ["secret_manifest.json"]


# --- the module's write: a temp file of its own ---------------------------------------------------------------------

def _ring_with(tmp_path, doc=PLAIN):
    """The module's _save, a folder that holds only a manifest, and the manifest."""
    hostbind = _load(PLUGIN / "cfkr_hostbind_cli.py", "_up265_bind_module_save")
    folder = tmp_path / "ring"
    folder.mkdir()
    manifest = folder / "secret_manifest.json"
    manifest.write_text(json.dumps(doc), encoding="utf-8")
    return hostbind, folder, manifest


def test_each_manifest_write_gets_its_own_temp_file_in_the_manifests_folder(tmp_path, monkeypatch):
    hostbind, folder, manifest = _ring_with(tmp_path)
    replaced = os.replace
    used = []

    def watch(src, dst):
        used.append(Path(src))
        replaced(src, dst)

    monkeypatch.setattr(os, "replace", watch)
    hostbind._save(str(manifest), BOUND)
    hostbind._save(str(manifest), PLAIN)
    assert len(used) == 2 and used[0] != used[1], used
    assert all(temp.parent.samefile(folder) for temp in used), used
    assert all(temp.name.startswith("secret_manifest.json.") and temp.name.endswith(".tmp") for temp in used), used


def test_a_save_leaves_nothing_but_the_manifest_and_writes_it_as_it_always_did(tmp_path):
    hostbind, folder, manifest = _ring_with(tmp_path)
    doc = {"secrets": {"acme-tok": {"service": "acme", "hosts": ["a.example.test"], "note": "café"}}}
    hostbind._save(str(manifest), doc)
    assert sorted(p.name for p in folder.iterdir()) == ["secret_manifest.json"]
    # Indent 2, no ASCII escapes, one trailing newline, UTF-8, and the platform's own line ending.
    expected = (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").replace("\n", os.linesep).encode("utf-8")
    assert manifest.read_bytes() == expected


@pytest.mark.parametrize("fails", ["the replace is refused", "the write fails"])
def test_a_write_that_fails_removes_its_temp_file_leaves_the_manifest_and_raises(tmp_path, monkeypatch, fails):
    hostbind, folder, manifest = _ring_with(tmp_path, BOUND)
    before = manifest.read_bytes()
    if fails == "the replace is refused":
        _refuse_replace(monkeypatch)
        doc, error = PLAIN, PermissionError
    else:
        doc, error = {"secrets": {"acme-tok": object()}}, TypeError  # json.dump stops partway through the file
    with pytest.raises(error):
        hostbind._save(str(manifest), doc)
    assert manifest.read_bytes() == before
    assert sorted(p.name for p in folder.iterdir()) == ["secret_manifest.json"]


# --- keyring unbind -------------------------------------------------------------------------------------------------

def test_unbind_takes_the_hosts_named_off_and_keeps_the_rest(home, monkeypatch, capsys):
    manifest = _manifest(home, BOUND)
    assert _keyring(monkeypatch, "unbind", "acme-tok", "a.example.test") == 0
    assert capsys.readouterr().out.strip() == (
        "unbound acme-tok: ['a.example.test', 'b.example.test'] -> ['b.example.test']")
    assert json.loads(manifest.read_text(encoding="utf-8"))["secrets"]["acme-tok"]["hosts"] == ["b.example.test"]
    assert _load(PLUGIN / "cfkr_server.py", "_up265_unbind_server")._host_binding("acme-tok") == ["b.example.test"]


def test_unbind_with_no_host_clears_the_binding_and_leaves_custom_as_it_was(home, monkeypatch, capsys):
    manifest = _manifest(home, CUSTOM)
    assert _keyring(monkeypatch, "unbind", "acme-tok") == 0
    assert capsys.readouterr().out.strip() == "unbound acme-tok: ['api.example.test'] -> (no binding)"
    assert json.loads(manifest.read_text(encoding="utf-8"))["secrets"]["acme-tok"] == {"service": "acme", "custom": True}
    assert _load(PLUGIN / "cfkr_server.py", "_up265_unbind_server_clear")._host_binding("acme-tok") is None


@pytest.mark.parametrize("door", ["coreforged-mcp", "the module by itself"])
def test_unbinding_every_host_by_name_shows_the_empty_list_it_leaves(home, monkeypatch, capsys, door):
    manifest = _manifest(home, BOUND)
    hosts = ["a.example.test", "b.example.test"]
    if door == "coreforged-mcp":
        assert _keyring(monkeypatch, "unbind", "acme-tok", *hosts) == 0
    else:
        hostbind = _load(PLUGIN / "cfkr_hostbind_cli.py", "_up265_unbind_module")
        assert hostbind.main(["--manifest", str(manifest), "unbind", "acme-tok", *hosts]) == 0
    assert capsys.readouterr().out.strip() == "unbound acme-tok: ['a.example.test', 'b.example.test'] -> []"
    # The empty list stays, and the server reads it as a binding to no host: the stricter behavior, now named.
    assert json.loads(manifest.read_text(encoding="utf-8"))["secrets"]["acme-tok"]["hosts"] == []
    assert _load(PLUGIN / "cfkr_server.py", "_up265_unbind_server_empty")._host_binding("acme-tok") == []


@pytest.mark.parametrize("door", ["coreforged-mcp", "the module by itself"])
def test_unbinding_a_host_from_a_secret_never_bound_leaves_it_unbound(home, monkeypatch, capsys, door):
    # A known service's key with no binding goes to the service's fixed host. "hosts": [] would bind it to no host at
    # all, so a key that worked would be refused for every host: unbind must not create a binding it was asked to
    # shrink. No request is made here; the host is only a name in the scratch manifest.
    manifest = _manifest(home, {"secrets": {"gh-tok": {"service": "github"}}})
    if door == "coreforged-mcp":
        assert _keyring(monkeypatch, "unbind", "gh-tok", "api.github.com") == 0
    else:
        hostbind = _load(PLUGIN / "cfkr_hostbind_cli.py", "_up265_unbind_module_never")
        assert hostbind.main(["--manifest", str(manifest), "unbind", "gh-tok", "api.github.com"]) == 0
    assert capsys.readouterr().out.strip() == "unbound gh-tok: (none) -> (no binding)"
    assert json.loads(manifest.read_text(encoding="utf-8"))["secrets"]["gh-tok"] == {"service": "github"}
    assert _load(PLUGIN / "cfkr_server.py", "_up265_unbind_server_never")._host_binding("gh-tok") is None


def test_unbind_refuses_an_unknown_secret_and_writes_nothing(home, monkeypatch, capsys):
    manifest = _manifest(home, BOUND)
    before = manifest.read_bytes()
    assert _keyring(monkeypatch, "unbind", "nope", "a.example.test") == 1
    assert capsys.readouterr().err == "error: 'nope' is not in the manifest.\n"
    assert manifest.read_bytes() == before


def test_unbind_help_uses_its_sentence(monkeypatch, capsys):
    cli = _load(SRC / "cfmcp_cli.py", "_up265_unbind_help")
    assert cli.KEYRING_UNBIND_HELP == UNBIND_SENTENCE
    for argv in (["keyring", "--help"], ["keyring", "unbind", "--help"]):
        monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "--quiet", *argv])
        with pytest.raises(SystemExit):
            cli.main()
        out = " ".join(capsys.readouterr().out.split())
        assert UNBIND_SENTENCE in out, argv
    assert "usage: coreforged-mcp keyring unbind [-h] SECRET [HOST ...]" in out
