"""CLI adapter registry for keyring_run_cli (KEYRING-220 S-44).

An adapter names the KeyRing secret a command needs, the environment variables that carry
it, and the commands that may receive it. Adapters are yours: JSON files in
~/.coreforged/keyring/cli_adapters/, read on every call, so adding a service needs no code
change and no restart. They are data only: a Python file there is ignored, because loading
it would run code inside the keyring.

The package ships no adapter of its own: ``_BUILTINS``, the modules that would ship and be
reviewed with the package, is empty. ``load`` still reads it before your files. A file may
not reuse a built-in's name, so a planted file could not replace a built-in's pins, and it
may not name a built-in's secret, so it could not widen what that secret may run.

Every adapter, built in or yours, passes ``validate`` before it is used. The schema is the
(service, description, secret_name, env_mapping, allowed_commands,
argv_prefixes, stdin_inject, executable_pins) plus ``pin_root_env``, the launch-environment
variable that names the directory a relative pin resolves against, ``subcommands``, the
subcommands each program may run (S-67), and ``inherit_env``, the names from the keyring's own
environment the command needs beyond the bridge's base list (the strict env list, DEC-005; every
other inherited name is dropped). Reading on every call is safe to keep because of
what ``validate`` refuses for every adapter: a program that runs whatever it is handed
(cli_policy.RUNS_ANYTHING), a subcommand above the keyring's ceiling for its program, and a
secret whose destination is declared (cfkr_declarations.py), such as the Google Ads names.
"""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass, field

_KEYRING_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _KEYRING_DIR not in sys.path:
    sys.path.insert(0, _KEYRING_DIR)

import cfkr_cli_bridge as cli_bridge  # noqa: E402
import cfkr_cli_policy as cli_policy  # noqa: E402
import cfkr_control_signing as control_signing  # noqa: E402  (S-02: refuse a tampered adapter)
import cfkr_declarations as declarations  # noqa: E402
from cfkr_keyring_paths import user_keyring_dir  # noqa: E402

_BUILTINS = ()

_KEYS = {"service", "description", "secret_name", "env_mapping", "allowed_commands",
         "argv_prefixes", "argv_prefix", "stdin_inject", "executable_pins", "pin_root_env",
         "subcommands", "inherit_env"}
_SERVICE = re.compile(r"^[a-z0-9_-]+$")
_SECRET = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_VAR = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_MAX_FILE_BYTES = 64 * 1024


@dataclass
class Registry:
    adapters: dict[str, dict] = field(default_factory=dict)
    # service name (or file name) -> why that adapter is not available
    problems: dict[str, str] = field(default_factory=dict)


def user_adapter_dir() -> str:
    """~/.coreforged/keyring/cli_adapters, resolved when called (so a moved HOME is honoured)."""
    return os.path.join(user_keyring_dir(), "cli_adapters")


def _bare_program(name) -> bool:
    return (isinstance(name, str) and bool(name) and "/" not in name and "\\" not in name
            and not os.path.splitdrive(name)[0] and name not in (".", ".."))


def _plain_part(part) -> bool:
    return _bare_program(part) and not part.startswith("-")


def validate(cfg) -> list[str]:
    """Why this adapter may not be used; empty when it may."""
    if not isinstance(cfg, dict):
        return ["an adapter is a JSON object"]
    errs = []
    unknown = sorted(k for k in cfg if k not in _KEYS and not str(k).startswith("_"))
    if unknown:
        errs.append(f"unknown keys: {', '.join(unknown)}")
    if not (isinstance(cfg.get("service"), str) and _SERVICE.match(cfg["service"])):
        errs.append("service must be a lower-case name (a-z, 0-9, - and _)")
    if not isinstance(cfg.get("description", ""), str):
        errs.append("description must be text")
    if not (isinstance(cfg.get("secret_name"), str) and _SECRET.match(cfg["secret_name"])):
        errs.append("secret_name must be a KeyRing secret name")
    protected = declarations.protected(cfg.get("secret_name"))
    if protected:
        errs.append(protected)

    mapping = cfg.get("env_mapping")
    if not isinstance(mapping, dict) or not mapping:
        errs.append("env_mapping must map at least one variable")
    else:
        for var, template in mapping.items():
            if not (isinstance(var, str) and _VAR.match(var)):
                errs.append(f"'{var}' is not a variable name")
            elif cli_bridge.network_name(var) or cli_bridge.points_elsewhere(var):
                # S-02: a proxy, CA-bundle, host or endpoint name is pinned here as a literal, signed with the
                # adapter, and sign-control shows the value. The secret is never a destination.
                if template == "{secret}":
                    errs.append(f"'{var}' decides where a CLI connects, so it is pinned as a literal value, "
                                "never the secret")
            elif cli_bridge.unsafe_env_name(var):
                errs.append(f"'{var}' decides which code runs or where it connects; an adapter "
                            "may not set it")
            elif cli_bridge.loads_code(var):  # S-02: a config file or package index names code to run
                errs.append(f"'{var}' points a CLI at other code to load or run (a config file that names a "
                            "command or a library, or a package index); an adapter may not set it")
            if not isinstance(template, str):
                errs.append(f"'{var}' must map to text")
            elif template != "{secret}" and "{secret" in template:
                errs.append(f"'{var}': only the exact value '{{secret}}' is replaced by the secret")

    # The strict env list (DEC-005): inherited names the CLI needs beyond the bridge's base list.
    # The adapter file is signed (S-02), so a name added by an edit on disk is refused with it.
    inherit = cfg.get("inherit_env")
    if inherit is not None:
        if not (isinstance(inherit, list) and all(isinstance(v, str) and _VAR.match(v) for v in inherit)):
            errs.append("inherit_env must list variable names")
        else:
            errs.extend(p for p in (cli_bridge.inherit_problem(v) for v in inherit) if p)

    commands = cfg.get("allowed_commands")
    if not (isinstance(commands, list) and commands and all(_bare_program(c) for c in commands)):
        errs.append("allowed_commands must list programs by bare name")
        commands = []
    for command in commands:
        if cli_policy.bare(command) in cli_policy.RUNS_ANYTHING:
            errs.append(f"'{command}' runs whatever it is handed, so no adapter may run it; use an "
                        "interpreter with a pinned script instead")
    errs.extend(_subcommand_errors(cfg.get("subcommands"), commands))

    raw_pins = list(cfg.get("argv_prefixes") or [])
    if cfg.get("argv_prefix"):
        raw_pins.append(cfg["argv_prefix"])
    if not isinstance(cfg.get("argv_prefixes", []), list):
        errs.append("argv_prefixes must be a list of [interpreter, script] pairs")
        raw_pins = []
    pins = []
    for pin in raw_pins:
        if (isinstance(pin, list) and len(pin) == 2 and _bare_program(pin[0])
                and isinstance(pin[1], str) and pin[1].strip()):
            pins.append(pin)
        else:
            errs.append(f"pin {pin!r} must be [interpreter by bare name, script]")
    interpreters = [c for c in commands if cli_bridge._is_interpreter(c)]
    if interpreters and not pins:
        errs.append(f"{interpreters} run code named on the command line; list the scripts they "
                    "may run in argv_prefixes")
    for interp, target in pins:
        if cli_bridge._family(interp) == "npx":
            continue  # an npx pin names a package, not a file
        if ".." in re.split(r"[\\/]", target):
            errs.append(f"pinned script '{target}' may not contain '..'")
        elif not cli_bridge._absolute_with_drive(target) and not cfg.get("pin_root_env"):
            errs.append(f"pinned script '{target}' is relative, so the adapter needs pin_root_env")

    root_env = cfg.get("pin_root_env")
    if root_env is not None and not (isinstance(root_env, str) and _VAR.match(root_env)):
        errs.append("pin_root_env must be a variable name")
    if cfg.get("stdin_inject") not in (None, True, False):
        errs.append("stdin_inject must be true, false or null")

    exec_pins = cfg.get("executable_pins")
    if exec_pins is not None:
        if not isinstance(exec_pins, dict):
            errs.append("executable_pins must map a command to its pin")
        else:
            for family, pin in exec_pins.items():
                ok = (isinstance(pin, dict) and isinstance(pin.get("env"), str) and _VAR.match(pin["env"])
                      and isinstance(pin.get("windows_default"), list) and pin["windows_default"]
                      and all(_plain_part(p) for p in pin["windows_default"]))
                companions = pin.get("companions") or {} if isinstance(pin, dict) else {}
                ok = ok and isinstance(companions, dict) and all(
                    isinstance(v, str) and _VAR.match(v) and not cli_bridge.unsafe_env_name(v)
                    and _plain_part(n) for v, n in companions.items())
                if not ok:
                    errs.append(f"executable pin for '{family}' needs env, windows_default (plain "
                                "path parts) and optional companions (variable -> file name)")
    return errs


def _subcommand_errors(table, commands: list) -> list[str]:
    """Why a "subcommands" table is not usable: a program it names must be one of
    allowed_commands and not an interpreter (that runs only its pins), and every path must sit
    under the keyring's ceiling for its program (cli_policy). An adapter narrows, never widens."""
    if table is None:
        return []
    if not isinstance(table, dict) or not table:
        return ["subcommands must map a program to the subcommands it may run"]
    errs = []
    programs = {cli_policy.bare(c) for c in commands}
    for program, paths in table.items():
        if not (_bare_program(program) and cli_policy.bare(program) in programs):
            errs.append(f"subcommands for '{program}': it is not one of allowed_commands")
            continue
        if cli_bridge._is_interpreter(program):
            errs.append(f"subcommands for '{program}': an interpreter runs only its pinned scripts")
            continue
        if not (isinstance(paths, list) and paths and all(isinstance(p, str) for p in paths)):
            errs.append(f"subcommands for '{program}' must be a non-empty list of text")
            continue
        for path in paths:
            problem = cli_policy.path_problem(cli_policy.bare(program), tuple(path.split()))
            if problem:
                errs.append(problem)
    return errs


def _load_user(builtin: set[str], builtin_secrets: dict[str, str] | None = None) -> Registry:
    found = Registry()
    folder = user_adapter_dir()
    if not os.path.isdir(folder):
        return found
    seen: dict[str, str] = {}
    for entry in sorted(os.listdir(folder)):
        path = os.path.join(folder, entry)
        if not os.path.isfile(path):
            continue
        if not entry.endswith(".json"):
            if entry.endswith(".py"):
                found.problems[entry] = "ignored: adapters here are JSON data, never code"
            continue
        try:
            if os.path.getsize(path) > _MAX_FILE_BYTES:
                raise ValueError("too large")
            with open(path, encoding="utf-8-sig") as f:
                cfg = json.load(f)
        except (OSError, ValueError) as e:
            found.problems[entry] = f"could not be read ({type(e).__name__})"
            continue
        try:
            control_signing.verify(path, f"cli_adapters/{entry}")  # S-02: refuse a tampered adapter
        except control_signing.ControlFileRefused as e:
            found.problems[entry] = str(e)
            continue
        errs = validate(cfg)
        service = cfg.get("service") if isinstance(cfg, dict) and isinstance(cfg.get("service"), str) else entry
        if errs:
            found.problems[service] = f"{entry}: " + "; ".join(errs)
            continue
        if service in builtin:
            found.problems[f"{service} ({entry})"] = (f"{entry} reuses the built-in name '{service}' "
                                                      "and is ignored")
            continue
        owner = (builtin_secrets or {}).get(cfg["secret_name"])
        if owner:
            # A second adapter for a built-in's secret would widen what that secret may run.
            found.problems[service] = (f"{entry}: '{cfg['secret_name']}' belongs to the built-in "
                                       f"'{owner}' adapter, and a user adapter cannot widen what "
                                       "it may run")
            continue
        if service in seen:
            # Two files claim one name: neither is used, rather than guess whose pins apply.
            found.adapters.pop(service, None)
            found.problems[service] = f"{seen[service]} and {entry} both define '{service}'; neither is used"
            continue
        seen[service] = entry
        found.adapters[service] = {**cfg, "_origin": path}
    return found


def load() -> Registry:
    """Every usable adapter, built in first, then yours; and why any others are not usable."""
    registry = Registry()
    builtin_secrets: dict[str, str] = {}
    for mod in _BUILTINS:
        try:
            cfg = mod.config()
        except ValueError as e:
            registry.problems[mod.SERVICE] = str(e)
            continue
        errs = validate(cfg)
        if errs:
            registry.problems[mod.SERVICE] = "; ".join(errs)
            continue
        registry.adapters[cfg["service"]] = {**cfg, "_origin": "built-in"}
        builtin_secrets[cfg["secret_name"]] = cfg["service"]
    user = _load_user({mod.SERVICE for mod in _BUILTINS}, builtin_secrets)
    registry.problems.update(user.problems)
    for name, cfg in user.adapters.items():
        if name not in registry.problems:
            registry.adapters[name] = cfg
    return registry


def get_adapter(service: str) -> dict | None:
    return load().adapters.get(service)


def list_services() -> list[dict]:
    return [
        {
            "service": cfg["service"],
            "description": cfg.get("description", ""),
            "allowed_commands": cfg["allowed_commands"],
            "secret_name": cfg["secret_name"],
        }
        for cfg in load().adapters.values()
    ]
