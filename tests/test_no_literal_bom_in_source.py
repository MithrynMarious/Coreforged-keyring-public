"""No file under src/coreforged_mcp/ holds a literal U+FEFF, the bytes EF BB BF.

Code that strips a byte order mark spells the character as the six ASCII characters a backslash, u, f, e, f, f. Those show in
a diff and an editor, and Python reads them as the same one-character string. Written as the character itself it is
invisible, and a tool that rewrites escapes can add it or drop it without anyone seeing. This reads every file under
src/coreforged_mcp/ as bytes and names each one that holds the three. The compiled files in __pycache__ are left out: they
hold the character wherever the code names it. The test builds the three bytes from numbers, so it holds neither the
character nor the escape itself.
"""
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp"
BOM = bytes([0xEF, 0xBB, 0xBF])


def _source_files(root: Path) -> list[Path]:
    return [p for p in sorted(root.rglob("*"))
            if p.is_file() and "__pycache__" not in p.parts and p.suffix not in (".pyc", ".pyo")]


def _holders(root: Path) -> list[str]:
    return [p.relative_to(root).as_posix() for p in _source_files(root) if BOM in p.read_bytes()]


def test_no_file_under_the_gateway_source_holds_a_literal_bom():
    holders = _holders(SRC)
    assert holders == [], "the bytes EF BB BF (a literal U+FEFF) are in: " + ", ".join(
        f"src/coreforged_mcp/{name}" for name in holders)


def test_the_scan_reaches_the_source_and_names_a_file_that_holds_the_bytes(tmp_path):
    # A guard that scans nothing passes for ever, so: it sees the real source...
    assert "plugins/keyring/cfkr_server.py" in [p.relative_to(SRC).as_posix() for p in _source_files(SRC)]
    # ...it names a file that holds the bytes, and it leaves compiled files out.
    (tmp_path / "plugins").mkdir()
    (tmp_path / "plugins" / "clean.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "plugins" / "dirty.py").write_bytes(b"x = '" + BOM + b"'\n")
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "dirty.cpython-314.pyc").write_bytes(BOM)
    assert _holders(tmp_path) == ["plugins/dirty.py"]
