"""The Anthropic API key is a declared name, and no route but the KeyRing's Anthropic proxy may send it.

adapters/cfkr_anthropic.py declares `anthropic-api-key`: service anthropic, the one host api.anthropic.com, and a check
that stores only an API key, one word of letters, digits, '-' and '_' that starts sk-ant-api, 40 to 256 characters in
all. An Admin key and a Claude login token are refused in words of their own, and no refusal carries any of the value.
Declared, the name is kept off every other route by the rules the KeyRing already has:

- keyring_authenticated_request refuses it whatever the service, for every caller and every grant, a "*" included,
  before a grant or the value is read;
- keyring_run_cli refuses it for every CLI adapter, and the registry never loads an adapter for it;
- in a gateway that manages principals, a "*" reaches it only for the proxy's principal, anthropic-proxy;
- `coreforged-mcp keyring add anthropic-api-key --prompt --grant anthropic-proxy` stores it only past the check;
- a ring that already holds a value under the name, as consolidate stores ANTHROPIC_API_KEY, is taken over: the generic
  route stops sending it, and the stored value, its manifest entry and its grants stay as they were.

Nothing here leaves the process: the network is shut (s45_fixtures.guard_network) and the generic route's host is a
stand-in that keeps what it is sent. Every key is made up, shaped like a real one.
"""
import copy
import dataclasses
import getpass
import importlib
import importlib.util
import json
import sys
import types
from pathlib import Path

import pytest

import s45_fixtures as fx
from coreforged_mcp import cfmcp_consolidate as consolidate
from coreforged_mcp import cfmcp_principal

if str(fx.PLUGIN) not in sys.path:
    sys.path.insert(0, str(fx.PLUGIN))

import cfkr_cli_bridge as cli_bridge  # noqa: E402
import cfkr_declarations as declarations  # noqa: E402
import cfkr_intake as intake  # noqa: E402
import cli_adapters  # noqa: E402
from cfkr_agent_identity import AgentIdentity, VerifyMethod  # noqa: E402

KEY_NAME, PROXY, HOST = "anthropic-api-key", "anthropic-proxy", "api.anthropic.com"
OFF_ROUTE = "so it goes only by the KeyRing's Anthropic proxy, which builds the request itself"
NO_CLI = "so no CLI adapter may receive it"

# The letters and digits every made-up value goes on in. MARK comes first, so a test can tell that none of it came back.
MARK = "S116madeUp"
_BODY = MARK + "Qx7Rt2Vb9Nm4Lk8Jh3Gf6Ds1Pa5Wz0Ec"


def made_up(prefix: str, length: int) -> str:
    """A made-up value ``length`` characters long: ``prefix``, then letters and digits."""
    return prefix + (_BODY * (length // len(_BODY) + 1))[:length - len(prefix)]


KEY = made_up("sk-ant-api03-", 103)  # "sk-ant-api03-" and 90 letters and digits
ADMIN_KEY = made_up("sk-ant-admin01-", 105)
LOGIN_TOKEN = made_up("sk-ant-oat01-", 103)


@pytest.fixture
def adapter():
    return declarations.anthropic()


@pytest.fixture
def check(adapter):
    return adapter.declared(KEY_NAME).validate


def refusal(adapter, check, value) -> str:
    """What the check says of ``value``, which it must refuse."""
    with pytest.raises(adapter.ValueRejected) as refused:
        check(value)
    return str(refused.value)


# --- the declaration --------------------------------------------------------------------------------------------------

def test_the_key_is_declared_once_for_the_anthropic_host(adapter):
    assert (adapter.SERVICE, adapter.HOST, adapter.KEY_NAME, adapter.PROXY_PRINCIPAL) == (
        "anthropic", HOST, KEY_NAME, PROXY)
    assert list(adapter.DECLARED) == [KEY_NAME] and adapter.RETIRED == {}
    decl = adapter.declared(KEY_NAME)
    assert (decl.name, decl.service, decl.host, decl.hosts, decl.typed, decl.label) == (
        KEY_NAME, "anthropic", HOST, [HOST], True, "your Anthropic API key (it starts sk-ant-api)")
    assert decl.destination.startswith("the x-api-key header")
    assert adapter.declared(KEY_NAME.upper()) is None and adapter.declared("anthropic") is None
    with pytest.raises(dataclasses.FrozenInstanceError):
        decl.host = "api.example.test"


def test_the_registry_loads_the_adapter_by_its_path_under_a_name_of_its_own(adapter):
    assert adapter.__name__.startswith("_coreforged_keyring_adapters_") and sys.modules[adapter.__name__] is adapter
    assert Path(adapter.__file__).resolve() == (fx.PLUGIN / "adapters" / "cfkr_anthropic.py").resolve()
    assert declarations.anthropic() is adapter, "one copy per process"


@pytest.mark.parametrize("spelled", [KEY_NAME, KEY_NAME.upper(), "Anthropic-API-Key"])
def test_the_name_in_any_case_is_the_proxys_and_goes_by_no_other_route(adapter, spelled):
    assert declarations.lookup(spelled) == (KEY_NAME, adapter.declared(KEY_NAME), None)
    assert declarations.route_principal(spelled) == adapter.PROXY_PRINCIPAL
    assert declarations.is_anthropic_name(spelled) and not declarations.is_analytics_name(spelled)
    off_route = declarations.off_route(spelled)
    assert off_route.startswith(f"'{KEY_NAME}' is declared for the x-api-key header") and HOST in off_route
    assert off_route.endswith(OFF_ROUTE) and "google-ads" not in off_route and "secret_name" not in off_route
    assert declarations.protected(spelled).endswith(NO_CLI)


@pytest.mark.parametrize("name", ["anthropic", "my-anthropic-key", "anthropic-api-key-2", "anthropic_api_key",
                                  "cf-gads-refresh-token", "cf-ga4-credentials", "", None, 42])
def test_no_other_name_is_taken_for_the_anthropic_key(name):
    assert not declarations.is_anthropic_name(name)
    assert declarations.route_principal(name) != PROXY


def test_the_other_declared_names_keep_their_own_routes():
    assert declarations.route_principal("cf-gads-customer-id") == "pmm"
    assert declarations.route_principal("cf-ga4-credentials") == "dam"
    assert "service 'google-ads'" in declarations.off_route("cf-gads-customer-id")
    assert "service 'ga4'" in declarations.off_route("cf-ga4-credentials")
    for name in ("cf-gads-customer-id", "cf-ga4-credentials"):
        assert "Anthropic" not in declarations.off_route(name)


# --- the check --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("typed", [KEY, f"  {KEY}\n", f"\t{KEY} \r\n"],
                         ids=["as is", "spaces and a newline", "a tab and CRLF"])
def test_an_api_key_is_stored_as_the_key_alone(check, typed):
    assert check(typed) == KEY


@pytest.mark.parametrize("value", [
    made_up("sk-ant-api", 40), made_up("sk-ant-api03-", 40), made_up("sk-ant-api03-", 256),
    "sk-ant-api03-" + "S116_made-up_" * 7,
], ids=["40 characters", "40 with the version", "256 characters", "dashes and underscores"])
def test_every_api_key_from_40_to_256_characters_is_accepted(check, value):
    assert check(value) == value


# Values the check refuses, each in the one message that says what it expected.
NOT_A_KEY = {
    "39 characters": made_up("sk-ant-api03-", 39),
    "257 characters": made_up("sk-ant-api03-", 257),
    "nothing": "",
    "only whitespace": " \t\n",
    "the prefix alone": "sk-ant-api",
    "in capitals": KEY.upper(),
    "another provider's key": made_up("sk-proj-", 100),
    "a refresh token": made_up("sk-ant-ort01-", 103),
    "a space inside": KEY[:50] + " " + KEY[50:],
    "two lines": KEY[:50] + "\n" + KEY[50:],
    "a .env line": "ANTHROPIC_API_KEY=" + KEY,
    "in quotes": f'"{KEY}"',
    "a dot": KEY + ".",
    "a slash": KEY[:60] + "/" + KEY[60:],
    "a plus": KEY[:60] + "+" + KEY[60:],
    "a letter outside ASCII": KEY + "é",
    "a NUL": KEY + "\x00",
}


def test_anything_else_is_refused_in_one_message_that_carries_none_of_it(adapter, check):
    """Each refusal is the very one given for an empty value, so it holds nothing of the value it refused."""
    empty = refusal(adapter, check, "")
    for what, value in NOT_A_KEY.items():
        assert refusal(adapter, check, value) == empty, what
    for value in (None, 42, KEY.encode("ascii")):
        assert refusal(adapter, check, value) == empty
    assert empty == ("expected an Anthropic API key: one word of letters, digits, '-' and '_', 40 to 256 characters "
                     "long, that starts sk-ant-api.")


@pytest.mark.parametrize("prefix, value, words", [
    ("sk-ant-admin", ADMIN_KEY, "this is an Admin API key (it starts sk-ant-admin)"),
    ("sk-ant-oat", LOGIN_TOKEN, "this is a Claude login token (it starts sk-ant-oat), not an API key"),
], ids=["an Admin key", "a login token"])
def test_an_admin_key_and_a_login_token_are_refused_in_words_of_their_own(adapter, check, prefix, value, words):
    """Each is the refusal given for the fixed prefix alone, so nothing past the prefix is in it."""
    alone = refusal(adapter, check, prefix)
    assert refusal(adapter, check, value) == refusal(adapter, check, f"  {value}\n") == alone
    assert alone.startswith(words) and alone.endswith("Add an API key instead: it starts sk-ant-api.")
    assert MARK not in alone


# --- keyring_authenticated_request ------------------------------------------------------------------------------------

class Host:
    """The generic route's destination, in this process: it keeps what each request carried and answers 200."""

    def __init__(self):
        self.requests = []

    def __call__(self, req, timeout=30):
        self.requests.append({"url": req.full_url, "headers": {k.lower(): v for k, v in req.header_items()}})
        return fx.Resp(200, json.dumps({"ok": True}).encode("utf-8"))


def write_grants(ring, grants: dict) -> None:
    """permissions.json as ``grants``, with _default only when they name it. The server reads it at each call."""
    (ring.dir / "permissions.json").write_text(json.dumps(grants), encoding="utf-8")


def verified(monkeypatch, server) -> None:
    """The admin principal past its proof: a DID the KeyRing verified, stood in for at the seam the check reads."""
    monkeypatch.setattr(server, "_resolve_caller_identity",
                        lambda *a, **k: AgentIdentity("did:key:z6MkS116madeUp", VerifyMethod.DID))


@pytest.fixture
def ring(monkeypatch, tmp_path):
    """A scratch ring that holds the key as intake stores it, granted to claude, the caller the launch names."""
    r = fx.scratch_ring(monkeypatch, tmp_path / "home", caller="claude")
    r.write(store={KEY_NAME: KEY}, grants={"claude": [KEY_NAME]},
            manifest={KEY_NAME: {"service": "anthropic", "hosts": [HOST]}})
    return r


@pytest.fixture
def srv(ring, monkeypatch):
    """The KeyRing's server, loaded after the ring exists so its paths are the ring's, with the network shut and the
    generic route's host a stand-in."""
    fx.guard_network(monkeypatch)
    spec = importlib.util.spec_from_file_location("_kr_s116_srv", fx.PLUGIN / "cfkr_server.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    server._host = Host()
    monkeypatch.setattr(server, "safe_urlopen", server._host)
    monkeypatch.setattr(server, "_resolve_ips", lambda host: ["93.184.216.34"])
    return server


# Every caller with a principal, each holding the key by name or by a "*": a named caller, the proxy's own principal,
# default, a caller _default covers, and admin, whose "*" comes from consolidate's template.
CALLERS = {
    "a caller granted it by name": ("claude", {"claude": [KEY_NAME]}),
    "a caller with a star": ("claude", {"claude": ["*"]}),
    "the proxy's principal, granted it by name": (PROXY, {PROXY: [KEY_NAME]}),
    "the proxy's principal with a star": (PROXY, {PROXY: ["*"]}),
    "default with a star": ("default", {"default": ["*"]}),
    "a caller _default's star covers": ("s116-unlisted", {"_default": ["*"]}),
    "admin with consolidate's star": ("_admin", {"_admin": ["*"], "_default": []}),
}

# Every way a request can name a service: the key's own, two other known services, a custom one aimed at the Anthropic
# host and one aimed at a host of the caller's choosing, and a service each declared route answers to.
REQUESTS = {
    "anthropic": {"service": "anthropic", "method": "POST", "endpoint": "messages",
                  "params": {"auth_type": "header", "auth_header": "x-api-key"},
                  "body": {"model": "s116-model", "max_tokens": 1, "messages": [{"role": "user", "content": "hi"}]}},
    "openai": {"service": "openai", "method": "POST", "endpoint": "chat/completions", "body": {}},
    "github": {"service": "github", "endpoint": "user"},
    "custom, to the Anthropic host": {"service": "s116-custom", "method": "POST", "endpoint": "v1/messages",
                                      "params": {"base_url": f"https://{HOST}", "auth_type": "header",
                                                 "auth_header": "x-api-key"}, "body": {}},
    "custom, to another host": {"service": "s116-custom", "endpoint": "collect",
                                "params": {"base_url": "https://api.example.test"}},
    "google-ads": {"service": "google-ads", "endpoint": "v25/customers:listAccessibleCustomers"},
    "ga4": {"service": "ga4", "method": "POST", "endpoint": "v1beta/properties/123:runReport", "body": {}},
}


@pytest.mark.parametrize("caller, grants", CALLERS.values(), ids=CALLERS.keys())
def test_the_generic_route_refuses_the_key_for_every_caller_and_grant(srv, ring, monkeypatch, caller, grants):
    """Whatever the service, and even where an edited manifest would let the generic path send the key to the
    Anthropic host or to a host of the caller's choosing. Neither a grant nor the value is read."""
    ring.write(manifest={KEY_NAME: {"service": "anthropic", "custom": True, "hosts": [HOST, "api.example.test"]}})
    write_grants(ring, grants)
    monkeypatch.setenv("COREFORGED_CALLER", caller)
    verified(monkeypatch, srv)
    monkeypatch.setattr(srv, "_check_permission", lambda *a: pytest.fail("a grant was read"))
    monkeypatch.setattr(srv, "_load_secrets", lambda: pytest.fail("the store was opened"))
    monkeypatch.setattr(srv, "_get_secret", lambda name: pytest.fail("a value was read"))
    for request in REQUESTS.values():
        r = srv.keyring_authenticated_request(secret_name=KEY_NAME, purpose="s116 test", **copy.deepcopy(request))
        assert r == {"error": declarations.off_route(KEY_NAME), "errorCategory": "validation",
                     "isRetryable": False}, request["service"]
    assert srv._host.requests == []
    assert [(e["status"], e["agent"], e["secret"], e["service"], e["reason"]) for e in ring.ledger()] == [
        ("denied", caller, KEY_NAME, request["service"], "anthropic_route") for request in REQUESTS.values()]
    assert MARK not in ring.ledger_text()


def test_identity_rules_still_come_first(srv, ring, monkeypatch):
    r = srv.keyring_authenticated_request(service="anthropic", secret_name=KEY_NAME, endpoint="models",
                                          agent_id="s116-someone-else")
    assert "caller identity is set by the launch configuration" in r["error"]
    monkeypatch.setenv("COREFORGED_CALLER", "_admin")
    r = srv.keyring_authenticated_request(service="anthropic", secret_name=KEY_NAME, endpoint="models")
    assert r == {"error": "Admin access requires a verified did or agentmail_inbox.", "errorCategory": "permission",
                 "isRetryable": False}
    assert srv._host.requests == []


def test_the_same_request_with_a_name_nobody_declared_still_goes(srv, ring):
    """The control: the same value under another name, which the generic route sends as it always has. Only the
    declared name is taken off it."""
    other = "s116-another-anthropic-key"
    ring.write(store={KEY_NAME: KEY, other: KEY}, grants={"claude": [KEY_NAME, other]},
               manifest={KEY_NAME: {"service": "anthropic", "hosts": [HOST]}, other: {"service": "anthropic"}})
    refused = srv.keyring_authenticated_request(secret_name=KEY_NAME, **copy.deepcopy(REQUESTS["anthropic"]))
    assert refused == {"error": declarations.off_route(KEY_NAME), "errorCategory": "validation",
                       "isRetryable": False} and srv._host.requests == []
    sent = srv.keyring_authenticated_request(secret_name=other, **copy.deepcopy(REQUESTS["anthropic"]))
    assert sent == {"status": 200, "data": {"ok": True}}
    [request] = srv._host.requests
    assert request["url"] == f"https://{HOST}/v1/messages" and request["headers"]["x-api-key"] == KEY


@pytest.mark.parametrize("held", [KEY, f"sk-ant-api03-{MARK} held before the declaration"],
                         ids=["a key", "a value the check would refuse"])
def test_a_ring_consolidate_wrote_is_taken_over_as_it_stands(srv, ring, monkeypatch, held):
    """consolidate stores ANTHROPIC_API_KEY under the declared name, unchecked, and its template gives admin a "*". The
    generic route stops sending the key, and the store, the manifest and the grants stay as they were, byte for byte."""
    slot = consolidate.KeySlot(
        keyring_name=consolidate.to_keyring_name("ANTHROPIC_API_KEY"),
        service=consolidate.classify("ANTHROPIC_API_KEY"), description="ANTHROPIC_API_KEY from .env",
        sources=[(".env", "ANTHROPIC_API_KEY", consolidate.vhash(held))], _value=held)
    assert (slot.keyring_name, slot.service) == (KEY_NAME, "anthropic")
    ring.write(store=consolidate.gen_secrets([slot]))
    (ring.dir / "secret_manifest.json").write_text(json.dumps(consolidate.gen_manifest([slot])), encoding="utf-8")
    grants = consolidate.gen_permissions_template([slot])
    assert grants["_admin"] == ["*"]
    write_grants(ring, {**grants, "claude": [KEY_NAME]})  # and a caller the buyer has granted it to since
    before = fx.snapshot(ring.dir)
    verified(monkeypatch, srv)
    reads = []
    monkeypatch.setattr(srv, "_get_secret", lambda name: reads.append(name))
    for caller in ("claude", "_admin"):
        monkeypatch.setenv("COREFORGED_CALLER", caller)
        r = srv.keyring_authenticated_request(secret_name=KEY_NAME, **copy.deepcopy(REQUESTS["anthropic"]))
        assert r == {"error": declarations.off_route(KEY_NAME), "errorCategory": "validation",
                     "isRetryable": False}, caller
    assert srv._host.requests == [] and reads == []
    after = fx.snapshot(ring.dir)
    assert {f: h for f, h in after.items() if f != fx.LEDGER} == {f: h for f, h in before.items() if f != fx.LEDGER}
    crypto = importlib.import_module("cfkr_crypto")
    assert crypto.decrypt_store(ring.store_path.read_text(encoding="utf-8")) == {KEY_NAME: held}


# --- keyring_run_cli --------------------------------------------------------------------------------------------------

# An adapter of each kind for the key: a program, an interpreter that runs a pinned script, and the name in capitals.
ADAPTERS = {
    "a program": {"service": "s116-cli", "secret_name": KEY_NAME, "env_mapping": {"S116_KEY": "{secret}"},
                  "allowed_commands": ["twine"], "subcommands": {"twine": ["check"]}},
    "an interpreter that runs a pinned script": {
        "service": "s116-cli", "secret_name": KEY_NAME, "env_mapping": {"S116_KEY": "{secret}"},
        "allowed_commands": ["python"], "argv_prefixes": [["python", "lab.py"]], "pin_root_env": "S116_LAB_ROOT"},
    "the name in capitals": {"service": "s116-cli", "secret_name": KEY_NAME.upper(),
                             "env_mapping": {"S116_KEY": "{secret}"}, "allowed_commands": ["twine"],
                             "subcommands": {"twine": ["check"]}},
}
COMMANDS = {"twine": ["twine", "check", "dist/s116.whl"], "python": ["python", "lab.py"]}


@pytest.mark.parametrize("cfg", ADAPTERS.values(), ids=ADAPTERS.keys())
def test_no_cli_adapter_for_the_key_ever_loads(ring, cfg):
    assert any(e.endswith(NO_CLI) and f"'{KEY_NAME}'" in e for e in cli_adapters.validate(cfg))
    folder = ring.dir / "cli_adapters"
    folder.mkdir(exist_ok=True)
    (folder / "s116.json").write_text(json.dumps(cfg), encoding="utf-8")
    registry = cli_adapters.load()
    assert "s116-cli" not in registry.adapters and NO_CLI in registry.problems["s116-cli"]


@pytest.mark.parametrize("cfg", ADAPTERS.values(), ids=ADAPTERS.keys())
def test_run_cli_refuses_the_key_from_an_adapter_that_got_past_the_registry(srv, ring, monkeypatch, tmp_path, cfg):
    """The second line: should anything hand keyring_run_cli an adapter for the key, the key is refused before it is
    read, and nothing runs."""
    name = cfg["secret_name"]
    write_grants(ring, {"claude": [name]})
    monkeypatch.setattr(srv.cli_adapters, "load",
                        lambda: cli_adapters.Registry(adapters={cfg["service"]: {**cfg, "_origin": "test"}}))
    monkeypatch.setattr(srv, "_get_secret", lambda n: pytest.fail("a value was read"))
    monkeypatch.setattr(cli_bridge, "_run_bounded", lambda *a, **k: pytest.fail("a command ran"))
    r = srv.keyring_run_cli(service=cfg["service"], command=COMMANDS[cfg["allowed_commands"][0]],
                            working_dir=str(tmp_path), purpose="s116 test")
    assert r["error"].endswith(NO_CLI) and f"'{KEY_NAME}'" in r["error"]
    [denial] = ring.ledger()
    assert (denial["status"], denial["agent"], denial["secret"], denial["reason"], denial["via"]) == (
        "denied", "claude", name, "declared_secret", "run_cli")


# --- a "*" in a gateway that manages principals -----------------------------------------------------------------------

def test_a_star_reaches_the_key_only_for_the_proxys_principal(srv, monkeypatch):
    """Docked by a gateway, the KeyRing keeps a declared name for the principal its route is: a "*" held by anyone else,
    admin, default, _default and the products among them, does not reach it. The gateway's product table is stood in
    for by its two products' principals, both docked."""
    monkeypatch.setattr(srv, "GATEWAY_PRINCIPALS", frozenset({"pmm", "dam"}))
    monkeypatch.setattr(cfmcp_principal, "_docked", {"pmm", "dam"})
    assert srv._managed()
    holders = ("_admin", "admin", "claude", "default", "pmm", "dam", PROXY)
    perms = {**dict.fromkeys(holders, ["*"]), "_default": ["*"]}
    assert {who for who in (*holders, "s116-unlisted") if srv._may_use(who, KEY_NAME, perms)} == {PROXY}
    # And the proxy's "*" reaches no product's key.
    assert not srv._may_use(PROXY, "cf-gads-refresh-token", perms)
    assert not srv._may_use(PROXY, "cf-ga4-credentials", perms)


# --- coreforged-mcp keyring add ---------------------------------------------------------------------------------------

class Keyboard:
    """Stands in for the person at the terminal: getpass returns what they type, and fails when nothing was typed."""

    def __init__(self):
        self.typed = []

    def type(self, value: str) -> None:
        self.typed.append(value)

    def getpass(self, prompt="Password: ", stream=None):
        if not self.typed:
            raise AssertionError("getpass was called, but nothing was typed")
        return self.typed.pop(0)


@pytest.fixture
def bare_ring(monkeypatch, tmp_path):
    return fx.scratch_ring(monkeypatch, tmp_path / "home", caller=None)


@pytest.fixture
def keyboard(monkeypatch):
    kb = Keyboard()
    monkeypatch.setattr(intake, "_stdin_is_terminal", lambda: True)
    monkeypatch.setattr(getpass, "getpass", kb.getpass)
    return kb


@pytest.fixture
def keyring_add(monkeypatch):
    """`coreforged-mcp keyring add ...` through the gateway's own entry, loaded fresh, with its welcome page stood in
    for and sys.path put back after. Returns the exit code."""
    monkeypatch.setattr(sys, "path", list(sys.path))
    spec = importlib.util.spec_from_file_location("_s116_cli", fx.SRC / "cfmcp_cli.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    welcome = types.ModuleType("coreforged_mcp.cfmcp_welcome")
    welcome.show_welcome = lambda quiet=False: False
    monkeypatch.setitem(sys.modules, "coreforged_mcp.cfmcp_welcome", welcome)

    def run(*args) -> int:
        monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "--quiet", "keyring", "add", *args])
        try:
            cli.main()
        except SystemExit as e:
            return e.code
        return 0
    return run


def test_keyring_add_stores_the_key_only_past_its_check(bare_ring, keyboard, keyring_add, capsys):
    for typed, words in ((ADMIN_KEY, "this is an Admin API key"), (LOGIN_TOKEN, "this is a Claude login token"),
                         (made_up("sk-ant-api03-", 39), "expected an Anthropic API key")):
        keyboard.type(typed)
        assert keyring_add(KEY_NAME, "--prompt", "--grant", PROXY) == 1
        out = capsys.readouterr()
        assert words in out.err and "Nothing was stored." in out.err
        assert MARK not in out.out + out.err
    assert not bare_ring.store_path.exists() and bare_ring.ledger() == []
    # A near miss in case is refused before anyone is asked to type.
    assert keyring_add("Anthropic-API-Key", "--prompt", "--grant", PROXY) == 1
    assert "differs from the declared name 'anthropic-api-key' only in case" in capsys.readouterr().err

    keyboard.type(f"  {KEY}\n")
    assert keyring_add(KEY_NAME, "--prompt", "--grant", PROXY) == 0
    out = capsys.readouterr()
    assert "Paste or type your Anthropic API key (it starts sk-ant-api)" in out.out
    assert f"granted '{KEY_NAME}' to '{PROXY}'" in out.out and f"bound to {HOST} (service anthropic)" in out.out
    assert MARK not in out.out + out.err and MARK not in bare_ring.plain_files()
    crypto = importlib.import_module("cfkr_crypto")
    assert crypto.decrypt_store(bare_ring.store_path.read_text(encoding="utf-8")) == {KEY_NAME: KEY}
    entry = json.loads((bare_ring.dir / "secret_manifest.json").read_text(encoding="utf-8"))["secrets"][KEY_NAME]
    assert entry["service"] == "anthropic" and entry["hosts"] == [HOST] and "custom" not in entry
    assert json.loads((bare_ring.dir / "permissions.json").read_text(encoding="utf-8"))[PROXY] == [KEY_NAME]
    [line] = bare_ring.ledger()
    assert {k: line[k] for k in ("status", "agent", "secret", "service", "via", "grant")} == {
        "status": "added", "agent": "intake", "secret": KEY_NAME, "service": "anthropic", "via": "prompt",
        "grant": PROXY}
