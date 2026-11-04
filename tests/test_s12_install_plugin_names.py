"""install-plugin and the names it joins into paths.

A plugin's name and each skill's name must be one folder name, or the install is refused before anything changes.
Every check runs before anything is deleted, and an earlier copy stays until the new one has taken its place. An
existing skill is replaced only when the person asks. The license key is written owner-only, and the licensing call's
raw error is never echoed.

Safety: these faults delete and overwrite files, so no test here may reach a real one. "~" points at a scratch home
under tmp_path, asserted before every call, and every delete (shutil.rmtree, os.remove, os.unlink, os.rmdir) is replaced
by a recorder that deletes nothing. A name that is an absolute path is one inside tmp_path.
"""
import json
import os
import shutil
import stat
import sys
import types
import zipfile
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_cli as cli
from coreforged_mcp import cfmcp_licensing

FAKE_KEY = "S12-FAKE-KEY-0000"  # pragma: allowlist secret
PLUGIN = "s12-demo"


@pytest.fixture
def deletes(monkeypatch):
    """Every delete the install could reach, recorded and never done."""
    calls = []

    def recorder(kind):
        def record(path, *args, **kwargs):
            calls.append((kind, os.fspath(path)))
        return record

    for module, name in ((shutil, "rmtree"), (os, "remove"), (os, "unlink"), (os, "rmdir")):
        monkeypatch.setattr(module, name, recorder(name))
    return calls


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A scratch home with an installed plugin, a KeyRing stand-in and a skill, so a delete or write that leaves its
    folder shows."""
    home = tmp_path / "nest" / "home"
    (home / ".coreforged" / "plugins" / "kept-plugin").mkdir(parents=True)
    (home / ".coreforged" / "plugins" / "kept-plugin" / "plugin.json").write_text('{"name": "kept-plugin"}')
    (home / ".coreforged" / "keyring").mkdir()
    (home / ".coreforged" / "keyring" / "vault.db").write_text("stand-in")
    (home / ".claude" / "skills" / "kept-skill").mkdir(parents=True)
    (home / ".claude" / "skills" / "kept-skill" / "SKILL.md").write_text("---\nname: kept-skill\n---\nmine\n")
    real = os.path.expanduser
    monkeypatch.setattr(os.path, "expanduser",
                        lambda p: str(home) + p[1:] if p == "~" or p.startswith(("~/", "~\\")) else real(p))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    assert os.path.expanduser("~") == str(home)
    assert Path(os.path.expanduser("~")).resolve().is_relative_to(tmp_path.resolve())
    return home


def _zip(tmp_path, name=PLUGIN, *, files=None, skills=None, extra=None):
    path = tmp_path / "in" / "s12.zip"
    path.parent.mkdir(exist_ok=True)
    manifest = {"name": name, "version": "0.1.0", "type": "native", **(extra or {})}
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("plugin/plugin.json", json.dumps(manifest))
        for rel, text in (files if files is not None else {"server.py": "# new\n"}).items():
            zf.writestr(f"plugin/{rel}", text)
        for member, text in (skills or {}).items():
            zf.writestr(f"skills/{member}.md", text)
    return path


def _install(zip_path, *, key=None, no_skills=False, replace_skills=False):
    cli.cmd_install_plugin(types.SimpleNamespace(path=str(zip_path), key=key, no_skills=no_skills,
                                                 replace_skills=replace_skills))


def _tree(root: Path) -> dict:
    """Every folder and file under ``root``, with each file's bytes."""
    return {str(p.relative_to(root)): (p.read_bytes() if p.is_file() else None) for p in sorted(root.rglob("*"))}


def _skill(name, body="new"):
    return f"---\nname: {name}\ndescription: s12\n---\n{body}\n"


@pytest.mark.parametrize("name", ["", "..", "ABSOLUTE", "a/../.."], ids=["empty", "dotdot", "absolute", "a-dotdot-dotdot"])
def test_a_plugin_name_that_leaves_the_plugins_folder_is_refused_and_nothing_changes(name, home, deletes, tmp_path,
                                                                                    capsys):
    if name == "ABSOLUTE":
        victim = tmp_path / "victim"
        victim.mkdir()
        (victim / "precious.txt").write_text("keep me")
        name = str(victim)
    zip_path = _zip(tmp_path, name)
    before = _tree(tmp_path)

    with pytest.raises(SystemExit) as exited:
        _install(zip_path)

    assert exited.value.code == 1
    assert deletes == [], "nothing may be deleted for a refused name"
    assert _tree(tmp_path) == before, "the plugins folder, ~/.coreforged and ~/.claude/skills stay exactly as they were"
    assert "nothing was installed" in capsys.readouterr().err


def test_a_skill_named_dotdot_x_is_refused_and_nothing_changes(home, deletes, tmp_path, capsys):
    zip_path = _zip(tmp_path, skills={"evil": _skill("../x")})
    before = _tree(tmp_path)

    with pytest.raises(SystemExit):
        _install(zip_path)

    assert deletes == []
    assert _tree(tmp_path) == before
    assert not (home / ".claude" / "x").exists()
    assert "nothing was installed" in capsys.readouterr().err


def test_two_skills_with_one_name_are_refused_and_nothing_changes(home, deletes, tmp_path, capsys):
    zip_path = _zip(tmp_path, skills={"one": _skill("twin"), "two": _skill("Twin", "other")})
    before = _tree(tmp_path)

    with pytest.raises(SystemExit):
        _install(zip_path)

    assert deletes == []
    assert _tree(tmp_path) == before
    assert "same name" in capsys.readouterr().err


def test_an_entry_the_path_checks_refuse_deletes_nothing_and_keeps_the_earlier_copy(home, deletes, tmp_path):
    earlier = home / ".coreforged" / "plugins" / PLUGIN
    earlier.mkdir()
    (earlier / "server.py").write_text("# old\n")
    zip_path = _zip(tmp_path, files={"server.py": "# new\n", "../escape.txt": "x"})
    before = _tree(tmp_path)

    with pytest.raises(SystemExit):
        _install(zip_path)

    assert deletes == [], "the earlier copy was handed to a delete before the entries were checked"
    assert _tree(tmp_path) == before


def test_an_upgrade_moves_the_earlier_copy_aside_and_deletes_only_that(home, deletes, tmp_path):
    plugins = home / ".coreforged" / "plugins"
    (plugins / PLUGIN).mkdir()
    (plugins / PLUGIN / "server.py").write_text("# old\n")

    _install(_zip(tmp_path))

    assert (plugins / PLUGIN / "server.py").read_text() == "# new\n"
    assert deletes, "the earlier copy is removed once the new one is in place"
    for kind, path in deletes:
        assert os.path.dirname(path) == str(plugins), (kind, path)
        assert os.path.basename(path).startswith((f"_previous-{PLUGIN}-", f"_staging-{PLUGIN}-")), (kind, path)
    previous = [p for _, p in deletes if os.path.basename(p).startswith(f"_previous-{PLUGIN}-")]
    assert len(previous) == 1
    assert (Path(previous[0]) / "server.py").read_text() == "# old\n", "the earlier copy was set aside whole"


def test_an_existing_skill_is_not_replaced_unless_asked(home, deletes, tmp_path, capsys):
    zip_path = _zip(tmp_path, skills={"kept-skill": _skill("kept-skill", "theirs")})
    before = _tree(tmp_path)

    with pytest.raises(SystemExit):
        _install(zip_path)

    assert _tree(tmp_path) == before, "neither the skill nor the plugin changes"
    err = capsys.readouterr().err
    assert "kept-skill" in err and "--replace-skills" in err


def test_an_existing_skill_is_replaced_when_asked(home, deletes, tmp_path):
    text = _skill("kept-skill", "theirs")

    _install(_zip(tmp_path, skills={"kept-skill": text}), replace_skills=True)

    assert (home / ".claude" / "skills" / "kept-skill" / "SKILL.md").read_text(encoding="utf-8") == text
    assert (home / ".coreforged" / "plugins" / PLUGIN / "server.py").is_file()


def test_the_same_skill_again_needs_no_flag(home, deletes, tmp_path):
    text = (home / ".claude" / "skills" / "kept-skill" / "SKILL.md").read_text(encoding="utf-8")

    _install(_zip(tmp_path, skills={"kept-skill": text}))

    assert (home / ".claude" / "skills" / "kept-skill" / "SKILL.md").read_text(encoding="utf-8") == text
    assert (home / ".coreforged" / "plugins" / PLUGIN / "server.py").is_file()


def test_the_license_key_is_written_owner_only(home, deletes, tmp_path, monkeypatch, capsys):
    opened = []
    real_open = os.open

    def spy(path, flags, mode=0o777, *args, **kwargs):
        opened.append((os.path.basename(os.fspath(path)), mode))
        return real_open(path, flags, mode, *args, **kwargs)

    monkeypatch.setattr(os, "open", spy)
    _install(_zip(tmp_path), key=FAKE_KEY)
    monkeypatch.undo()  # os.open, expanduser and the recorders back before the checks below read anything

    written = home / ".coreforged" / "plugins" / PLUGIN / "plugin.json"
    assert json.loads(written.read_text(encoding="utf-8"))["license_key"] == FAKE_KEY, "the gateway reads it there"
    assert ("plugin.json", 0o600) in opened, "plugin.json holding the key is created 0600"
    if sys.platform != "win32":
        assert stat.S_IMODE(written.stat().st_mode) == 0o600
    out = capsys.readouterr()
    assert FAKE_KEY not in out.out + out.err


def test_the_licensing_calls_raw_error_is_not_echoed(home, deletes, tmp_path, monkeypatch, capsys):
    raw = "S12-RAW-SERVER-BODY"
    monkeypatch.setattr(cfmcp_licensing, "validate_key",
                        lambda key, org=None: {"valid": False, "status": "invalid", "error": raw})

    with pytest.raises(SystemExit):
        _install(_zip(tmp_path, extra={"license_required": True}), key=FAKE_KEY)

    out = capsys.readouterr()
    assert raw not in out.out + out.err
    assert "not valid" in out.err
    assert FAKE_KEY not in out.out + out.err
    assert not (home / ".coreforged" / "plugins" / PLUGIN).exists()


def test_the_activation_calls_raw_error_is_not_echoed(home, deletes, tmp_path, monkeypatch, capsys):
    raw = "S12-RAW-ACTIVATION-BODY"
    monkeypatch.setattr(cfmcp_licensing, "validate_key", lambda key, org=None: {"valid": True, "status": "granted"})
    monkeypatch.setattr(cfmcp_licensing, "activate_key",
                        lambda key, label, org=None: {"activated": False, "error": raw})
    monkeypatch.setattr(cfmcp_licensing, "_machine_label", lambda: "s12-machine")

    _install(_zip(tmp_path, extra={"license_required": True}), key=FAKE_KEY)

    out = capsys.readouterr()
    assert raw not in out.out + out.err
    assert "activat" in out.err
    assert FAKE_KEY not in out.out + out.err
