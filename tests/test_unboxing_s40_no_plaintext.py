"""UNBOXING-228 S-40 criterion 6, the file side: a program that can read the buyer's files recovers no code from them.

CipherWard checks the key's side after the build (here the key sits in the OS keystore, so no file of it can be taken away).
This is the build's own pin of the files. After a claim at the command line and the move of a code an older claim left in
identity.json, every file under the buyer's home is searched for each code in the forms it could be kept in (the text, its
upper case, its base64 and its bytes). Only a file's path is ever reported, never what it holds. The KeyRing's store is one
of the files searched, and it holds the codes, so no search passes by finding nothing there. No output and no log line
holds a code either.

Every code here is made up (DC-1).
"""
import base64
import json
import logging
from pathlib import Path

from guide_cli_fixtures import load_gateway, run

KEYRING, DAM = "coreforgedmcp-keyring", "digital-analytics-manager"
CODE = "7e" * 32  # made up  # pragma: allowlist secret
OLDER = "9d" * 32  # made up  # pragma: allowlist secret


def _forms(code: str) -> list:
    text = code.encode("ascii")
    return [text, code.upper().encode("ascii"), base64.b64encode(text), base64.urlsafe_b64encode(text), bytes.fromhex(code)]


def test_a_program_that_reads_the_buyers_files_recovers_no_code_from_any_of_them(monkeypatch, capsys, tmp_path, caplog):
    gw = load_gateway(monkeypatch)
    caplog.set_level(logging.DEBUG)
    empty = tmp_path / "empty"
    empty.mkdir()
    status, out, err = run(gw, monkeypatch, capsys, "claim", CODE, cwd=empty)
    assert status == 0 and out.startswith("Claimed!"), out + err

    identity_file = Path(gw.identity.IDENTITY_FILE)  # an older claim's file: a second product, its code in plain text
    held = json.loads(identity_file.read_text(encoding="utf-8"))
    held["products"][DAM] = {"shard": OLDER, "email_masked": "b***@example.com", "activated_at": "t", "capabilities": []}
    identity_file.write_text(json.dumps(held), encoding="utf-8")
    assert gw.identity.migrate_codes_to_keyring() == {"moved": [DAM], "kept": []}

    assert gw.identity.read_codes() == {KEYRING: CODE, DAM: OLDER}, "the KeyRing holds both, so a search that finds none means something"
    store_path = Path(gw.identity.KEYRING_SECRETS_PATH)
    assert store_path.is_file()
    forms = _forms(CODE) + _forms(OLDER)
    files = [path for path in sorted(gw.home.rglob("*")) if path.is_file()]
    assert store_path in files and identity_file in files
    seen = [str(path.relative_to(gw.home)) for path in files if any(form in path.read_bytes() for form in forms)]
    assert seen == [], f"a code is in these files in the clear: {seen}"
    assert CODE not in out + err + caplog.text and OLDER not in out + err + caplog.text
