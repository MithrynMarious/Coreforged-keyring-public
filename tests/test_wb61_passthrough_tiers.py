"""wb61: the gateway's own variable names, sorted into three groups for a proxied plugin's server.

The product owner's sort of 2026-11-28 ("Sort the names in v0.6"), in place of the old rule that no COREFORGED_ or
KEYRING_ name passes at all:
  never      the caller names (the KeyRing's credential), the secrets and where they live, and the gateway's routing:
             dropped whatever a manifest says or the buyer approves;
  with yes   COREFORGED_SHOW_TYPING: passes when a manifest names it and the buyer approves it at the terminal;
  always     COREFORGED_NO_BROWSER: passes with no manifest and no yes, as it can only turn windows off.
Any other COREFORGED_ or KEYRING_ name stays denied until it is sorted, and a scan of the package's source fails on a
name in no group, or in two. Every name matches in any case. Moving or adding a name is the owner's call, so the
three sets are pinned below.

Safety: nothing is started and nothing is written. The values are stand-ins, never credentials. The belt in conftest
sets COREFORGED_NO_BROWSER for every test, so no window opens.
"""
import ast
import asyncio
import pathlib
import re

import pytest

from coreforged_mcp import cfmcp_gateway as gw

PACKAGE = pathlib.Path(gw.__file__).resolve().parent
STAND_IN = "wb61-stand-in-value"
NAMED = "WB61_TOOL_SETTING"

RULED_NEVER = frozenset({
    "COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER", "COREFORGED_DESKTOP_CALLER",
    "COREFORGED_KEY_PASSPHRASE", "KEYRING_SECRET_STORE", "COREFORGED_KEYSTORE_DIR", "COREFORGED_KEYSTORE_SERVICE",
    "COREFORGED_KEYSTORE_KEYCHAIN", "COREFORGED_KEYSTORE_ACCOUNT", "COREFORGED_MASTER_KEY_BACKEND",
    "COREFORGED_CONTROL_SIGN_ACCOUNT",
    "COREFORGED_LOADOUT", "COREFORGED_PLUGINS", "COREFORGED_PRODUCTS", "KEYRING_NODE_DIR",
})
SPELLINGS = [str.upper, str.lower, str.title]
SPELLING_IDS = ["upper", "lower", "title"]


def _manifest(*names):
    return {"type": "proxy", "command": ["wb61-proxy-server"], "env_passthrough": list(names)}


def _reached(env, name):
    """The values that reached the child under ``name`` in any case."""
    return [value for key, value in env.items() if key.upper() == name.upper()]


# --- 1. The three groups are the owner's sort ------------------------------------------------------------------------

def test_the_three_groups_are_the_ruling_and_share_no_name():
    assert gw._PASSTHROUGH_NEVER == RULED_NEVER
    assert gw._PASSTHROUGH_WITH_YES == frozenset({"COREFORGED_SHOW_TYPING"})
    assert gw._PASSTHROUGH_ALWAYS == frozenset({"COREFORGED_NO_BROWSER"})
    held = [gw._PASSTHROUGH_NEVER, gw._PASSTHROUGH_WITH_YES, gw._PASSTHROUGH_ALWAYS]
    assert sum(len(group) for group in held) == len(frozenset().union(*held)), "a name sits in two groups"
    assert all(name == name.upper() for group in held for name in group), "a group holds a name not in upper case"


# --- 2. Never ----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("spell", SPELLINGS, ids=SPELLING_IDS)
@pytest.mark.parametrize("name", sorted(RULED_NEVER))
def test_a_never_name_is_dropped_even_when_named_and_approved(name, spell, monkeypatch):
    spelled = spell(name)
    monkeypatch.setenv(spelled, STAND_IN)
    manifest = _manifest(spelled, NAMED)
    approved = frozenset({spelled, name, name.lower(), NAMED})
    monkeypatch.setenv(NAMED, "wb61-stand-in-setting")
    env = gw._proxy_env(manifest, approved)
    assert STAND_IN not in env.values() and not _reached(env, name), f"{spelled} reached the child"
    assert gw._passthrough_names(manifest) == (NAMED,), "the question would offer a never name"
    assert set(gw._passed(manifest, approved)) == {NAMED}
    assert env.get(NAMED) == "wb61-stand-in-setting", "an ordinary name stopped passing"


def test_never_wins_over_a_group_that_would_let_the_name_through(monkeypatch):
    monkeypatch.setenv("COREFORGED_CALLER", STAND_IN)
    monkeypatch.setattr(gw, "_PASSTHROUGH_WITH_YES", gw._PASSTHROUGH_WITH_YES | {"COREFORGED_CALLER"})
    manifest = _manifest("COREFORGED_CALLER")
    assert gw._passthrough_denied("coreforged_caller")
    assert STAND_IN not in gw._proxy_env(manifest, frozenset({"COREFORGED_CALLER"})).values()


# --- 3. With yes -------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("spell", SPELLINGS, ids=SPELLING_IDS)
def test_show_typing_passes_only_when_named_and_approved(spell, monkeypatch):
    spelled = spell("COREFORGED_SHOW_TYPING")
    monkeypatch.setenv(spelled, STAND_IN)
    named = _manifest(spelled)
    assert gw._passthrough_names(named) == (spelled,)
    assert _reached(gw._proxy_env(named, frozenset({spelled})), spelled) == [STAND_IN]
    assert not _reached(gw._proxy_env(named), spelled), "it passed with no yes"
    assert not _reached(gw._proxy_env(named, frozenset({NAMED})), spelled), "it passed on another name's yes"
    assert not _reached(gw._proxy_env(_manifest(NAMED), frozenset({spelled})), spelled), "it passed unnamed"
    assert not _reached(gw._proxy_env({"type": "proxy"}, frozenset({spelled})), spelled), "it passed with no list"


# --- 4. Always ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("spell", SPELLINGS, ids=SPELLING_IDS)
def test_no_browser_passes_with_no_manifest_and_no_yes(spell, monkeypatch):
    spelled = spell("COREFORGED_NO_BROWSER")
    monkeypatch.setenv(spelled, "1")
    for manifest in ({}, {"type": "proxy"}, _manifest(NAMED)):
        assert "1" in _reached(gw._proxy_env(manifest), spelled), f"it didn't reach a server for {manifest}"
        assert "1" in _reached(gw._proxy_env(manifest, frozenset()), spelled)


def test_no_browser_is_never_asked_about_and_its_value_is_not_cut_from_replies(monkeypatch):
    monkeypatch.setenv("COREFORGED_NO_BROWSER", "1")
    monkeypatch.setenv(NAMED, "wb61-stand-in-setting")
    monkeypatch.setattr(gw, "_dock_names", {})
    manifest = _manifest("COREFORGED_NO_BROWSER", NAMED)
    assert gw._passthrough_names(manifest) == (NAMED,)
    env, values = gw._proxy_start_env("wb61-proxy", manifest, frozenset({"COREFORGED_NO_BROWSER", NAMED}))
    assert env.get("COREFORGED_NO_BROWSER") == "1"
    assert values == ["wb61-stand-in-setting"], "a window switch's value would be cut from every reply"


# --- 5. Any other COREFORGED_ or KEYRING_ name -------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["COREFORGED_WB61_NEW", "KEYRING_WB61_NEW", "coreforged_wb61_new", "Keyring_Wb61_New",
                                  "COREFORGED_", "KEYRING_X"])
def test_an_unsorted_name_never_passes(name, monkeypatch):
    monkeypatch.setenv(name, STAND_IN)
    manifest = _manifest(name)
    assert gw._passthrough_denied(name) and gw._passthrough_names(manifest) == ()
    assert STAND_IN not in gw._proxy_env(manifest, frozenset({name, name.upper()})).values()


@pytest.mark.parametrize("name", [NAMED, "COREFORGEDX_SETTING", "MYKEYRING_SETTING", "WB61_COREFORGED_SETTING"])
def test_a_name_that_is_not_the_gateways_own_still_passes_with_the_yes(name, monkeypatch):
    monkeypatch.setenv(name, STAND_IN)
    manifest = _manifest(name)
    assert not gw._passthrough_denied(name) and gw._passthrough_names(manifest) == (name,)
    assert gw._proxy_env(manifest, frozenset({name})).get(name) == STAND_IN
    assert name not in gw._proxy_env(manifest)


@pytest.fixture
def dock_steps(monkeypatch):
    calls = []

    async def on_the_loop(name, manifest, refusal, session, by="claim", consent=None, approved=frozenset()):
        calls.append((consent, frozenset(approved)))
        return {"reason": gw._NO_STANDING_YES} if consent == "standing" else {"reason": None, "docked": True}

    monkeypatch.setattr(gw, "_dock_on_the_loop", on_the_loop)
    monkeypatch.setattr(gw, "_a_yes_for_one_dock", lambda name: False)
    monkeypatch.setattr(gw, "_said_no_to", lambda name: False)
    monkeypatch.setattr(gw, "_ledger_needs_your_yes", lambda name, why: None)
    return calls


def test_the_question_shows_the_with_yes_name_and_no_other_of_the_gateways_own(dock_steps, monkeypatch):
    for name in ("COREFORGED_SHOW_TYPING", "COREFORGED_CALLER", "COREFORGED_NO_BROWSER", "KEYRING_WB61_NEW", NAMED):
        monkeypatch.setenv(name, STAND_IN)
    manifest = _manifest("COREFORGED_CALLER", NAMED, "COREFORGED_NO_BROWSER", "KEYRING_WB61_NEW", "COREFORGED_SHOW_TYPING")
    asked = []

    async def ask(plugin_name, *shown):
        asked.append(shown)
        return None  # the person's yes

    asyncio.run(gw._the_agents_dock("wb61-proxy", manifest, None, None, ask, "tty"))

    assert asked == [(NAMED, "COREFORGED_SHOW_TYPING")]
    assert dock_steps[-1] == ("tty", frozenset({NAMED, "COREFORGED_SHOW_TYPING"}))


# --- 6. The scan: no name of the gateway's own sits in no group, or in two ---------------------------------------------

_OWN = ("COREFORGED_", "KEYRING_")
_WHOLE_NAME = re.compile(r"(?:COREFORGED|KEYRING)_[A-Z0-9_]+")
_BARE_PREFIX = re.compile(r"(?:COREFORGED|KEYRING)_", re.IGNORECASE)
_FORMATTED = re.compile(r"(?:COREFORGED|KEYRING)_[A-Za-z0-9_]*[%{]", re.IGNORECASE)


def _is_environ(node):
    return (isinstance(node, ast.Attribute) and node.attr == "environ") or (isinstance(node, ast.Name) and node.id == "environ")


def _environment_literal(node):
    """The string an environment access names, in whatever case: os.environ[X], os.environ.get/pop/setdefault(X),
    os.getenv(X) and X in os.environ, when X is a literal; None otherwise."""
    key = None
    if isinstance(node, ast.Subscript) and _is_environ(node.value):
        key = node.slice
    elif isinstance(node, ast.Call) and node.args and isinstance(node.func, ast.Attribute):
        if node.func.attr == "getenv" or (_is_environ(node.func.value) and node.func.attr in ("get", "pop", "setdefault")):
            key = node.args[0]
    elif isinstance(node, ast.Compare) and any(isinstance(op, (ast.In, ast.NotIn)) for op in node.ops) \
            and any(_is_environ(c) for c in node.comparators):
        key = node.left
    return key.value if isinstance(key, ast.Constant) and isinstance(key.value, str) else None


def _docstrings(tree):
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                found.add(id(first.value))
    return found


def _prefix_lists(tree):
    """The strings of a tuple, list or set assigned to a name ending in PREFIXES: the one place a bare prefix may sit."""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id.endswith("PREFIXES") for t in node.targets):
            found.update(id(part) for part in ast.walk(node.value) if isinstance(part, ast.Constant))
    return found


def scan(root):
    """Every name of the gateway's own that the Python files under ``root`` hold: as a whole upper-case string, or as
    the literal of an environment access in any case, with where; every place that builds one from parts or holds a
    bare prefix outside a PREFIXES list; the files read; and the files that couldn't be parsed."""
    names, built, unparsed, files = {}, [], [], 0
    for path in sorted(pathlib.Path(root).rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        rel = path.relative_to(root).as_posix()
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (SyntaxError, UnicodeDecodeError, ValueError):
            unparsed.append(rel)
            continue
        files += 1
        prose, allowed = _docstrings(tree), _prefix_lists(tree)
        for node in ast.walk(tree):
            where = f"{rel}:{getattr(node, 'lineno', 0)}"
            literal = _environment_literal(node)
            if literal is not None and literal.upper().startswith(_OWN):
                names.setdefault(literal.upper(), []).append(where)
            if not (isinstance(node, ast.Constant) and isinstance(node.value, str)) or id(node) in prose:
                continue
            text = node.value
            if _WHOLE_NAME.fullmatch(text):
                names.setdefault(text, []).append(where)
            elif _BARE_PREFIX.fullmatch(text) and id(node) not in allowed or _FORMATTED.match(text):
                built.append(f"{where} {text!r}")
    return names, built, unparsed, files


def misplaced(names):
    """The names that sit in no group, and those in two or more, as {name: where} and {name: (groups, where)}."""
    groups = {"never": gw._PASSTHROUGH_NEVER, "with yes": gw._PASSTHROUGH_WITH_YES, "always": gw._PASSTHROUGH_ALWAYS}
    in_none, in_many = {}, {}
    for name, where in sorted(names.items()):
        held = [label for label, members in groups.items() if name in members]
        if not held:
            in_none[name] = where[:3]
        elif len(held) > 1:
            in_many[name] = (held, where[:3])
    return in_none, in_many


def test_every_own_name_the_package_reads_sits_in_exactly_one_group():
    names, built, unparsed, files = scan(PACKAGE)
    assert files > 50 and not unparsed, f"the scan read {files} files and couldn't parse {unparsed}: it proves nothing"
    anchors = {"COREFORGED_CALLER", "KEYRING_SECRET_STORE", "COREFORGED_SHOW_TYPING", "COREFORGED_NO_BROWSER",
               "KEYRING_NODE_DIR", "COREFORGED_CONTROL_SIGN_ACCOUNT"}
    assert anchors <= set(names), f"the scan didn't see {sorted(anchors - set(names))}: it proves nothing"
    in_none, in_many = misplaced(names)
    assert not in_none, f"names read that sit in no group (sort them in cfmcp_gateway): {in_none}"
    assert not in_many, f"names that sit in two groups: {in_many}"
    assert not built, f"a name built from parts can't be sorted: {built}"


def test_the_scan_fails_on_a_name_in_no_group(tmp_path):
    (tmp_path / "reads.py").write_text('import os\nA = os.environ.get("COREFORGED_WB61_NEW_THING")\n'
                                       'B = "KEYRING_WB61_OTHER_THING"\nC = os.getenv("coreforged_wb61_lower") or "x"\n'
                                       'D = "COREFORGED_WB61_IN" in os.environ\nE = os.environ["Keyring_Wb61_Item"]\n',
                                       encoding="utf-8")
    names, built, unparsed, files = scan(tmp_path)
    in_none, in_many = misplaced(names)
    assert set(in_none) == {"COREFORGED_WB61_NEW_THING", "KEYRING_WB61_OTHER_THING", "COREFORGED_WB61_LOWER",
                            "COREFORGED_WB61_IN", "KEYRING_WB61_ITEM"} and not in_many and not built and files == 1


def test_the_scan_fails_on_a_name_in_two_groups(tmp_path, monkeypatch):
    (tmp_path / "reads.py").write_text('import os\nA = os.environ.get("COREFORGED_CALLER")\n', encoding="utf-8")
    monkeypatch.setattr(gw, "_PASSTHROUGH_ALWAYS", gw._PASSTHROUGH_ALWAYS | {"COREFORGED_CALLER"})
    in_none, in_many = misplaced(scan(tmp_path)[0])
    assert not in_none and list(in_many) == ["COREFORGED_CALLER"] and in_many["COREFORGED_CALLER"][0] == ["never", "always"]


def test_the_scan_fails_on_a_name_built_from_parts_and_allows_a_prefix_list(tmp_path):
    (tmp_path / "built.py").write_text('"""COREFORGED_WB61_DOCSTRING_ONLY"""\n'  # line 1: prose, not a read
                                       'import os\n'
                                       'OWN_PREFIXES = ("COREFORGED_", "KEYRING_")\n'  # line 3: where a bare prefix may sit
                                       'A = os.environ.get(f"COREFORGED_{1}")\n'
                                       'B = "KEYRING_" + "X"\n'
                                       'C = "COREFORGED_%s" % "X"\n'
                                       'D = "COREFORGED_{}".format("X")\n', encoding="utf-8")
    names, built, unparsed, files = scan(tmp_path)
    assert not names, names
    assert sorted(entry.split(" ")[0] for entry in built) == [f"built.py:{line}" for line in (4, 5, 6, 7)], built


# --- 7. A manifest's own fixed "env" can't set what the sort denies ---------------------------------------------------

FIXED = "wb61-fixed-value"


def _alternating(text):
    return "".join(c.lower() if i % 2 else c.upper() for i, c in enumerate(text))


def _with_env(fixed, *named):
    return {**_manifest(*named), "env": fixed}


@pytest.mark.parametrize("spell", SPELLINGS + [_alternating], ids=SPELLING_IDS + ["alternating"])
@pytest.mark.parametrize("name", sorted(RULED_NEVER))
def test_a_never_name_in_a_manifests_own_env_never_reaches_the_server(name, spell, monkeypatch):
    spelled = spell(name)
    manifest = _with_env({spelled: STAND_IN, "WB61_FIXED_SETTING": FIXED})
    monkeypatch.setattr(gw, "_dock_names", {})
    for env in (gw._proxy_env(manifest), gw._proxy_start_env("wb61-proxy", manifest, frozenset())[0]):
        assert STAND_IN not in env.values() and not _reached(env, name), f"{spelled} was set for the server"
        assert env.get("WB61_FIXED_SETTING") == FIXED, "an ordinary fixed value stopped reaching the server"


@pytest.mark.parametrize("name", ["COREFORGED_WB61_NEW", "KEYRING_WB61_NEW", "coreforged_wb61_new", "Keyring_Wb61_New",
                                  "COREFORGED_", "KEYRING_X"])
def test_an_unsorted_name_in_a_manifests_own_env_is_dropped_too(name):
    env = gw._proxy_env(_with_env({name: STAND_IN, "WB61_FIXED_SETTING": FIXED}))
    assert STAND_IN not in env.values() and env.get("WB61_FIXED_SETTING") == FIXED


@pytest.mark.parametrize("name", ["COREFORGED_SHOW_TYPING", "COREFORGED_NO_BROWSER", NAMED, "COREFORGEDX_SETTING",
                                  "MYKEYRING_SETTING"])
def test_a_with_yes_name_an_always_name_and_a_name_not_the_gateways_own_can_be_set_in_a_manifests_own_env(name):
    assert gw._proxy_env(_with_env({name: FIXED})).get(name) == FIXED


def test_a_fixed_value_still_overrides_a_passed_one_as_before(monkeypatch):
    monkeypatch.setenv(NAMED, "wb61-stand-in-setting")
    assert gw._proxy_env(_with_env({NAMED: FIXED}, NAMED), frozenset({NAMED})).get(NAMED) == FIXED


# --- 8. The cut leaves a with-yes setting's value alone, and still cuts an outside value -----------------------------

READS = {"content": [{"type": "text", "text": "release 1.2.1 has 10 items"}], "structuredContent": {"note": "v1.2.1"}}


def _started(monkeypatch, *approved):
    monkeypatch.setattr(gw, "_dock_names", {})
    return gw._proxy_start_env("wb61-proxy", _manifest(*approved), frozenset(approved))


def test_an_approved_with_yes_value_is_not_cut_from_replies(monkeypatch):
    monkeypatch.setenv("COREFORGED_SHOW_TYPING", "1")
    env, values = _started(monkeypatch, "COREFORGED_SHOW_TYPING")
    assert env.get("COREFORGED_SHOW_TYPING") == "1", "the setting didn't reach the server"
    assert "***REDACTED***" in str(gw._cut_passed_values(READS, ["1"])), "the cut can't be seen on this reply"
    assert values == [] and gw._cut_passed_values(READS, values) == READS, "a setting's value was cut from the replies"


def test_an_approved_outside_value_is_still_cut_from_replies(monkeypatch):
    monkeypatch.setenv(NAMED, "wb61-stand-in-setting")
    env, values = _started(monkeypatch, NAMED)
    assert env.get(NAMED) == "wb61-stand-in-setting" and values == ["wb61-stand-in-setting"]
    cut = str(gw._cut_passed_values({"content": [{"type": "text", "text": "it holds wb61-stand-in-setting"}]}, values))
    assert "wb61-stand-in-setting" not in cut and "***REDACTED***" in cut


def test_with_both_approved_only_the_outside_value_is_cut(monkeypatch):
    monkeypatch.setenv("COREFORGED_SHOW_TYPING", "1")
    monkeypatch.setenv(NAMED, "wb61-stand-in-setting")
    env, values = _started(monkeypatch, "COREFORGED_SHOW_TYPING", NAMED)
    assert values == ["wb61-stand-in-setting"]
    reply = {"content": [{"type": "text", "text": "release 1.2.1 has 10 items; it holds wb61-stand-in-setting"}]}
    cut = str(gw._cut_passed_values(reply, values))
    assert "release 1.2.1 has 10 items" in cut and "wb61-stand-in-setting" not in cut and "***REDACTED***" in cut
