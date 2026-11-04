"""install-plugin holds the package installer's caps and streams what it unpacks; and the name rules each have a test.

The caps are check_package's own (cfmcp_product_install): the zip's size, the number of entries, each entry's size,
the total unpacked, and plugin.json's size. Each is lowered for the test so that a small zip crosses it.

Safety: "~" points at a scratch home under tmp_path, asserted before every call, and every delete is recorded and never
done.
"""
import json
import os
import shutil
import types
import zipfile
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_cli as cli
from coreforged_mcp import cfmcp_product_install as package

PLUGIN = "s13b-demo"


@pytest.fixture
def deletes(monkeypatch):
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
    home = tmp_path / "home"
    (home / ".coreforged" / "plugins" / "kept-plugin").mkdir(parents=True)
    (home / ".coreforged" / "plugins" / "kept-plugin" / "plugin.json").write_text('{"name": "kept-plugin"}')
    (home / ".claude" / "skills").mkdir(parents=True)
    (home / ".claude" / "skills" / "kept-file").write_text("a file where a skill's folder would go")
    real = os.path.expanduser
    monkeypatch.setattr(os.path, "expanduser",
                        lambda p: str(home) + p[1:] if p == "~" or p.startswith(("~/", "~\\")) else real(p))
    assert Path(os.path.expanduser("~")).resolve().is_relative_to(tmp_path.resolve())
    return home


def _zip(tmp_path, name=PLUGIN, *, files=None, skills=None, manifest_extra=None):
    path = tmp_path / "in" / "s13b.zip"
    path.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("plugin/plugin.json", json.dumps({"name": name, "type": "native", **(manifest_extra or {})}))
        for rel, data in (files if files is not None else {"server.py": "# s13b\n"}).items():
            zf.writestr(f"plugin/{rel}", data)
        for member, text in (skills or {}).items():
            zf.writestr(f"skills/{member}.md", text)
    return path


def _tree(root: Path) -> dict:
    return {str(p.relative_to(root)): (p.read_bytes() if p.is_file() else None) for p in sorted(root.rglob("*"))}


def _refused(tmp_path, zip_path, deletes, capsys, **flags):
    before = _tree(tmp_path)
    with pytest.raises(SystemExit) as exited:
        cli.cmd_install_plugin(types.SimpleNamespace(path=str(zip_path), key=None, no_skills=False,
                                                     replace_skills=False, **flags))
    assert exited.value.code == 1
    assert deletes == []
    assert _tree(tmp_path) == before, "nothing under the scratch home or beside the zip changed"
    return capsys.readouterr().err


def test_an_entry_over_the_cap_is_refused(home, deletes, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(package, "MAX_ENTRY_BYTES", 1000)
    err = _refused(tmp_path, _zip(tmp_path, files={"big.bin": b"x" * 5000}), deletes, capsys)
    assert "nothing was installed" in err


def test_entries_over_the_total_cap_are_refused(home, deletes, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(package, "MAX_UNPACKED_BYTES", 3000)
    files = {f"part{i}.bin": b"y" * 1500 for i in range(3)}
    assert "nothing was installed" in _refused(tmp_path, _zip(tmp_path, files=files), deletes, capsys)


def test_too_many_entries_are_refused(home, deletes, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(package, "MAX_ENTRIES", 3)
    files = {f"f{i}.py": "# s13b\n" for i in range(5)}
    assert "nothing was installed" in _refused(tmp_path, _zip(tmp_path, files=files), deletes, capsys)


def test_a_zip_over_the_package_cap_is_refused(home, deletes, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(package, "MAX_PACKAGE_BYTES", 200)
    zip_path = _zip(tmp_path, files={"noise.bin": os.urandom(2000)})
    assert "nothing was installed" in _refused(tmp_path, zip_path, deletes, capsys)


def test_a_manifest_over_its_cap_is_refused(home, deletes, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(package, "MAX_MANIFEST_BYTES", 100)
    zip_path = _zip(tmp_path, manifest_extra={"description": "d" * 500})
    assert "nothing was installed" in _refused(tmp_path, zip_path, deletes, capsys)


def test_the_plugins_files_are_streamed_not_read_whole(home, deletes, tmp_path, monkeypatch):
    real_read = zipfile.ZipFile.read

    def read(self, name, *args, **kwargs):
        assert not str(getattr(name, "filename", name)).endswith(".bin"), "an entry was read whole into memory"
        return real_read(self, name, *args, **kwargs)

    monkeypatch.setattr(zipfile.ZipFile, "read", read)
    cli.cmd_install_plugin(types.SimpleNamespace(path=str(_zip(tmp_path, files={"data.bin": b"z" * 4096})), key=None,
                                                 no_skills=False, replace_skills=False))

    assert (home / ".coreforged" / "plugins" / PLUGIN / "data.bin").read_bytes() == b"z" * 4096


@pytest.mark.parametrize("rel", ["con.txt", "a:b.txt", "nul", "x."], ids=["device", "stream", "nul", "trailing-dot"])
def test_a_file_name_windows_refuses_is_refused(rel, home, deletes, tmp_path, capsys):
    err = _refused(tmp_path, _zip(tmp_path, files={"server.py": "# s13b\n", rel: "x"}), deletes, capsys)
    assert "Nothing was installed" in err


def test_a_plugin_name_over_64_characters_is_refused(home, deletes, tmp_path, capsys):
    assert "nothing was installed" in _refused(tmp_path, _zip(tmp_path, "p" * 65), deletes, capsys)


def test_a_skill_folder_that_is_a_file_is_refused_even_with_replace_skills(home, deletes, tmp_path, capsys):
    zip_path = _zip(tmp_path, skills={"kept-file": "---\nname: kept-file\n---\nnew\n"})
    before = _tree(tmp_path)
    with pytest.raises(SystemExit) as exited:
        cli.cmd_install_plugin(types.SimpleNamespace(path=str(zip_path), key=None, no_skills=False,
                                                     replace_skills=True))
    assert exited.value.code == 1
    assert deletes == [] and _tree(tmp_path) == before
    assert "is a file" in capsys.readouterr().err
