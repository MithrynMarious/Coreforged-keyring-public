"""`coreforged-mcp keyring bind SECRET HOST [HOST ...] [--custom]` (LAUNCHTRAIN-266 S-08, bullet S08w).

The Magistrate ruled that the subcommand goes into 1.4.0 if it sized small, reusing cfkr_hostbind_cli: a pipx install
can't run `python -m coreforged_mcp.plugins.keyring.hostbind_cli`, and `coreforged-mcp` always reaches its own package.
It runs that module's own bind on the manifest the server reads, so its checks and its messages are the module's, and
its --help reuses the sentence he approved for the command's README row. A manifest the module can't read or write still
ends in the module's traceback: a clean refusal for it is an addendum choice that waits for his answer. Every test runs
under a scratch HOME with fabricated names; no store is decrypted.
"""
import importlib.util
import json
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
PLAIN = {"secrets": {"acme-tok": {"service": "acme"}}}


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
    return h


def _manifest(home, doc=PLAIN) -> Path:
    path = home / ".coreforged" / "keyring" / "secret_manifest.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def _bind(monkeypatch, *args) -> int:
    """`coreforged-mcp keyring bind <args>` in this process; its exit code."""
    cli = _load(SRC / "cfmcp_cli.py", "_up265_bind_cli")
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "--quiet", "keyring", "bind", *args])
    try:
        cli.main()
    except SystemExit as exited:
        return exited.code
    return 0


def test_the_command_binds_the_hosts_named_on_the_manifest_the_server_reads(home):
    manifest = _manifest(home)
    code = ("import sys; sys.argv = ['coreforged-mcp', '--quiet', *sys.argv[1:]]; "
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


def test_the_manifest_is_the_one_the_server_reads_when_the_command_runs(home, monkeypatch, tmp_path):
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
    manifest = _manifest(home)
    template = TEMPLATE.read_bytes()
    assert _bind(monkeypatch, "acme-tok", "api.example.test") == 0
    assert json.loads(manifest.read_text(encoding="utf-8"))["secrets"]["acme-tok"]["hosts"] == ["api.example.test"]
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
