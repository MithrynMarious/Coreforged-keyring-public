"""FF round FF6a-b (CipherWard's notes on FF6a): nothing but the retired constant's own definition names REMEMBERED_LINE.

A src file that imports the constant and adds it to an ask (the terminal's prompt after a pause's yes was the mutant) passes every ask test that
goes through asked_as. So the constant is named once, in cfmcp_gate.py where it is defined, and by no other file under src/.
"""
import re
from pathlib import Path

from coreforged_mcp import cfmcp_gate as gate

ROOT = Path(gate.__file__).resolve().parent
NAME = re.compile(r"\bREMEMBERED_LINE\b")
KINDS = {".py", ".md", ".html", ".json", ".txt", ".yaml", ".yml", ".js", ".toml"}


def _holders():
    found = {}
    for path in sorted(ROOT.rglob("*")):
        if "__pycache__" in path.parts or not path.is_file() or path.suffix.lower() not in KINDS:
            continue
        hits = len(NAME.findall(path.read_text(encoding="utf-8", errors="replace")))
        if hits:
            found[path.relative_to(ROOT).as_posix()] = hits
    return found


def test_no_file_under_src_but_cfmcp_gate_names_the_retired_constant():
    others = {name: hits for name, hits in _holders().items() if name != "cfmcp_gate.py"}
    assert others == {}, others


def test_cfmcp_gate_names_it_once_at_its_definition():
    assert _holders().get("cfmcp_gate.py", 0) <= 1
