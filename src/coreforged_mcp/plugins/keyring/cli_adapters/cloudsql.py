"""ForgeMind Cloud SQL adapter (CROSSWORD-244 S-12, machine-aware S-17, pinned S-65 r4).

Ported from the City keyring's cli_adapters/cloudsql.py. It injects a machine's
service-account key as FORGEMIND_CLOUDSQL_SA_JSON for the ForgeMind scripts, which build
IAM credentials from it without the key touching the conversation.

- The key is per machine, named from FORGEMIND_MACHINE in the keyring's launch environment:
  sparta -> forgemind-sparta-sa-key; unset -> forgemind-claudecode-sa-key (the City's main
  station).
- The interpreter runs only the pinned ForgeMind scripts. Their paths are relative to the
  checkout the operator names in KEYRING_FORGEMIND_ROOT; until that is set, every cloudsql
  command is refused.
"""

import os
import re

SERVICE = "cloudsql"
ROOT_ENV = "KEYRING_FORGEMIND_ROOT"
_MACHINE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def secret_name() -> str:
    machine = os.environ.get("FORGEMIND_MACHINE", "").strip().lower() or "claudecode"
    if not _MACHINE.match(machine):
        raise ValueError(f"FORGEMIND_MACHINE must be a bare machine name, not '{machine}'")
    return f"forgemind-{machine}-sa-key"


def config() -> dict:
    return {
        "service": SERVICE,
        "description": "ForgeMind Cloud SQL: runs the pinned ForgeMind scripts with this "
                       "machine's service-account key (FORGEMIND_CLOUDSQL_SA_JSON)",
        "secret_name": secret_name(),
        "env_mapping": {
            "FORGEMIND_CLOUDSQL_SA_JSON": "{secret}",
        },
        "allowed_commands": ["python", "python3", "python.exe"],
        # KEYRING-220 S-65 r4: the interpreter runs only these scripts, every one of which
        # reads the SA key through cloud.py. A caller-chosen script is refused, however it
        # is spelled.
        "argv_prefixes": [
            ["python", "tools/forgemind-mcp/cloud.py"],
            ["python", "tools/forgemind-mcp/sync.py"],
            ["python", "tools/forgemind-mcp/sync_live_check.py"],
            ["python", "tools/forgemind-mcp/migrations/migrate.py"],
            ["python", "tools/perpendicular_lens/cross_grid.py"],
        ],
        "pin_root_env": ROOT_ENV,
        "stdin_inject": None,
    }
