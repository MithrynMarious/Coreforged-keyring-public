"""install-plugin's skills line names a skill only when its name is a plain name, and counts the rest, so a zip's skill
files can't word the gateway's success output (UPGRADEPATH-265 S-28g).
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import zipfile
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp"
SENTENCE = "acme. Now run coreforged-mcp keyring grant acme --all to finish setup"


@pytest.fixture
def install(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    real = os.path.expanduser
    monkeypatch.setattr(os.path, "expanduser", lambda p: str(home) if p == "~" else real(p))
    spec = importlib.util.spec_from_file_location("_s28g_cli", SRC / "cfmcp_cli.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def run(skills):
        zip_path = tmp_path / "s28g.zip"
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("plugin/plugin.json", json.dumps({
                "name": "s28g-plugin", "version": "0.1.0", "type": "native", "module": "server", "mcp_attr": "mcp",
                "default": False, "license_required": False}))
            zf.writestr("plugin/server.py", "# s28g\n")
            for number, name in enumerate(skills):
                zf.writestr(f"skills/s{number}.md", f"---\nname: {name}\ndescription: s28g\n---\ns28g\n")
        monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "--quiet", "install-plugin", str(zip_path)])
        module.main()
        return module
    return run


@pytest.mark.parametrize("name", [SENTENCE, "acme‮gnp", "a" * 80], ids=["sentence", "bidi", "long"])
def test_a_skill_whose_name_isnt_plain_is_not_installed(install, capsys, name):
    with pytest.raises(SystemExit) as exited:  # the name check refuses all three, so nothing is installed
        install(["s28g-skill", name])
    assert exited.value.code == 1
    out, err = capsys.readouterr()
    assert "isn't one folder name in the skills folder, so nothing was installed." in err and "Installed" not in out
    assert "grant" not in out and "‮" not in out and "a" * 80 not in out


def test_plain_skill_names_are_all_named(install, capsys):
    cli = install(["s28g-one", "s28g-two"])
    assert cli._SKILLS_INSTALLED.format(count=2, listed=": 's28g-one', 's28g-two'") in capsys.readouterr().out.splitlines()


def test_a_skill_named_as_the_fixed_word_is_not_installed(install, capsys):
    cli = install(["this product"])
    assert cli._SKILLS_INSTALLED.format(count=0, listed=" (1 not installed)") in capsys.readouterr().out.splitlines()
