"""Round-4 fixes for the product keyring plugin (KEYRING-220 S-65 r4).

- #5 hostbind_cli resolves the manifest exactly as the server does: the user
  keyring dir (~/.coreforged/keyring, where consolidate writes) first, else the
  plugin dir. Before, on a consolidated install, bind edited the plugin-dir file
  and the server never read it. Both layouts are tested.
- PageSpeed on the known-service path keeps its page `url` as query data, and the
  auth header name is not leaked into the query string.
"""
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"


def _load(name, filename):
    if str(PLUGIN) not in sys.path:
        sys.path.insert(0, str(PLUGIN))
    spec = importlib.util.spec_from_file_location(name, PLUGIN / filename)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _same(a, b):
    return os.path.normcase(os.path.abspath(str(a))) == os.path.normcase(os.path.abspath(str(b)))


@pytest.fixture
def home(monkeypatch, tmp_path):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    monkeypatch.setenv("KEYRING_SECRET_STORE", str(tmp_path / "store.json"))
    monkeypatch.delenv("COREFORGED_CALLER", raising=False)
    monkeypatch.delenv("KEYRING_DEFAULT_CALLER", raising=False)
    return h


# --- #5: the CLI edits the manifest the server reads ---

def test_bare_plugin_layout_cli_and_server_agree(home):
    # No ~/.coreforged/keyring manifest: both resolve the plugin-dir manifest.
    cli = _load("_kr_r4_cli_a", "cfkr_hostbind_cli.py")
    srv = _load("_kr_r4_srv_a", "cfkr_server.py")
    assert _same(cli.DEFAULT_MANIFEST, PLUGIN / "cfkr_secret_manifest.json")
    assert _same(srv.MANIFEST_PATH, cli.DEFAULT_MANIFEST)


def test_consolidated_layout_bind_reaches_the_server(home, monkeypatch):
    user_dir = home / ".coreforged" / "keyring"
    user_dir.mkdir(parents=True)
    manifest = user_dir / "secret_manifest.json"
    manifest.write_text(json.dumps({"secrets": {"acme-tok": {"service": "acme"}}}), encoding="utf-8")
    cli = _load("_kr_r4_cli_b", "cfkr_hostbind_cli.py")
    # Guard the write below: bind without --manifest must land in the temp user dir.
    assert _same(cli.DEFAULT_MANIFEST, manifest)
    import cfkr_intake  # the module above put the keyring folder on the path
    monkeypatch.setattr(cfkr_intake, "_stdin_is_terminal", lambda: True)  # the person at the console types the name
    monkeypatch.setattr(cfkr_intake, "_console_answer", lambda prompt: "acme-tok", raising=False)
    assert cli.main(["bind", "acme-tok", "api.example.test", "--custom"]) == 0
    srv = _load("_kr_r4_srv_b", "cfkr_server.py")
    assert _same(srv.MANIFEST_PATH, manifest)
    assert srv._host_binding("acme-tok") == ["api.example.test"]
    assert srv._service_is_custom("acme-tok")


# --- PageSpeed on the known-service path ---

@pytest.fixture
def srv(home, monkeypatch, tmp_path):
    server = _load("_kr_r4_srv", "cfkr_server.py")
    manifest = tmp_path / "m.json"
    manifest.write_text(json.dumps({"secrets": {
        "ps": {"service": "pagespeed", "hosts": ["pagespeedonline.googleapis.com"]}}}), encoding="utf-8")
    perms = tmp_path / "p.json"
    perms.write_text(json.dumps({"default": ["*"], "_default": []}), encoding="utf-8")
    monkeypatch.setattr(server, "MANIFEST_PATH", str(manifest))
    monkeypatch.setattr(server, "PERMISSIONS_PATH", str(perms))
    monkeypatch.setattr(server, "LEDGER_PATH", str(tmp_path / "l.jsonl"))
    monkeypatch.setattr(server, "_get_secret", lambda n: "AIzaPSKEYMARK" if n == "ps" else None)
    sent = []

    class _Resp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b'{"ok": true}'

    def _open(req, timeout=30):
        sent.append({"url": req.full_url, "headers": {k.lower(): v for k, v in req.header_items()}})
        return _Resp()

    monkeypatch.setattr(server, "safe_urlopen", _open)
    server._sent = sent
    return server


def test_pagespeed_known_service_keeps_page_url_as_query(srv):
    r = srv.keyring_authenticated_request(
        service="pagespeed", secret_name="ps", endpoint="runPagespeed",
        params={"url": "https://www.demio.com", "auth_type": "header", "auth_header": "X-Goog-Api-Key"})
    assert r.get("status") == 200, r
    assert srv._sent[0]["url"] == ("https://pagespeedonline.googleapis.com/pagespeedonline/v5/"
                                   "runPagespeed?url=https%3A%2F%2Fwww.demio.com")
    assert srv._sent[0]["headers"]["x-goog-api-key"] == "AIzaPSKEYMARK"
    assert "AIzaPSKEYMARK" not in json.dumps(r)
