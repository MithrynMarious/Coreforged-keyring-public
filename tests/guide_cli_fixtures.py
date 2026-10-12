"""`coreforged-mcp claim` and `coreforged-mcp decode` run through main() under the test's scratch HOME, and the guides they read.

load_gateway() loads the gateway's modules from this checkout after the test's HOME is set, so the paths they work out when
they are imported (identity.json, the KeyRing store, ~/.coreforged/guides/) are the scratch ones, and registers them under
their dotted names for this test only, so main()'s imports at call time reach them. The online shard check is the one thing
replaced, and any other reach for the network fails the test. run() is `coreforged-mcp --quiet <args>` in this process.

The guides are built as the suite's other guide tests build them (test_s31_h1_refuse_dont_rewrite.py): the whole-file
envelope the product download writes for GUIDE.md, made with the decoder's own encryption, and encode_guide's sections.
Every shard and guide here is made up.
"""
import importlib.util
import os
import sys
import types
import urllib.request
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp"
PLUGIN = SRC / "plugins" / "keyring"
SHARD = "5" * 64
OTHER_SHARD = "6" * 64  # a guide locked for this shard is not the buyer's
PRODUCT = "coreforgedmcp-keyring"


def _load_as(monkeypatch, dotted_name, path):
    spec = importlib.util.spec_from_file_location(dotted_name, path)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, dotted_name, module)
    spec.loader.exec_module(module)
    return module


def load_gateway(monkeypatch, product=PRODUCT):
    """The gateway's CLI and the modules it reaches, loaded fresh under the scratch HOME, with a shard check that answers
    ``product`` for any shard."""
    def no_network(*args, **kwargs):
        raise AssertionError("a test reached for the network")

    monkeypatch.setattr(urllib.request, "urlopen", no_network)
    _load_as(monkeypatch, "coreforged_mcp.cfmcp_welcome", SRC / "cfmcp_welcome.py")
    crypto = _load_as(monkeypatch, "coreforged_mcp.plugins.keyring.cfkr_crypto", PLUGIN / "cfkr_crypto.py")
    monkeypatch.setattr(crypto, "_restrict_file_permissions", lambda path: None)  # icacls is a process per call on Windows
    decode = _load_as(monkeypatch, "coreforged_mcp.cfmcp_guidebook_decode", SRC / "cfmcp_guidebook_decode.py")
    identity = _load_as(monkeypatch, "coreforged_mcp.cfmcp_identity", SRC / "cfmcp_identity.py")
    monkeypatch.setattr(identity, "verify_shard", lambda shard: {
        "product": product, "email_masked": "b***@example.com", "activated_at": "2026-10-11T00:00:00Z",
        "capabilities": []})
    cli = _load_as(monkeypatch, "_guide_cli_fixtures_cli", SRC / "cfmcp_cli.py")
    return types.SimpleNamespace(cli=cli, decode=decode, identity=identity, crypto=crypto,
                                 home=Path(os.path.expanduser("~")))


def run(gateway, monkeypatch, capsys, *args, cwd=None) -> tuple[int, str, str]:
    """`coreforged-mcp --quiet <args>` through main(), from ``cwd`` when given: (exit status, stdout, stderr)."""
    if cwd is not None:
        monkeypatch.chdir(cwd)
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "--quiet", *args])
    capsys.readouterr()
    try:
        gateway.cli.main()
        code = 0
    except SystemExit as e:
        code = 0 if e.code is None else e.code if isinstance(e.code, int) else 1
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def whole_file(decode, cleartext: bytes, shard=SHARD, product=PRODUCT, filename="GUIDE.md") -> bytes:
    """``cleartext`` in the whole-file envelope the download writes for GUIDE.md: eight lines, LF, no trailing newline."""
    token = decode._fernet_encrypt(cleartext, decode.derive_key(shard, product)).decode("ascii")
    return "\n".join([
        "<!-- GUIDEBOOK-FORMAT: afm-journey v2 -->",
        "<!-- ENCRYPTED: shard-required -->",
        f"<!-- Source: {filename} — whole-file encrypted for per-buyer delivery -->",
        "<!-- CIPHERTEXT:1 -->",
        token,
        "<!-- /CIPHERTEXT:1 -->",
        "<!-- WATERMARK: 0123456789abcdef -->",
        "<!-- /ENCRYPTED -->",
    ]).encode("utf-8")


SECTIONED = (
    "# Made-up guide\n"
    "Read this part first.\n"
    "<!-- ENCRYPTED: shard-required -->\n"
    "The locked step, made up.\n"
    "<!-- /ENCRYPTED -->\n"
    "The last plain line.\n"
)


def per_section(decode, source: str = SECTIONED, shard=SHARD, product=PRODUCT) -> bytes:
    """``source`` with each ENCRYPTED section locked, as encode_guide writes a guidebook."""
    return decode.encode_guide(source, shard, product).encode("utf-8")


def put(path: Path, data: bytes) -> bytes:
    """Write exact bytes (no newline translation) and return them."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data
