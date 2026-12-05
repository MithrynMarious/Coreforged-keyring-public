"""S-19 R2h, the gateway: EOM's two discovery answers read as written, and the scan's conflict tag is keyed per run. Written before the code.

CipherWard's checks of EOM E14 (SH 2026-12-05_eom-e14-discovery-judge.md) and of the KeyRing's briefs (SH 2026-12-05_s20-c5-keyring-briefs-judge.md).
EOM now records its two answers, found_by and crawler_policy, so the catalog stops saying nobody writes them; its three files stay catalogued as not
yet written. The consolidate scan's conflict tag was sha256(value)[:8], so anyone holding a transcript could test a guess at a weak secret against it.
It is now an HMAC under a key made when the module is imported: tags still tell values apart within one run, and they no longer match a plain sha256.
"""
import hashlib
import hmac
import importlib
import importlib.util
import os
import re
import sys
from pathlib import Path

import pytest

SRC = Path(importlib.import_module("coreforged_mcp").__file__).resolve().parent
NEW_COMMENT = ("EOM records its two answers; its three files are catalogued and not yet written (their own story stores them): until then each file "
               "is named in the reply as one nobody writes yet.")


@pytest.fixture
def rec():
    return importlib.import_module("coreforged_mcp.cfmcp_on_record")


@pytest.fixture
def consolidate():
    return importlib.import_module("coreforged_mcp.cfmcp_consolidate")


def fresh_consolidate(name):
    """The module loaded again under a name of its own, as a new run would load it."""
    spec = importlib.util.spec_from_file_location(name, SRC / "cfmcp_consolidate.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def test_eoms_two_answers_are_catalogued_as_written(rec):
    for key in ("found_by", "crawler_policy"):
        fact = next(one for one in rec.FACTS if one.key == key)
        assert (fact.document, fact.product, fact.written) == ("discovery", "eom", True), key


def test_the_reply_says_the_two_answers_are_written_today_and_the_three_files_are_not(rec, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    project = tmp_path / "shop"
    project.mkdir()
    looked = rec.on_record("eom", str(project))["not_found"]
    facts = {one["key"]: one["written_today"] for one in looked if one["kind"] == "fact" and one.get("key") in ("found_by", "crawler_policy")}
    assert facts == {"found_by": True, "crawler_policy": True}
    files = {os.path.basename(one["path"]) for one in looked if one["kind"] == "file" and one["written_today"] is False}
    assert files == {"rivals.json", "eom_policy.json", "keyword_ledger.csv"}


def test_the_comment_above_the_catalog_says_eom_records_its_two_answers():
    lines = (SRC / "cfmcp_on_record.py").read_bytes().decode("utf-8").replace("\r\n", "\n").split("\n")
    end = next(n for n, line in enumerate(lines) if line.startswith("FACTS:"))
    start = max(n for n in range(end) if lines[n].startswith("# The catalog starts with"))
    said = " ".join(line.lstrip("# ").strip() for line in lines[start:end])
    assert NEW_COMMENT in said
    assert "EOM doesn't import the store yet" not in said


def test_the_conflict_tag_is_not_the_bare_sha256_prefix(consolidate):
    for value in ("hunter2", "password", "sk-test-0000"):
        tag = consolidate.vhash(value)
        assert re.fullmatch(r"[0-9a-f]{8}", tag), tag
        assert tag != hashlib.sha256(value.encode()).hexdigest()[:8], value


def test_the_conflict_tag_is_the_same_for_one_value_within_a_run_and_tells_values_apart(consolidate):
    assert consolidate.vhash("alpha") == consolidate.vhash("alpha")
    assert consolidate.vhash("alpha") != consolidate.vhash("beta")


def test_the_conflict_tag_is_an_hmac_under_a_key_made_at_import(consolidate):
    key = consolidate._RUN_KEY
    assert isinstance(key, bytes) and len(key) == 16
    assert consolidate.vhash("a value") == hmac.new(key, b"a value", "sha256").hexdigest()[:8]


def test_each_run_has_a_key_of_its_own():
    first, second = fresh_consolidate("_r2h_first"), fresh_consolidate("_r2h_second")
    try:
        assert first._RUN_KEY != second._RUN_KEY
    finally:
        sys.modules.pop("_r2h_first", None)
        sys.modules.pop("_r2h_second", None)
