"""A license check never spends a buyer's activation twice (UPGRADEPATH-265 S-28).

A fake license server counts activate calls. A second validation on the same install, a record the product can't
save, a lost reply after an activate call, and a reinstall or a cleared cache each leave the count where it was. The
buyer is told in a DRAFT sentence before one is spent, and only the buyer's own yes spends one.
"""
from __future__ import annotations

import importlib
import shutil
import types

import pytest

FAKE_KEY = "FAKE-LICENSE-KEY-S28-0000"  # pragma: allowlist secret
ORG = "s28-org"
NAME = "s28-plugin"


class _Server:
    """A license server that finds every key valid and counts its activations; it can take one and lose the reply."""

    def __init__(self):
        self.activations = 0
        self.lose_reply = False

    def post(self, url, body):
        if url.endswith("/activate"):
            self.activations += 1
            if self.lose_reply:
                raise TimeoutError("the reply was lost")
            return {"id": f"s28-activation-{self.activations}"}
        return {"status": "granted", "customer_id": "s28-customer", "benefit": {"product_id": "s28-product"}}


@pytest.fixture
def env(monkeypatch, tmp_path):
    lic = importlib.import_module("coreforged_mcp.cfmcp_licensing")
    server = _Server()
    monkeypatch.setattr(lic, "_polar_post", server.post)
    monkeypatch.setattr(lic, "_CACHE_DIR", str(tmp_path / "licenses"))
    return types.SimpleNamespace(lic=lic, server=server, folder=tmp_path / "licenses")


def check(env):
    manifest = {"license_required": True, "license_key": FAKE_KEY, "organization_id": ORG}
    return env.lic.check_plugin_license(NAME, manifest, force_revalidate=True)


def test_a_second_validation_on_the_same_install_never_activates_again_even_when_its_record_wasnt_saved(env):
    (env.folder / f"{NAME}_activation.json").mkdir(parents=True)  # a folder where the record goes: it can't be saved
    for _ in range(2):
        assert check(env)["allowed"] is True
    assert env.server.activations <= 1
    shutil.rmtree(env.folder)
    assert env.lic.activate_once(NAME, FAKE_KEY, ORG, yes=True)["activation"] == "active"
    for _ in range(2):
        assert check(env)["activation"] == "active"
    assert env.server.activations == 1


def test_a_record_the_product_cant_save_never_leads_to_an_activation(env, tmp_path, monkeypatch):
    blocked = tmp_path / "a-file"
    blocked.write_text("not a folder", encoding="utf-8")
    monkeypatch.setattr(env.lic, "_CACHE_DIR", str(blocked / "licenses"))  # nothing can be saved under a file
    for _ in range(3):
        assert check(env)["allowed"] is True
    assert env.server.activations == 0
    told = env.lic.activate_once(NAME, FAKE_KEY, ORG, yes=True)
    assert told == {"activation": "not_saved", "message": env.lic._ACTIVATION_NOT_SAVED.format(name=NAME)}
    assert env.server.activations == 0


def test_a_lost_reply_after_an_activate_call_never_leads_to_a_second_activation(env):
    env.server.lose_reply = True
    for _ in range(2):
        check(env)
    assert env.server.activations <= 1
    first = env.lic.activate_once(NAME, FAKE_KEY, ORG, yes=True)
    assert first == {"activation": "unconfirmed", "message": env.lic._ACTIVATION_UNKNOWN.format(name=NAME)}
    spent = env.server.activations
    for _ in range(2):
        result = check(env)
        assert result["allowed"] is True and result["activation"] == "unconfirmed"
    assert env.lic.activate_once(NAME, FAKE_KEY, ORG)["activation"] == "unconfirmed"
    assert env.server.activations == spent


def test_a_reinstall_or_a_cleared_cache_asks_before_it_spends_and_the_buyers_yes_spends_one(env):
    check(env)
    shutil.rmtree(env.folder, ignore_errors=True)  # a cleared cache, as after a reinstall in a new home
    result = check(env)
    assert env.server.activations <= 1
    assert result["allowed"] is True and result["activation"] == "waiting"
    assert result["message"] == env.lic._ACTIVATION_ASK.format(name=NAME)
    assert env.lic.activate_once(NAME, FAKE_KEY, ORG, yes=True)["activation"] == "active"
    shutil.rmtree(env.folder)
    assert check(env)["activation"] == "waiting" and env.server.activations == 1


def test_a_refused_activation_spends_none_is_never_retryable_and_leaves_no_pending_record(env, monkeypatch):
    import io
    import urllib.error

    def refused(url, body):
        if url.endswith("/activate"):
            env.server.activations += 1
            raise urllib.error.HTTPError(url, 403, "limit", {}, io.BytesIO(b"{}"))
        return env.server.post(url, body)
    monkeypatch.setattr(env.lic, "_polar_post", refused)
    told = env.lic.activate_once(NAME, FAKE_KEY, ORG, yes=True)
    assert told["activation"] == "refused" and told["isRetryable"] is False and told["errorCategory"] == "validation"
    assert check(env)["activation"] == "waiting"
