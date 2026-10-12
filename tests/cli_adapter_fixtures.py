"""A built-in CLI adapter that only the tests ship (EPIC-LAUNCHTRAIN-266 S-08, bullet S08g).

The Magistrate ruled on 2026-10-11 that the cloudsql adapter comes out of the product: "CloudSQL is city infrastructure
not something we can rely on in a product." The tests that used it as their built-in adapter use this one instead, so
none of them depends on a built-in the package ships. cli_adapters.load() reads every module in cli_adapters._BUILTINS,
and this one has cloudsql's shape, so each of those tests keeps its meaning: an interpreter that runs only the scripts
it pins, relative to the directory the operator names in a launch-environment variable (ROOT_ENV), and a secret name
read from the launch environment each time the registry loads (MACHINE_ENV), so a bad value is one of the registry's
problems.

Nothing in src/ imports this file. ship(monkeypatch) puts it in cli_adapters._BUILTINS for one test, in place of what
the package ships, with its two variables cleared.
"""
import os
import re
import sys
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cli_adapters  # noqa: E402

SERVICE = "acme"
ROOT_ENV = "ACME_TOOLS_ROOT"
MACHINE_ENV = "ACME_MACHINE"
# The scripts it pins, relative to the directory ROOT_ENV names: four in one folder, one of them a level down, and one
# in another folder, as cloudsql's were.
SCRIPTS = ("tools/acme/run.py", "tools/acme/sync.py", "tools/acme/sync_check.py", "tools/acme/migrations/migrate.py",
           "tools/grid/cross_grid.py")
_MACHINE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def secret_name() -> str:
    """The machine's key: <machine>-sa-key, the machine named by MACHINE_ENV ("local" when it is unset). The name
    doesn't contain SERVICE, so a check that finds the service in some output can't be passed by the secret's name."""
    machine = os.environ.get(MACHINE_ENV, "").strip().lower() or "local"
    if not _MACHINE.match(machine):
        raise ValueError(f"{MACHINE_ENV} must be a bare machine name, not '{machine}'")
    return f"{machine}-sa-key"


def config() -> dict:
    return {
        "service": SERVICE,
        "description": "A built-in adapter only the tests ship",
        "secret_name": secret_name(),
        "env_mapping": {"ACME_KEY_JSON": "{secret}"},
        "allowed_commands": ["python", "python3", "python.exe"],
        "argv_prefixes": [["python", script] for script in SCRIPTS],
        "pin_root_env": ROOT_ENV,
        "stdin_inject": None,
    }


def ship(monkeypatch):
    """This adapter as the one built-in for the rest of the test; returns this module."""
    for var in (ROOT_ENV, MACHINE_ENV):
        monkeypatch.delenv(var, raising=False)
    this = sys.modules[__name__]
    monkeypatch.setattr(cli_adapters, "_BUILTINS", (this,))
    return this
