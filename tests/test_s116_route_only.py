"""No principal but the Anthropic proxy's may resolve or send the Anthropic API key, on a fresh or a taken-over ring.

Each ring gives admin the "*" consolidate's template gives it, and grants the key to anthropic-proxy:
(a) a fresh ring: the key came in through intake, bound to api.anthropic.com;
(b) a ring that held the key as a plain secret before it was declared: consolidate's way (manifest service anthropic,
    from ANTHROPIC_API_KEY) or an older intake's (manifest service unknown, no host), and nothing checked it.
Each ring also grants the key every other way a grant can: by its exact name, by a "*", and through default's and
_default's "*" and the products'. On every ring:

- keyring_authenticated_request refuses the key with off_route's words for admin and every other principal, the
  proxy's own included, and writes a denial for each; no grant and no value is read, and the value is in no result;
- keyring_run_cli refuses it for every adapter and every principal, the same way;
- _may_use reaches it for anthropic-proxy alone, in a KeyRing on its own and in a gateway that manages principals,
  while a name nobody declared, granted the same way, is still reached by every "*": the declaration takes the
  wildcard's reach from this name, and from no other.

Nothing leaves the process, and every key is made up (test_s116_declaration's).
"""
import copy
import importlib.util
import json

import pytest

import s45_fixtures as fx
from coreforged_mcp import cfmcp_consolidate as consolidate
from coreforged_mcp import cfmcp_principal
from test_s116_declaration import (ADAPTERS, COMMANDS, HOST, KEY, KEY_NAME, NO_CLI, PROXY, REQUESTS, Host, verified,
                                   write_grants)

# By their bare names, as the KeyRing's own modules import each other: s45_fixtures put its folder on the path.
import cfkr_cli_bridge as cli_bridge
import cfkr_declarations as declarations
import cli_adapters

TWIN = "s116-undeclared-twin"  # a name nobody declared, granted wherever the key is granted by name

# Every grant a ring holds beside admin's "*" and the proxy's own: the key by its exact name, a "*", default's and
# _default's "*", and the two products' "*".
OTHER_GRANTS = {"admin": ["*"], "claude": [KEY_NAME, TWIN], "s116-star": ["*"], "default": ["*"],
                "_default": ["*"], "pmm": ["*"], "dam": ["*"]}

# Every principal asked about: each holder above, a caller only _default's "*" covers, and the proxy's.
PRINCIPALS = ("_admin", "admin", "claude", "s116-star", "default", "s116-unlisted", "pmm", "dam", PROXY)

RINGS = ("fresh", "taken over from consolidate", "taken over from an older intake")


@pytest.fixture(params=RINGS)
def ring(request, monkeypatch, tmp_path):
    r = fx.scratch_ring(monkeypatch, tmp_path / "home", caller="claude")
    if request.param == "fresh":
        # As `keyring add anthropic-api-key --prompt --grant anthropic-proxy` leaves it.
        r.write(store={KEY_NAME: KEY},
                manifest={KEY_NAME: {"service": "anthropic", "hosts": [HOST], "via": "intake"}})
        grants = {"_admin": ["*"], "_default": [], PROXY: [KEY_NAME]}
    elif request.param == "taken over from consolidate":
        slot = consolidate.KeySlot(
            keyring_name=consolidate.to_keyring_name("ANTHROPIC_API_KEY"),
            service=consolidate.classify("ANTHROPIC_API_KEY"), description="ANTHROPIC_API_KEY from .env",
            sources=[(".env", "ANTHROPIC_API_KEY", consolidate.vhash(KEY))], _value=KEY)
        assert (slot.keyring_name, slot.service) == (KEY_NAME, "anthropic")
        r.write(store=consolidate.gen_secrets([slot]))
        (r.dir / "secret_manifest.json").write_text(json.dumps(consolidate.gen_manifest([slot])), encoding="utf-8")
        grants = {**consolidate.gen_permissions_template([slot]), PROXY: ["*"]}
    else:
        # An intake from before the declaration: a plain secret, service unknown, bound to no host.
        r.write(store={KEY_NAME: KEY},
                manifest={KEY_NAME: {"service": "unknown", "description": "unknown key (intake)", "via": "intake"}})
        grants = {"_admin": ["*"], "_default": [], PROXY: [KEY_NAME]}
    assert grants["_admin"] == ["*"]
    write_grants(r, {**grants, **OTHER_GRANTS})
    return r


@pytest.fixture
def srv(ring, monkeypatch):
    """The KeyRing's server, loaded after the ring exists so its paths are the ring's, with the network shut, the
    generic route's host a stand-in, and admin past its proof."""
    fx.guard_network(monkeypatch)
    spec = importlib.util.spec_from_file_location("_kr_s116_route_only_srv", fx.PLUGIN / "cfkr_server.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    server._host = Host()
    monkeypatch.setattr(server, "safe_urlopen", server._host)
    monkeypatch.setattr(server, "_resolve_ips", lambda host: ["93.184.216.34"])
    verified(monkeypatch, server)
    return server


def load_server(monkeypatch):
    """The server as srv loads it, for a test that needs no ring of these: one whose grants it is handed."""
    fx.guard_network(monkeypatch)
    spec = importlib.util.spec_from_file_location("_kr_s116_route_only_srv", fx.PLUGIN / "cfkr_server.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    server._host = Host()
    monkeypatch.setattr(server, "safe_urlopen", server._host)
    monkeypatch.setattr(server, "_resolve_ips", lambda host: ["93.184.216.34"])
    verified(monkeypatch, server)
    return server


@pytest.fixture
def lone_srv(monkeypatch, tmp_path):
    """The server on an empty scratch ring, for the checks that are handed their grants."""
    fx.scratch_ring(monkeypatch, tmp_path / "home", caller="claude")
    return load_server(monkeypatch)


MODES = ("a KeyRing on its own", "a gateway that manages principals")


def set_mode(monkeypatch, server, managed: bool) -> None:
    """A KeyRing on its own, or one docked by a gateway that manages principals, whose product table is stood in for
    by its two products' principals, both docked."""
    if managed:
        monkeypatch.setattr(server, "GATEWAY_PRINCIPALS", frozenset({"pmm", "dam"}))
        monkeypatch.setattr(cfmcp_principal, "_docked", {"pmm", "dam"})
    assert server._managed() is managed


def no_reads(monkeypatch, server) -> None:
    """Fail the test should a grant be read, the store opened or a value read."""
    monkeypatch.setattr(server, "_check_permission", lambda *a: pytest.fail("a grant was read"))
    monkeypatch.setattr(server, "_load_secrets", lambda: pytest.fail("the store was opened"))
    monkeypatch.setattr(server, "_get_secret", lambda name: pytest.fail("a value was read"))


# --- keyring_authenticated_request ------------------------------------------------------------------------------------

def test_keyring_authenticated_request_refuses_the_key_for_every_principal(srv, ring, monkeypatch):
    no_reads(monkeypatch, srv)
    asked = []
    for caller in ("_admin", "claude", "s116-star", "default", "s116-unlisted", PROXY):
        monkeypatch.setenv("COREFORGED_CALLER", caller)
        for request in REQUESTS.values():
            r = srv.keyring_authenticated_request(secret_name=KEY_NAME, purpose="s116 test", **copy.deepcopy(request))
            assert r == {"error": declarations.off_route(KEY_NAME), "errorCategory": "validation",
                         "isRetryable": False}, (caller, request["service"])
            fx.assert_no_value(json.dumps(r), [KEY])
            asked.append((caller, request["service"]))
    assert srv._host.requests == []
    assert [(e["status"], e["agent"], e["secret"], e["service"], e["reason"]) for e in ring.ledger()] == [
        ("denied", caller, KEY_NAME, service, "anthropic_route") for caller, service in asked]
    fx.assert_no_value(ring.ledger_text(), [KEY])


# --- keyring_run_cli --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("cfg", ADAPTERS.values(), ids=ADAPTERS.keys())
def test_keyring_run_cli_refuses_the_key_for_every_adapter_and_principal(srv, ring, monkeypatch, tmp_path, cfg):
    """The registry never loads an adapter for the key, and should one get past it, run_cli refuses the key before a
    grant or the value is read, and runs nothing. Admin is refused before that, as run_cli never serves it."""
    callers = ("_admin", "claude", "s116-star", "default", PROXY)
    command = COMMANDS[cfg["allowed_commands"][0]]
    folder = ring.dir / "cli_adapters"
    folder.mkdir(exist_ok=True)
    (folder / "s116.json").write_text(json.dumps(cfg), encoding="utf-8")
    assert NO_CLI in cli_adapters.load().problems[cfg["service"]]
    no_reads(monkeypatch, srv)
    monkeypatch.setattr(cli_bridge, "_run_bounded", lambda *a, **k: pytest.fail("a command ran"))
    results = []
    for caller in callers:
        monkeypatch.setenv("COREFORGED_CALLER", caller)
        results.append(srv.keyring_run_cli(service=cfg["service"], command=command, working_dir=str(tmp_path)))
    monkeypatch.setattr(srv.cli_adapters, "load",
                        lambda: cli_adapters.Registry(adapters={cfg["service"]: {**cfg, "_origin": "test"}}))
    for caller in callers:
        monkeypatch.setenv("COREFORGED_CALLER", caller)
        r = srv.keyring_run_cli(service=cfg["service"], command=command, working_dir=str(tmp_path))
        assert r["error"].endswith(NO_CLI) if caller != "_admin" else "admin principal" in r["error"], caller
        results.append(r)
    assert all("No CLI adapter for service 's116-cli'." in r["error"] for r in results[:len(callers)])
    fx.assert_no_value(json.dumps(results), [KEY])
    rows = ring.ledger()
    assert [(e["status"], e["agent"], e["reason"]) for e in rows] == (
        [("denied", caller, "no_adapter") for caller in callers]
        + [("denied", caller, "admin_caller" if caller == "_admin" else "declared_secret") for caller in callers])
    assert {e["secret"] for e in rows[len(callers):]} == {cfg["secret_name"]}
    fx.assert_no_value(ring.ledger_text(), [KEY])


# --- _may_use ---------------------------------------------------------------------------------------------------------

# Each grant that must not reach the key, with the caller it is asked for: every grant but the proxy's own.
NOT_THE_PROXYS_OWN = {
    "a caller with a star": ("s116-star", {"s116-star": ["*"]}),
    "a caller _default's star covers": ("s116-unlisted", {"_default": ["*"]}),
    "a caller granted the key by name": ("claude", {"claude": [KEY_NAME]}),
    "admin with a star": ("_admin", {"_admin": ["*"]}),
    "default with a star": ("default", {"default": ["*"]}),
    "a product with a star": ("pmm", {"pmm": ["*"]}),
    "the proxy's principal through _default's star": (PROXY, {"_default": ["*"]}),
    "the proxy's principal granted other keys": (PROXY, {PROXY: ["s116-other-key"]}),
}


@pytest.mark.parametrize("managed", [False, True], ids=MODES)
def test_may_use_lets_the_proxy_alone_use_the_key_and_only_by_a_grant_of_its_own(lone_srv, monkeypatch, managed):
    """The order in _may_use is load-bearing: were the Anthropic check below the early return for a KeyRing on its
    own, every grant in NOT_THE_PROXYS_OWN would reach the key there."""
    set_mode(monkeypatch, lone_srv, managed)
    for what, (who, perms) in NOT_THE_PROXYS_OWN.items():
        assert lone_srv._may_use(who, KEY_NAME, perms) is False, what
    for own in (["*"], [KEY_NAME]):
        perms = {PROXY: own, "s116-star": ["*"], "claude": [KEY_NAME], "_default": ["*"]}
        reached = {who for who in (PROXY, "s116-star", "claude", "s116-unlisted")
                   if lone_srv._may_use(who, KEY_NAME, perms)}
        assert reached == {PROXY}, own


@pytest.mark.parametrize("managed", [False, True], ids=["a KeyRing on its own", "a gateway that manages principals"])
def test_only_the_proxys_principal_may_use_the_key(srv, ring, monkeypatch, managed):
    if managed:  # the gateway's product table, stood in for by its two products' principals, both docked
        monkeypatch.setattr(srv, "GATEWAY_PRINCIPALS", frozenset({"pmm", "dam"}))
        monkeypatch.setattr(cfmcp_principal, "_docked", {"pmm", "dam"})
    assert srv._managed() is managed
    perms = srv._load_json(srv.PERMISSIONS_PATH)  # the ring's own grants
    assert {who: srv._may_use(who, KEY_NAME, perms) for who in PRINCIPALS} == {who: who == PROXY for who in PRINCIPALS}
    for spelled in (KEY_NAME.upper(), "Anthropic-API-Key"):
        assert {who for who in PRINCIPALS if srv._may_use(who, spelled, perms)} <= {PROXY}, spelled
    # The control: a name nobody declared, granted the same way, is still reached by admin's "*" and every other.
    assert {"_admin", "admin", "claude", "s116-star"} <= {who for who in PRINCIPALS if srv._may_use(who, TWIN, perms)}


def test_only_the_proxys_principal_is_shown_the_key(srv, ring, monkeypatch):
    for who in ("_admin", "claude", "s116-star", "default", "s116-unlisted", PROXY):
        monkeypatch.setenv("COREFORGED_CALLER", who)
        assert (KEY_NAME in srv.keyring_list_available()["available_secrets"]) is (who == PROXY), who
