# INTENT: code does read 1.5.5 where release 1.5.4 was read, so the gateway every DAM fixture states is 1.5.5, DAM's new floor; check expects the number 1.5.4 and this copy expects 1.5.5 and nothing else; spec says release 1.5.5 is the number because 1.5.4 never shipped (his word, 2026-12-07, release 1.5.5's version bump)
# Earlier INTENT line, kept as a plain comment: code does start Digital Analytics' server only on gateway 1.5.4 or later and refuse an older one with DAM 1.5.4 needs coreforged-mcp 1.5.4 or later; check expects 1.5.3 as DAM's floor, its version, the message and the gateway every fixture states; spec says his go of 2026-11-15 to 1.5.4's release steps (lifecycle step 0, business/products/AGENTS.md) and the release record dam-pmm-eom@1.5.4.
"""Shared loaders for Digital Analytics Manager (DAM) plugin tests (EPIC-BIAB-261 S-02).

Every DAM module is loaded straight from src/ by file path via importlib, never
via `import coreforged_mcp...`. Two independent reasons force this, not just one:

1. The `digital-analytics` plugin directory has a hyphen in its name, so it is
   not importable through a normal dotted `import` statement at all (matches
   the existing tests/test_keyring_guards.py pattern for the same reason).
2. S-02 recon found the **pip-installed `coreforged_mcp` in site-packages is a
   stale, materially different copy of src/coreforged_mcp** (confirmed by diff:
   identity.py in site-packages lacks multi-product support, the keyring-backed
   shard storage, and even points at a different Supabase project URL than the
   repo source). `import coreforged_mcp.identity` would silently test the WRONG
   code. Loading by explicit src/ path is the only way to guarantee these tests
   pin the repo's actual current behavior. See test_dam_identity.py for the
   `# finding:` this produced.
"""
import contextlib
import importlib.util
import sys
import types
from pathlib import Path

DAM_DIR = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "digital-analytics"
GATEWAY_DIR = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp"


def load_module(name: str, path: Path):
    """Load a module fresh from an absolute file path, registered under `name`."""
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def load_journey(name="_dam_journey_test"):
    return load_module(name, DAM_DIR / "journey.py")


def load_credentials(name="_dam_credentials_test"):
    return load_module(name, DAM_DIR / "credentials.py")


GATEWAY_VERSION = "1.5.5"   # DAM's floor (it opens DAM_RefinedWisdom1.md): what a gateway that can host it says it is


@contextlib.contextmanager
def as_gateway(version=GATEWAY_VERSION):
    """Run the body as a gateway that states `version` (EPIC-LAUNCHTRAIN-266 S-02).

    DAM's startup check reads coreforged_mcp.__version__, the way `coreforged-mcp --version` does, and the
    `coreforged_mcp` a test imports by name is whatever sys.path finds first: a stale site-packages copy here (see
    the module docstring), not this repo. A load that isn't about the check is made as a gateway at DAM's floor,
    which is what the released gateway says. The package's own value is put back afterwards.
    """
    import coreforged_mcp

    had = hasattr(coreforged_mcp, "__version__")
    saved = getattr(coreforged_mcp, "__version__", None)
    coreforged_mcp.__version__ = version
    try:
        yield
    finally:
        if had:
            coreforged_mcp.__version__ = saved
        else:
            del coreforged_mcp.__version__


def load_server(name="_dam_server_test"):
    """Load server.py.

    server.py tries `from . import credentials as creds` first; that raises
    ImportError under spec_from_file_location (no package context), so it
    falls back to bare `import credentials as creds` / `import journey` --
    which succeeds because server.py inserts its own directory into sys.path
    before the try/except. Those bare-named modules land in
    sys.modules["credentials"] / sys.modules["journey"], NOT under this
    function's `name`. To control credentials/journey behavior from a
    server.py test, patch `server_mod.creds` / `server_mod.journey`
    attributes directly -- that's the same object either way.
    """
    with as_gateway():
        return load_module(name, DAM_DIR / "server.py")


def load_identity(name="_dam_identity_test"):
    return load_module(name, GATEWAY_DIR / "cfmcp_identity.py")


def load_guidebook_decode(name="_dam_guidebook_decode_test"):
    return load_module(name, GATEWAY_DIR / "cfmcp_guidebook_decode.py")


def make_fake_keyring_crypto():
    """A deterministic, local stand-in for coreforged_mcp.plugins.keyring.cfkr_crypto.

    identity.py and guidebook_decode.py both do a lazy, absolute import of this
    module from inside functions:
        from coreforged_mcp.plugins.keyring.cfkr_crypto import decrypt_store, write_secrets
    That import resolves against whatever `coreforged_mcp` package sys.path
    finds first -- the stale site-packages copy (see module docstring), not
    this repo. Install this fake into sys.modules so tests are isolated from
    that ambiguity entirely: no real crypto, no real file paths, no dependency
    on what happens to be pip-installed.
    """
    import json as _json

    fake = types.ModuleType("coreforged_mcp.plugins.keyring.cfkr_crypto")

    def decrypt_store(raw: str) -> dict:
        if not raw:
            return {}
        return _json.loads(raw)

    def write_secrets(path, data: dict, remove=()) -> None:
        import os
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            _json.dump(data, f)

    def update_store(path, changes=None, remove=(), *, seed=None, whole=False) -> dict:
        """The real writer's contract without the lock or the encryption: the keys in ``changes`` are set,
        the names in ``remove`` go, and every other key the file holds stays. identity.py writes through it."""
        import os
        names = {remove} if isinstance(remove, str) else set(remove or ())
        changes = dict(changes or {})
        current = {}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                current = decrypt_store(f.read())
        write_secrets(path, {**{k: v for k, v in current.items() if k not in names}, **changes})
        return {"added": sorted(k for k in changes if k not in current),
                "replaced": sorted(k for k in changes if k in current),
                "removed": sorted(k for k in names if k in current)}

    def not_written_message(path, error) -> str:
        return f"the store at '{path}' could not be written ({type(error).__name__})"  # the real sentence is longer

    fake.decrypt_store = decrypt_store
    fake.write_secrets = write_secrets
    fake.update_store = update_store
    fake.not_written_message = not_written_message
    return fake


def install_fake_keyring_crypto(monkeypatch):
    """Inject the fake crypto module for the duration of one test."""
    fake = make_fake_keyring_crypto()
    monkeypatch.setitem(sys.modules, "coreforged_mcp.plugins.keyring.cfkr_crypto", fake)
    return fake
