"""Each key keeps its own activation record, so an install whose key changes from A to B and back to A finds A's
activation and spends nothing. A kept record holds no key, and a planted record's key that isn't a fingerprint names
no file. (UPGRADEPATH-265 S-28d)
"""
from __future__ import annotations

import importlib
import types

import pytest

KEY_A = "FAKE-LICENSE-KEY-S28D-AAAA"  # pragma: allowlist secret
KEY_B = "FAKE-LICENSE-KEY-S28D-BBBB"  # pragma: allowlist secret
ORG = "s28d-org"
NAME = "s28d-keys"


class _Server:
    """A license server that finds every key valid and lists which key each activation spent, as A or B."""

    def __init__(self):
        self.activations = []

    def post(self, url, body):
        if url.endswith("/activate"):
            self.activations.append("A" if body["key"] == KEY_A else "B")
            return {"id": f"s28d-activation-{len(self.activations)}"}
        return {"status": "granted", "customer_id": "s28d-customer", "benefit": {"product_id": "s28d-product"}}


@pytest.fixture
def lic(monkeypatch, tmp_path):
    module = importlib.import_module("coreforged_mcp.cfmcp_licensing")
    server = _Server()
    monkeypatch.setattr(module, "_polar_post", server.post)
    monkeypatch.setattr(module, "_CACHE_DIR", str(tmp_path / "licenses"))
    return types.SimpleNamespace(module=module, server=server, folder=tmp_path / "licenses")


def test_a_key_changed_back_finds_its_own_activation_and_spends_nothing(lic):
    once = lic.module.activate_once
    assert once(NAME, KEY_A, ORG, yes=True) == {"activation": "active"}
    assert once(NAME, KEY_B, ORG)["activation"] == "waiting"
    assert once(NAME, KEY_B, ORG, yes=True) == {"activation": "active"}
    assert once(NAME, KEY_A, ORG) == {"activation": "active"}
    assert once(NAME, KEY_A, ORG, yes=True) == {"activation": "active"}
    assert once(NAME, KEY_B, ORG) == {"activation": "active"}
    assert lic.server.activations == ["A", "B"]


def test_no_kept_record_holds_a_key(lic):
    assert lic.module.activate_once(NAME, KEY_A, ORG, yes=True) == {"activation": "active"}
    assert lic.module.activate_once(NAME, KEY_B, ORG, yes=True) == {"activation": "active"}
    kept = [path.read_bytes() for path in lic.folder.iterdir()]
    assert len(kept) >= 2 and not any(KEY_A.encode() in text or KEY_B.encode() in text for text in kept)


def test_a_planted_records_key_that_isnt_a_fingerprint_names_no_file(lic, tmp_path):
    assert lic.module._write_cache(f"{NAME}_activation", {"activated": True, "key": "../../s28d-escape"})
    assert lic.module.activate_once(NAME, KEY_B, ORG, yes=True) == {"activation": "active"}
    assert not list(tmp_path.rglob("*escape*")) and lic.server.activations == ["B"]
