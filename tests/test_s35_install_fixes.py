# INTENT: code does print 'locked (the Activation code you typed didn't open it)' in place of wrong_shard in decode's summary when the buyer typed --shard (WS1b; F22); check expects 'wrong_shard' in the output; spec says his sixth batch, WS1b.
"""EPIC-BIAB-261 S-35 -- Sunday-gating install fixes from walkie 107.

Covers the cli.py / guidebook_decode.py slice of S-35:
  F-38: `coreforged-mcp init --loadout <name>` writes the COREFORGED_LOADOUT
        env block into the generated .mcp.json entry.
  F-34: `install-plugin` also installs bundled skills/*.md to
        ~/.claude/skills/<name>/SKILL.md, with --no-skills to opt out.
  F-36: `decode` distinguishes "wrong product" from "wrong shard" when the
        product slug was defaulted from a stored identity that doesn't match
        the file being decoded, instead of blaming the shard.

All tests run offline against a scratch HOME (no real ~/.coreforged or
~/.claude is touched) and load cli.py plus the exact repo copies of
guidebook_decode.py/identity.py/welcome.py under their real dotted names in
sys.modules, monkeypatch-scoped -- dam_fixtures.py's docstring documents that
the pip-installed coreforged_mcp in site-packages can be a stale, materially
different copy, and cli.py's commands reach these modules via lazy
`from coreforged_mcp.X import Y` package-absolute imports at call time.
"""
import importlib.util
import json
import os
import sys
import zipfile
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp"

from dam_fixtures import load_guidebook_decode


def _load_as(monkeypatch, dotted_name, path):
    """Load `path` fresh and register it under `dotted_name` in sys.modules
    for the duration of this test (monkeypatch reverts it afterward), so a
    lazy `from <dotted_name> import X` elsewhere resolves to THIS file.
    """
    spec = importlib.util.spec_from_file_location(dotted_name, path)
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, dotted_name, mod)
    spec.loader.exec_module(mod)
    return mod


def _scratch_cli(monkeypatch, tmp_path):
    """Load cli.py plus the real guidebook_decode/identity/welcome modules,
    all computing their ~/.coreforged and ~/.claude paths against a scratch
    home under tmp_path instead of the real user home directory.
    """
    home = tmp_path / "home"
    home.mkdir()
    real_expanduser = os.path.expanduser
    monkeypatch.setattr(
        os.path, "expanduser",
        lambda p: str(home) if p == "~" else real_expanduser(p),
    )
    # Order matters: these compute MARKER_DIR/IDENTITY_FILE/etc. as
    # module-level constants at exec time, so they must load AFTER the
    # expanduser patch above to pick up the scratch home.
    _load_as(monkeypatch, "coreforged_mcp.cfmcp_welcome", SRC / "cfmcp_welcome.py")
    _load_as(monkeypatch, "coreforged_mcp.cfmcp_guidebook_decode", SRC / "cfmcp_guidebook_decode.py")
    _load_as(monkeypatch, "coreforged_mcp.cfmcp_identity", SRC / "cfmcp_identity.py")
    cli = _load_as(monkeypatch, "_s35_cli", SRC / "cfmcp_cli.py")
    return cli, home


# --- F-38: init --loadout -------------------------------------------------

def test_init_loadout_writes_env_block(monkeypatch, tmp_path):
    cli, _home = _scratch_cli(monkeypatch, tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "--quiet", "init", "--loadout", "analytics"])

    cli.main()

    config = json.loads((tmp_path / ".mcp.json").read_text(encoding="utf-8"))
    entry = config["mcpServers"]["coreforged"]
    assert entry["command"] == "coreforged-mcp"
    assert entry["env"] == {"COREFORGED_LOADOUT": "analytics", "COREFORGED_CALLER": "dam"}


def test_init_without_loadout_omits_env_block(monkeypatch, tmp_path):
    """Regression guard: plain `init` (no --loadout) keeps generating the
    env-less entry it always did -- this flag is additive, not a behavior
    change for the existing no-argument call."""
    cli, _home = _scratch_cli(monkeypatch, tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "--quiet", "init"])

    cli.main()

    config = json.loads((tmp_path / ".mcp.json").read_text(encoding="utf-8"))
    assert "env" not in config["mcpServers"]["coreforged"]


# --- F-34: install-plugin skills copy -------------------------------------

def _build_plugin_zip(zip_path: Path):
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("plugin/plugin.json", json.dumps({
            "name": "demo-analytics", "version": "0.1.0", "type": "native",
            "module": "server", "mcp_attr": "mcp", "default": False,
        }))
        zf.writestr("plugin/server.py", "# demo plugin\n")
        zf.writestr("skills/foo-skill.md", "---\nname: foo-skill\ndescription: \"does foo\"\n---\n\nFoo body.\n")
        zf.writestr("skills/bar-skill.md", "---\nname: bar-skill\n---\n\nBar body.\n")


def test_install_plugin_copies_skills_to_claude_dir(monkeypatch, tmp_path, capsys):
    cli, home = _scratch_cli(monkeypatch, tmp_path)
    zip_path = tmp_path / "demo-analytics.zip"
    _build_plugin_zip(zip_path)
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "--quiet", "install-plugin", str(zip_path)])

    cli.main()

    foo = home / ".claude" / "skills" / "foo-skill" / "SKILL.md"
    bar = home / ".claude" / "skills" / "bar-skill" / "SKILL.md"
    assert foo.read_text(encoding="utf-8") == "---\nname: foo-skill\ndescription: \"does foo\"\n---\n\nFoo body.\n"
    assert bar.read_text(encoding="utf-8") == "---\nname: bar-skill\n---\n\nBar body.\n"
    assert (home / ".coreforged" / "plugins" / "demo-analytics" / "server.py").is_file()

    out = capsys.readouterr().out
    assert "Installed 2 skill(s)" in out
    assert "foo-skill" in out and "bar-skill" in out


def test_install_plugin_no_skills_flag_skips_copy(monkeypatch, tmp_path, capsys):
    cli, home = _scratch_cli(monkeypatch, tmp_path)
    zip_path = tmp_path / "demo-analytics.zip"
    _build_plugin_zip(zip_path)
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "--quiet", "install-plugin", str(zip_path), "--no-skills"])

    cli.main()

    assert not (home / ".claude" / "skills").exists()
    assert (home / ".coreforged" / "plugins" / "demo-analytics" / "server.py").is_file()

    out = capsys.readouterr().out
    assert "Installed plugin 'demo-analytics'" in out
    assert "skill(s)" not in out


# --- guidebook_decode.peek_plugin_name (unit) -----------------------------

def test_peek_plugin_name_reads_nested_plugin_json(tmp_path):
    gmod = load_guidebook_decode("_s35_peek_nested")
    root = tmp_path / "unzipped"
    (root / "plugin").mkdir(parents=True)
    (root / "plugin" / "plugin.json").write_text(json.dumps({"name": "digital-analytics"}), encoding="utf-8")

    assert gmod.peek_plugin_name(str(root)) == "digital-analytics"


def test_peek_plugin_name_returns_none_when_absent(tmp_path):
    gmod = load_guidebook_decode("_s35_peek_absent")
    root = tmp_path / "unzipped"
    root.mkdir()
    (root / "GUIDE.md").write_text("plain text\n", encoding="utf-8")

    assert gmod.peek_plugin_name(str(root)) is None


# --- F-36: decode wrong-product vs wrong-shard ----------------------------

KEYRING_SHARD = "a" * 64
DA_SHARD = "b" * 64


def _write_multi_product_identity(home: Path):
    identity_dir = home / ".coreforged"
    identity_dir.mkdir(parents=True, exist_ok=True)
    (identity_dir / "identity.json").write_text(json.dumps({
        "products": {
            # Insertion order matters: this is the one load_auto_identity()
            # defaults to (load_identity()/load_all_identities() pick
            # next(iter(products))), and it is deliberately NOT the product
            # the guide file below was encrypted for.
            "coreforgedmcp-keyring": {"shard": KEYRING_SHARD, "email_masked": "k***@e***.com"},
            "digital-analytics-manager": {"shard": DA_SHARD, "email_masked": "k***@e***.com"},
        }
    }), encoding="utf-8")


def test_decode_with_a_shard_named_alone_decodes_as_the_product_it_is_recorded_under(monkeypatch, tmp_path, capsys):
    """Walkie 107 F-36: a machine with KeyRing already claimed runs
    `decode <folder> --shard <the DA shard>` (no --product). The shard used to
    be paired with the defaulted product, so every file failed and decode named
    that product and pointed at --product/claim. A shard named alone now goes
    with the product it is recorded under, so the DA guide opens and there is
    no wrong product to report.
    """
    # INTENT: code does decode with a shard named alone as the product it is recorded under (DA, in identity.json);
    # check expected (this test, from S-35 F-36) the shard paired with the defaulted product, the decode failing with
    # exit 1 and that product named; spec says the product owner's "Full" (2026-10-11): each guide's shard is chosen
    # by the guide's own product, and a --shard named alone goes with the product it is recorded under.
    cli, home = _scratch_cli(monkeypatch, tmp_path)
    _write_multi_product_identity(home)

    gmod = sys.modules["coreforged_mcp.cfmcp_guidebook_decode"]
    encoded = gmod.encode_guide(
        "<!-- ENCRYPTED: shard-required -->\nsome DA setup text\n<!-- /ENCRYPTED -->\n",
        DA_SHARD, "digital-analytics-manager",
    )
    folder = tmp_path / "unzipped"
    folder.mkdir()
    (folder / "GUIDE.md").write_text(encoded, encoding="utf-8")

    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "--quiet", "decode", str(folder), "--shard", DA_SHARD])

    cli.main()  # returns: no SystemExit, so the exit status is 0

    captured = capsys.readouterr()
    assert "Decrypted 1 of 1 file(s):" in captured.out and "GUIDE.md: decoded" in captured.out, captured.err
    decoded = (folder / "GUIDE.md").read_text(encoding="utf-8")
    assert "some DA setup text" in decoded and "CIPHERTEXT" not in decoded
    # INTENT: code does print the folder hint ("... don't open for any product claimed on this machine") only when no
    # file in the folder opened, and this one did; check expected "stored identity is for" absent from stderr, words
    # the hint no longer has, so the check would pass for any hint; spec says the Magistrate's approval of addendum
    # item 10 (2026-10-12).
    assert "don't open for any product claimed on this machine" not in captured.err


def test_decode_explicit_product_keeps_plain_wrong_shard_report(monkeypatch, tmp_path, capsys):
    """Control: when --product is given explicitly (not defaulted) and it's
    still wrong, behavior is unchanged -- the per-file wrong_shard listing,
    not the folder hint (there's nothing to blame on a default
    when the caller named the product themselves)."""
    cli, home = _scratch_cli(monkeypatch, tmp_path)
    _write_multi_product_identity(home)

    gmod = sys.modules["coreforged_mcp.cfmcp_guidebook_decode"]
    encoded = gmod.encode_guide(
        "<!-- ENCRYPTED: shard-required -->\nsome DA setup text\n<!-- /ENCRYPTED -->\n",
        DA_SHARD, "digital-analytics-manager",
    )
    folder = tmp_path / "unzipped"
    folder.mkdir()
    (folder / "GUIDE.md").write_text(encoded, encoding="utf-8")

    monkeypatch.setattr(sys, "argv", [
        "coreforged-mcp", "--quiet", "decode", str(folder),
        "--shard", DA_SHARD, "--product", "coreforgedmcp-keyring",
    ])

    with pytest.raises(SystemExit) as exc_info:  # explicit --product: the plain report, then exit 1 (every file failed)
        cli.main()
    assert exc_info.value.code == 1

    captured = capsys.readouterr()
    # INTENT: code does print the folder hint ("... don't open for any product claimed on this machine") only when no
    # product was named; check expected "stored identity is for" absent from stderr, words the hint no longer has, so
    # the check would pass for any hint; spec says the Magistrate's approval of addendum item 10 (2026-10-12).
    assert "don't open for any product claimed on this machine" not in captured.err
    assert "locked (the Activation code you typed didn't open it)" in captured.out
