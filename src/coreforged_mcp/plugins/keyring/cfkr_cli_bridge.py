"""CLI bridge: run a command with a KeyRing secret in its environment.

Some tools take a credential from an environment variable or stdin, not from an HTTP
header: twine, gh, the Supabase CLI, a service-account script. The bridge runs such a
command with the secret injected, returns its output with the secret scrubbed, and never
puts the value in the result. It is the one door: every CLI use of a KeyRing secret
passes through here.

How the bridge keeps a command contained:

- A relative pin resolves against the adapter's pin root, an absolute directory the
  operator names in the keyring's launch environment (``pin_root_env``). An installed
  package has no repo root to anchor to, and a caller's working_dir would let the caller
  point the pin at its own copy of the script.
- A pinned script must match its pin both as written and with symlinks resolved, and it
  launches by the pin's absolute path, so neither a look-alike tree nor a symlinked
  directory can hand the interpreter other code to import.
- The child's environment is a strict list: the few inherited names a process needs
  to run on this OS, plus the inherited names the adapter declares in ``inherit_env``, then the
  adapter's own variables. Every other inherited name is dropped. A declaration is signed with
  the adapter, so a name added by an edit on disk is refused with the adapter.
- A timeout kills the command and everything it started, so a grandchild holding the
  output pipes cannot keep the call open past its bound.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import signal
import subprocess
import sys
import urllib.parse

_KEYRING_DIR = os.path.dirname(os.path.abspath(__file__))
if _KEYRING_DIR not in sys.path:
    sys.path.insert(0, _KEYRING_DIR)

import cfkr_cli_policy as cli_policy  # noqa: E402  (which subcommands and flags a program may get)

try:
    from coreforged_mcp.cfmcp_errors import tool_error  # one shape for every failure
except ImportError:  # run without the gateway's package, or beside one that predates it: the sentence alone
    def tool_error(category, message, *, retryable=None, tried=None, partial=None, **detail):
        return {"error": message, **detail}


def _program_name(command) -> str:
    """The program a command runs, by its file name alone: no arguments and no folder."""
    first = str(command[0]) if command else ""
    return first.replace("\\", "/").rsplit("/", 1)[-1] or first

log = logging.getLogger("keyring.cli_bridge")

_IS_WINDOWS = os.name == "nt"
_isabs = os.path.isabs  # a seam, so the Python 3.12 behaviour below can be tested on any version
_realpath = os.path.realpath  # a seam, so a symlinked tree can be tested where links need privilege


# --- The child's environment ---------------------------------------------------------------

# The keyring process may hold other credentials in its environment, and the child is a
# program the caller picked from the adapter's list. Names that look like credentials, and
# the keyring's own configuration, are dropped; the adapter's variables are set afterwards.
# Any name ending in _KEY counts too (SUPABASE_SERVICE_KEY, say): an adapter may not declare one in
# inherit_env, and none passes from the keyring's environment even if declared.
_CREDENTIAL_NAME = re.compile(
    r"TOKEN|SECRET|PASSWORD|PASSWD|PASSPHRASE|API_?KEY|ACCESS_?KEY|PRIVATE_?KEY|CREDENTIAL"
    r"|COOKIE|SESSION_?KEY|AUTH_SOCK|_PW$|_SA_JSON$|_KEY$",
    re.IGNORECASE,
)
_CONFIG_PREFIXES = ("KEYRING_", "COREFORGED_")

# Variables that decide which code a program loads, where it reads its configuration, or
# where it connects. An adapter maps a credential into the child's environment; it may not
# set one of these, or a pinned script could be handed someone else's modules (PYTHONPATH),
# a startup hook (NODE_OPTIONS), a config file (HOME) or a proxy that reads the credential.
_UNSAFE_ENV_NAMES = frozenset({
    "PATH", "PATHEXT", "COMSPEC", "SYSTEMROOT", "WINDIR", "HOME", "USERPROFILE", "APPDATA",
    "LOCALAPPDATA", "PROGRAMDATA", "TEMP", "TMP", "TMPDIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME",
    "BASH_ENV", "ENV", "SHELLOPTS", "PS4", "IFS", "PERL5OPT", "PERL5LIB", "PERLLIB",
    "RUBYOPT", "RUBYLIB", "GEM_HOME", "GEM_PATH", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
    "NO_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE",
    "NODEFAULTCURRENTDIRECTORYINEXEPATH",
})
_UNSAFE_ENV_PREFIXES = ("PYTHON", "NODE_", "NPM_CONFIG_", "LD_", "DYLD_", "GIT_") + _CONFIG_PREFIXES


def unsafe_env_name(name: str) -> bool:
    """True for a variable an adapter may not set (see _UNSAFE_ENV_NAMES)."""
    upper = name.upper()
    return upper in _UNSAFE_ENV_NAMES or upper.startswith(_UNSAFE_ENV_PREFIXES)


# The strict list. Only these inherited names reach the child, plus
# the ones its adapter declares in "inherit_env"; every other name in the keyring's environment is
# dropped. That stops a name the keyring merely happened to inherit (a GH_HOST, an OPENSSL_CONF) from
# reaching a CLI; it does not stop a signed adapter from declaring one, which is what loads_code and
# points_elsewhere below govern. These are the names a process needs to run at all on each OS.
_BASE_ENV_POSIX = frozenset({"PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TMPDIR"})
_BASE_ENV_WINDOWS = frozenset({
    "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "TEMP", "TMP",
    "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "ALLUSERSPROFILE",
    "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "COMMONPROGRAMFILES", "COMMONPROGRAMFILES(X86)",
    "COMMONPROGRAMW6432", "USERNAME", "USERDOMAIN", "COMPUTERNAME", "OS", "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
})


def _env_key(name: str) -> str:
    """How a variable name compares: case-blind on Windows, exact elsewhere."""
    return name.upper() if _IS_WINDOWS else name


def base_env_names() -> frozenset[str]:
    """The inherited names every child gets on this OS, before its adapter's declarations."""
    return _BASE_ENV_WINDOWS if _IS_WINDOWS else _BASE_ENV_POSIX


# Names that say how a CLI reaches the network: a proxy, or the CA bundle that checks it, and their kin. One is
# never taken from the keyring's environment, which an agent can change through the launch config: a declared
# HTTPS_PROXY with REQUESTS_CA_BUNDLE would put a credential through the agent's own proxy and certificate. An
# adapter that needs one pins its value as a literal in env_mapping, signed with the adapter, and sign-control
# shows each pinned value it signs.
NETWORK_ENV_NAMES = frozenset({
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "SOCKS_PROXY", "SOCKS5_PROXY",
    "REQUESTS_CA_BUNDLE", "SSL_CERT_FILE", "SSL_CERT_DIR", "CURL_CA_BUNDLE", "NODE_EXTRA_CA_CERTS",
})


def network_name(name: str) -> bool:
    """True for a proxy or CA-bundle name (either case, as curl reads both)."""
    return isinstance(name, str) and name.upper() in NETWORK_ENV_NAMES


# Names that point a CLI somewhere else come in two kinds:
# - Refused, like a code-loading name, in inherit_env and env_mapping alike: a config file that can name a command
#   or a library to run (KUBECONFIG's exec plugins, AWS_CONFIG_FILE's credential_process, DOCKER_CONFIG's credential
#   helpers, OPENSSL_CONF's engines, GH_CONFIG_DIR's shell aliases), and a package index, registry or mirror
#   (PIP_INDEX_URL, UV_INDEX_URL, PIP_FIND_LINKS, GOPROXY), plus GOFLAGS (-toolexec).
# - Pinned, never inherited: a name that only points a CLI at another host or endpoint (GH_HOST, OPENAI_BASE_URL,
#   HF_ENDPOINT, SUPABASE_URL). Its value from the keyring's environment could be an agent's (the launch config),
#   so an adapter pins it as a literal in env_mapping, and sign-control shows the value it signs.
# A word is matched whole between underscores, so DATABASE_NAME is not BASE. CONFIG matches anywhere (KUBECONFIG),
# and so does a name ending in HOME (CURL_HOME's .curlrc, GNUPGHOME, JAVA_HOME). The base names and the proxy and
# CA names are checked first.
_CODE_WORDS = ("CONF", "INDEX", "REGISTRY", "REGISTRIES", "MIRROR", "FIND_LINKS")
_LOADS_CODE = re.compile(r"(?:^|_)(?:" + "|".join(_CODE_WORDS) + r")(?:_|$)|CONFIG|HOME$|^GOPROXY$|^GOFLAGS$",
                         re.IGNORECASE)
_HOST_WORDS = ("HOST", "HOSTS", "HOSTNAME", "URL", "URLS", "URI", "ENDPOINT", "ENDPOINTS", "SERVER", "SERVERS",
               "ADDR", "ADDRESS", "DOMAIN", "ORIGIN", "BASE", "REPO", "REPOSITORY", "CONTEXT", "CLUSTER", "PROXY")
_POINTS_ELSEWHERE = re.compile(r"(?:^|_)(?:" + "|".join(_HOST_WORDS) + r")(?:_|$)|PROXY$", re.IGNORECASE)


def loads_code(name: str) -> bool:
    """True for a name whose value can make a CLI load or run other code: a config file that can name a command
    or a library, or a package index. Refused in inherit_env and env_mapping alike."""
    return isinstance(name, str) and bool(_LOADS_CODE.search(name))


def points_elsewhere(name: str) -> bool:
    """True for a name that only points a CLI at another host or endpoint: pinned in env_mapping, never inherited."""
    return isinstance(name, str) and not loads_code(name) and bool(_POINTS_ELSEWHERE.search(name))


def inherit_problem(name: str) -> str | None:
    """Why an adapter may not declare ``name`` in inherit_env; None when it may. A base name is
    always allowed (declaring it changes nothing). A credential comes from the KeyRing through
    env_mapping, never from the keyring's own environment. A proxy, CA-bundle, host or endpoint name
    is pinned in env_mapping instead, because the keyring's environment is the launch config's, which
    an agent can edit. Any other name that decides which code runs or where it connects may no more be
    passed through than set (see _UNSAFE_ENV_NAMES)."""
    if _env_key(name) in {_env_key(n) for n in base_env_names()}:
        return None
    if _CREDENTIAL_NAME.search(name):
        return (f"'{name}' looks like a credential; the KeyRing supplies a credential through "
                "env_mapping, never from its own environment")
    if network_name(name) or points_elsewhere(name):
        return (f"'{name}' points a CLI at a host, a proxy or a certificate, and a value from the KeyRing's "
                "environment can be changed by whatever edits its launch config; pin its value in env_mapping, "
                "where it is signed with the adapter")
    if loads_code(name):
        return (f"'{name}' points a CLI at other code to load or run (a config file that names a command or a "
                "library, or a package index); an adapter may not pass it through or set it")
    if unsafe_env_name(name):
        return f"'{name}' decides which code runs or where it connects; an adapter may not pass it through"
    return None


def _inherited_environ(adapter_cfg: dict) -> dict[str, str]:
    """The keyring's environment cut to the strict list: the base names for this OS and the names
    the adapter declares. A credential-like name or the keyring's own configuration never passes,
    even if declared, in case a config reaches here without passing cli_adapters.validate."""
    declared = adapter_cfg.get("inherit_env")
    declared = declared if isinstance(declared, list) else []
    keep = {_env_key(n) for n in base_env_names()}
    keep.update(_env_key(n) for n in declared if isinstance(n, str) and not inherit_problem(n))
    return {k: v for k, v in os.environ.items()
            if _env_key(k) in keep
            and not _CREDENTIAL_NAME.search(k) and not k.upper().startswith(_CONFIG_PREFIXES)}


def _build_env(adapter_cfg: dict, secret: str) -> dict[str, str]:
    """The strict list of inherited names, with the adapter's variables set."""
    env = _inherited_environ(adapter_cfg)
    for var_name, template in adapter_cfg["env_mapping"].items():
        env[var_name] = secret.strip() if template == "{secret}" else template
    return env


# --- Which program runs ---------------------------------------------------------------------

# Launchers that run code named on the command line: a script file, or (npx) a package. The
# secret sits in the child's environment, so whoever picks that code can transform the secret
# and print it past the exact-match scrubber. For these the adapter PINS what may run
# : ``argv_prefixes`` lists [interpreter, script] pairs (npx: [npx, package]).
# An interpreter with no pin is refused outright.
_INTERPRETERS = {"python", "python3", "python2", "node", "npx", "deno", "ruby",
                 "bun", "sh", "bash", "zsh", "pwsh", "powershell", "perl", "php"}
_INLINE_FLAGS = {"-c", "-m", "-e", "-", "--eval", "--command"}
_FAMILY = {"python3": "python", "python2": "python"}

# Flags that change only I/O, bytecode or environment handling (never which code runs) and
# so may precede the pinned script; `-X utf8` keeps `python -X utf8 cloud.py` working.
# Everything else is refused: -O strips asserts, -i opens a REPL on stdin after the script,
# -W/-X <other> are not needed, and npx -p swaps the package.
_SAFE_FLAGS = {
    "python": {"-u", "-B", "-E", "-s", "-I", "-q", "-Xutf8", "-Xutf8=1"},
    "npx": {"-y", "--yes", "-q", "--quiet"},
}
_SAFE_FLAG_VALUES = {"python": {"-X": {"utf8", "utf8=1"}}}


def _normalize_exec(name: str) -> tuple[str, str]:
    """(bare lower-case program name, the Windows suffix it carried, if any)."""
    base = os.path.basename(name).lower()
    for suffix in (".exe", ".cmd", ".bat"):
        if base.endswith(suffix):
            return base[: -len(suffix)], suffix
    return base, ""


def _family(name: str) -> str:
    base, _ = _normalize_exec(name)
    return _FAMILY.get(base, base)


def _is_interpreter(name: str) -> bool:
    return _normalize_exec(name)[0] in _INTERPRETERS


def _absolute_with_drive(path: str) -> bool:
    # A root-relative path ("\nodejs") counts as absolute on Python 3.12, so on Windows the
    # drive is required as well.
    return _isabs(path) and not (os.name == "nt" and not os.path.splitdrive(path)[0])


def _pins(adapter_cfg: dict) -> list[tuple[str, str]]:
    """The adapter's [interpreter, script-or-package] pins; ``argv_prefix`` is the
    single-pin spelling."""
    pins = list(adapter_cfg.get("argv_prefixes") or [])
    if adapter_cfg.get("argv_prefix"):
        pins.append(adapter_cfg["argv_prefix"])
    return [(p[0], p[1]) for p in pins if isinstance(p, (list, tuple)) and len(p) == 2]


def _pin_root(adapter_cfg: dict) -> tuple[str | None, str | None]:
    """(the directory a relative pin resolves against, error).

    It is the path the operator puts in the keyring's launch environment under the
    adapter's ``pin_root_env``. It is never the caller's working_dir.
    """
    var = adapter_cfg.get("pin_root_env")
    if not var:
        return None, None
    root = os.environ.get(var, "").strip().strip('"')
    if not root:
        return None, (f"the '{adapter_cfg.get('service', '?')}' adapter pins its scripts relative "
                      f"to {var}, which is not set in the keyring's launch environment")
    if not _absolute_with_drive(root):
        return None, f"{var} ('{root}') must be an absolute path with a drive"
    return os.path.abspath(root), None


def _pin_target(target: str, root: str | None) -> str | None:
    """A pinned script as an absolute path: as written when absolute, else under the root."""
    if _absolute_with_drive(target):
        return os.path.abspath(target)
    if root is None:
        return None
    return os.path.abspath(os.path.join(root, target))


def _same_file(raw: str, pinned: str) -> bool:
    """The path as written and the path with symlinks resolved must both match the pin.

    As written (``..`` folded, nothing resolved): on Windows the interpreter imports from
    the script's directory as spelled, so a symlink to the real script from another
    directory would import that directory's modules. Resolved, from the raw spelling: a
    working_dir like ``link/../repo`` reads as the pin but lands wherever ``link`` points.
    """
    return (os.path.normcase(os.path.abspath(raw)) == os.path.normcase(pinned)
            and os.path.normcase(_realpath(raw)) == os.path.normcase(_realpath(pinned)))


def _is_server_python(exe: str) -> bool:
    try:
        return (os.path.normcase(os.path.realpath(exe))
                == os.path.normcase(os.path.realpath(sys.executable)))
    except (OSError, ValueError):
        return False


def _script_index(family: str, rest: list[str]) -> tuple[int | None, str | None]:
    """Skip the fixed safe flags; return (the index of the script or package in rest, error)."""
    safe = _SAFE_FLAGS.get(family, set())
    with_value = _SAFE_FLAG_VALUES.get(family, {})
    i = 0
    while i < len(rest):
        tok = rest[i]
        if tok in _INLINE_FLAGS:
            return None, f"'{tok}' is refused; run a pinned script, not inline code or a stdin script"
        if not tok.startswith("-"):
            return i, None
        if tok in safe:
            i += 1
            continue
        if tok in with_value and i + 1 < len(rest) and rest[i + 1] in with_value[tok]:
            i += 2
            continue
        return None, f"flag '{tok}' is not allowed before the pinned script"
    return None, "needs a pinned script to run, not an interactive session"


def _check_pinned(executable: str, suffix: str, command: list[str], adapter_cfg: dict,
                  working_dir: str | None) -> tuple[str | None, int | None, str | None]:
    """(error, index of the pinned script or package in command, the pinned path to launch)."""
    service = adapter_cfg.get("service", "?")
    exe = command[0]
    # The interpreter is part of the pin: a bare name resolved on the server's PATH (or the
    # server's own Python), never a caller-chosen path, and never a .cmd/.bat shim, which
    # runs through cmd.exe with the caller's arguments.
    if os.path.basename(exe) != exe and not _is_server_python(exe):
        return f"'{exe}': run the interpreter by name, not by path", None, None
    family = _FAMILY.get(executable, executable)
    if suffix in (".cmd", ".bat") and family not in _NODE_SCRIPTS:
        return f"'{exe}' is a script shim, which would run through cmd.exe", None, None
    pins = [(i, t) for i, t in _pins(adapter_cfg) if _family(i) == family]
    if not pins:
        return (f"'{executable}' runs code named on the command line and the '{service}' "
                "adapter pins no script for it, so it is refused"), None, None
    index, err = _script_index(family, command[1:])
    if err:
        return f"'{executable}' for '{service}': {err}", None, None
    index += 1
    token = command[index]
    if family == "npx":
        if any(token == target for _, target in pins):
            return None, index, None
        return f"npx package '{token}' is not pinned for '{service}'", None, None
    if ".." in re.split(r"[\\/]", token):
        return f"'{token}': name a pinned script without '..'", None, None
    root, root_err = _pin_root(adapter_cfg)
    targets = [p for p in (_pin_target(t, root) for _, t in pins) if p]
    raw = os.path.join(working_dir or os.getcwd(), token)
    for target in targets:
        if _same_file(raw, target):
            if not os.path.isfile(target):
                return f"the pinned script '{target}' does not exist", None, None
            return None, index, target
    # A relative pin with no root can never match; say why rather than "not pinned".
    return root_err or f"'{token}' is not a pinned script for '{service}'", None, None


def _check_command_allowed(command: list[str], adapter_cfg: dict,
                           working_dir: str | None = None) -> str | None:
    """Return an error message if the command is not permitted for this adapter.

    ``working_dir`` is where the command will run; a relative script resolves against it
    (else the current directory) before it is compared with the pins.
    """
    if not command:
        return "Empty command"

    executable, suffix = _normalize_exec(command[0])
    allowed = [_normalize_exec(c)[0] for c in adapter_cfg["allowed_commands"]]
    if executable not in allowed:
        return (
            f"Command '{executable}' not in allowed list for "
            f"service '{adapter_cfg['service']}': {adapter_cfg['allowed_commands']}"
        )
    if executable in _INTERPRETERS:
        return _check_pinned(executable, suffix, command, adapter_cfg, working_dir)[0]
    # A program takes the caller's arguments, so its subcommands and flags are bounded too:
    # by the keyring's own policy for it, and by what its adapter declares.
    return (_check_binary(executable, suffix, command)
            or cli_policy.check(executable, command[1:], adapter_cfg))


def _check_binary(executable: str, suffix: str, command: list[str]) -> str | None:
    """A binary runs by bare name, and never as a .cmd/.bat shim.

    A path would let a caller pick any program with the right file name, and a shim runs
    through cmd.exe, which re-parses the caller's arguments while the secret sits in the
    environment (`supabase.cmd … & calc`). npm is the exception: on Windows its launch goes
    through node.exe instead, as npx's does.
    """
    exe = command[0]
    if "/" in exe or "\\" in exe or os.path.splitdrive(exe)[0]:
        return f"'{exe}': run the command by name, not by path"
    if suffix in (".cmd", ".bat") and executable not in _NODE_SCRIPTS:
        return f"'{exe}' is a script shim, which would run through cmd.exe"
    return None


# Windows can't launch npx by bare name without a shell: subprocess (shell=False) adds only
# .exe, and npx is npx.cmd, a shim that runs through cmd.exe and re-parses the caller's
# arguments while the secret sits in the environment. So on Windows every npx spelling, once
# the pin check has passed, launches as one pinned Node install's node.exe running npm's
# npx-cli.js. The install is KEYRING_NODE_DIR when the operator sets it in the keyring's
# launch environment, else %ProgramFiles%\nodejs. PATH is never searched: a user-writable
# entry ahead of Program Files could otherwise stand in. npm (npm.cmd on Windows) launches
# the same way, as node.exe running npm-cli.js.
#
# An adapter can also pin a command to one binary (`executable_pins`): the command then
# launches from that absolute path, never from a PATH lookup.
_NODE_SCRIPTS = {
    "npx": os.path.join("node_modules", "npm", "bin", "npx-cli.js"),
    "npm": os.path.join("node_modules", "npm", "bin", "npm-cli.js"),
}


def _node_dir() -> tuple[str | None, str | None]:
    """The pinned Node install directory, or an error."""
    configured = os.environ.get("KEYRING_NODE_DIR", "").strip().strip('"')
    base = configured or os.path.join(os.environ.get("ProgramFiles") or r"C:\Program Files", "nodejs")
    if not _absolute_with_drive(base):
        return None, f"the Node directory '{base}' must be an absolute path with a drive"
    return os.path.abspath(base), None


def _exec_pin(family: str, adapter_cfg: dict | None) -> dict:
    return ((adapter_cfg or {}).get("executable_pins") or {}).get(family) or {}


def _pinned_executable(family: str, adapter_cfg: dict | None) -> tuple[str | None, str | None]:
    """(the pinned binary's path, error) when the adapter pins this command, else (None, None).

    A pin names the environment variable an operator can set in the keyring's launch
    environment, and a default under %ProgramFiles% for Windows. Elsewhere an unset pin
    leaves the bare name to the OS.
    """
    pin = _exec_pin(family, adapter_cfg)
    if not pin:
        return None, None
    configured = os.environ.get(pin["env"], "").strip().strip('"')
    if not configured:
        if not _IS_WINDOWS:
            return None, None
        configured = os.path.join(os.environ.get("ProgramFiles") or r"C:\Program Files",
                                  *pin["windows_default"])
    if not _absolute_with_drive(configured):
        return None, f"the pinned {family} '{configured}' must be an absolute path with a drive"
    path = os.path.abspath(configured)
    if _IS_WINDOWS and not path.lower().endswith(".exe"):
        return None, f"the pinned {family} '{path}' is not an .exe"
    if not os.path.isfile(path):
        return None, (f"the pinned {family} is not at '{path}'; install it there or set "
                      f"{pin['env']} in the keyring's launch environment")
    return path, None


def _companion_env(family: str, adapter_cfg: dict | None, exe: str | None) -> dict[str, str]:
    """Variables that name, beside a pinned binary, the companions it hands work to.

    ``exe`` is the pinned binary that launches, or None when the command runs by name. The
    Supabase CLI (2.x) hands some commands to a supabase-go engine it finds through
    $SUPABASE_GO_BINARY, so naming the engine beside the pin means it never searches.
    """
    pin = _exec_pin(family, adapter_cfg)
    if not exe:
        return {}
    ext = ".exe" if _IS_WINDOWS else ""
    return {var: os.path.join(os.path.dirname(exe), name + ext)
            for var, name in (pin.get("companions") or {}).items()}


def _launch_argv(command: list[str], adapter_cfg: dict | None = None, working_dir: str | None = None
                 ) -> tuple[list[str] | None, str | None, str | None]:
    """(argv to launch, the binary or Node directory that launches it or None, error)
    for a command that already passed the pin check. A pinned script is launched by the
    pin's absolute path."""
    executable, suffix = _normalize_exec(command[0])
    argv = list(command)
    if executable in _INTERPRETERS:
        err, index, target = _check_pinned(executable, suffix, command, adapter_cfg or {}, working_dir)
        if err:
            return None, None, err
        if target:
            argv[index] = target
    exe, err = _pinned_executable(executable, adapter_cfg)
    if err:
        return None, None, err
    if exe:
        return [exe, *argv[1:]], exe, None
    if not (_IS_WINDOWS and executable in _NODE_SCRIPTS):
        return argv, None, None
    node_dir, err = _node_dir()
    if err:
        return None, None, err
    node = os.path.join(node_dir, "node.exe")
    script = os.path.join(node_dir, _NODE_SCRIPTS[executable])
    if not (os.path.isfile(node) and os.path.isfile(script)):
        return None, None, (f"{executable} needs node.exe and npm's {os.path.basename(script)} in the "
                            f"Node directory '{node_dir}'; set KEYRING_NODE_DIR to use another install")
    return [node, script, *argv[1:]], node_dir, None


def _windows_env_pins(env: dict[str, str]) -> dict[str, str]:
    """On Windows, keep cmd.exe and npm from being steered by the working directory or a
    project .npmrc: cmd.exe stops searching the current directory, npm's script shell is the
    real cmd.exe, and a project .npmrc can't add node-options (npm ranks environment config
    above project config)."""
    if _IS_WINDOWS:
        system_root = os.environ.get("SystemRoot") or r"C:\Windows"
        env["NoDefaultCurrentDirectoryInExePath"] = "1"
        env["npm_config_script_shell"] = os.path.join(system_root, "System32", "cmd.exe")
        env["npm_config_node_options"] = ""
    return env


# --- What comes back ------------------------------------------------------------------------

_REDACTED = "***REDACTED***"
_SENSITIVE_FIELD = re.compile(
    r"(^|_)(private_key|private_key_id|client_secret|refresh_token|access_token|password|secret|token)$",
    re.IGNORECASE)


def _lines_worth_scrubbing(text: str) -> list[str]:
    # A PEM body line is 64 characters; a tool that prints part of a key prints whole lines.
    return [ln.strip() for ln in text.splitlines() if len(ln.strip()) >= 16]


def _secret_needles(secret: str) -> list[str]:
    """What to scrub from output, longest first: the secret, its JSON-escaped form, and for
    a JSON or PEM secret the fragments a tool might print on their own."""
    value = secret.strip()
    needles: set[str] = set()
    if len(value) > 8:
        needles.update({value, json.dumps(value)[1:-1]})
    needles.update(_lines_worth_scrubbing(value) if "-----BEGIN" in value else [])
    try:
        data = json.loads(value)
    except ValueError:
        data = None
    fields: set[str] = set()  # a sensitive field is cut at any length: a short one is usually a password
    if isinstance(data, dict):
        for key, field in data.items():
            if isinstance(key, str) and isinstance(field, str) and _SENSITIVE_FIELD.search(key):
                if field:
                    fields.update({field, json.dumps(field)[1:-1]})
                needles.update(_lines_worth_scrubbing(field))
    return sorted({n for n in needles if len(n) > 8} | {n for n in fields if n}, key=len, reverse=True)


def _whole_forms(value: str) -> set[str]:
    """The secret ``value`` whole, as a program might print it: raw, JSON-escaped, URL-encoded and base64 (standard and
    URL-safe, padded or not). Cut at any length."""
    value = value.strip()
    if not value:
        return set()
    forms = {value, json.dumps(value)[1:-1], urllib.parse.quote(value, safe=""), urllib.parse.quote_plus(value)}
    for encode in (base64.b64encode, base64.urlsafe_b64encode):
        form = encode(value.encode("utf-8")).decode("ascii")
        forms.update((form, form.rstrip("=")))
    return {form for form in forms if form}


# A run of base64 long enough to hold a short secret with its prefix ("Basic " + user:password, "Bearer " + token).
_BASE64_RUN = re.compile(r"[A-Za-z0-9+/_-]{8,}={0,2}")
_DECODED_FLOOR = 4  # a decoded run is checked for needles of at least this many characters


def _cut_encoded(text: str, needles) -> str:
    """``text`` with every base64 run cut whose decoded bytes hold one of ``needles``. That catches a short secret
    encoded after a prefix, whose own base64 fragments are too short to scrub as text."""
    wanted = [n.encode("utf-8") for n in needles if isinstance(n, str) and len(n) >= _DECODED_FLOOR]
    # UTF-16LE too: PowerShell's -EncodedCommand is base64 of UTF-16LE text, which can carry the secret.
    wanted += [n.encode("utf-16-le") for n in needles if isinstance(n, str) and len(n) >= _DECODED_FLOOR]
    if not wanted:
        return text

    def cut(match):
        run = match.group(0)
        standard = run.replace("-", "+").replace("_", "/").rstrip("=")
        for start in range(4):
            body = standard[start:]
            try:
                decoded = base64.b64decode(body + "=" * (-len(body) % 4))
            except ValueError:
                continue
            if any(n in decoded for n in wanted):
                return _REDACTED
        return run

    return _BASE64_RUN.sub(cut, text)


def _b64_embedded_forms(raw: bytes) -> set[str]:
    """Every base64 run that would reveal ``raw``: the whole value (standard and URL-safe, padded
    or not), and the interior fragment for each of the three byte alignments. A value encoded
    mid-stream — "Bearer " + token, encoded together — starts at a byte offset that shifts its
    encoding, so the whole-value form never appears; the fragment for that alignment still does.
    The leading chars the prefix bytes touch and the trailing chars the following bytes touch are
    dropped, leaving a run that is the value's alone."""
    forms: set[str] = set()
    for encode in (base64.b64encode, base64.urlsafe_b64encode):
        whole = encode(raw).decode("ascii")
        forms.update((whole, whole.rstrip("=")))
        for pre in range(3):
            blob = encode(b"\x00" * pre + raw).decode("ascii").rstrip("=")
            lead = -(-pre * 8 // 6)                 # ceil(pre*8/6): chars the prefix bytes touch
            last = (pre * 8 + len(raw) * 8) // 6     # last char no following byte contaminates
            forms.add(blob[lead:last])
    return {form for form in forms if len(form) > 8}


def _route_needles(*values) -> list[str]:
    """What the HTTP routes scrub a result of: each value as _secret_needles finds it in output,
    URL-encoded, and base64-encoded — whole, and at each byte alignment so a value encoded after a
    prefix is caught too (_b64_embedded_forms) — and as a service's JSON may echo it, longest first."""
    needles: set[str] = set()
    for value in values:
        if isinstance(value, str) and value:
            needles.update(_whole_forms(value))
            needles.update(_secret_needles(value))
            needles.update(form for form in (urllib.parse.quote(value, safe=""),
                                             urllib.parse.quote_plus(value)) if len(form) > 8)
            needles.update(_b64_embedded_forms(value.encode("utf-8")))
            # As a service's JSON may echo it: as JavaScript writes it ('"' and '\' escaped, the rest as it is), as
            # Go does ("<", ">", "&" and the line separators escaped too), as ASCII JSON, and each with PHP's "/" as
            # "\/", on every slash or on the first alone.
            plain_json = json.dumps(value, ensure_ascii=False)[1:-1]
            go = (plain_json.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
                  .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))
            ascii_json = json.dumps(value)[1:-1]
            forms = {form for base in (value, plain_json, go, ascii_json)
                     for form in (base, base.replace("/", "\\/"), base.replace("/", "\\/", 1))}
            needles.update(form for form in forms if form != value and len(form) > 8)
    return sorted(needles, key=len, reverse=True)


def _run_cli_needles(secret: str) -> list[str]:
    """What run_cli scrubs a program's output of, longest first: every form the HTTP routes scrub
    (_route_needles), and the secret's whole forms at any length (raw, JSON-escaped, URL-encoded and
    base64), so a short secret is scrubbed too. Only base64's interior fragments keep the floor of 9
    characters, below which they would match ordinary text."""
    needles = set(_route_needles(secret))
    value = secret.strip() if isinstance(secret, str) else ""
    if value:
        whole = {value, json.dumps(value)[1:-1], urllib.parse.quote(value, safe=""), urllib.parse.quote_plus(value)}
        for encode in (base64.b64encode, base64.urlsafe_b64encode):
            form = encode(value.encode("utf-8")).decode("ascii")
            whole.update((form, form.rstrip("=")))
        needles.update(form for form in whole if form)
    return sorted(needles, key=len, reverse=True)


def _scrub(text: str, needles: list[str]) -> str:
    """``text`` with every needle cut, then every base64 run whose decoded bytes hold one (_cut_encoded)."""
    for needle in needles:
        text = text.replace(needle, _REDACTED)
    text = _cut_encoded(text, needles)
    return text


_WALK_MEMORY = 50_000  # texts one walk remembers: all of a page of repeated values, and a bound on a page of all-different ones


class _Scrubber:
    """_scrub(text, needles) for one needle list over many texts, as a walk over a response needs it. It returns what _scrub returns, text for text, and spends less on each: the needles' bytes are worked out
    once and not for every text; a text shorter than every needle isn't searched for them, and one shorter than a base64 run (8 characters) isn't searched for a run; a run too short to decode to as many
    bytes as the shortest needle isn't decoded; and a text already scrubbed in this walk isn't scrubbed again. A walk makes its own, so nothing is carried from one response to the next. Needles that
    aren't all non-empty text, which _scrub reads its own way, go through _scrub itself. tests/test_keyring_walk_cost.py runs this and the earlier walk side by side and pins the output equal."""

    def __init__(self, needles):
        self._needles = list(needles)
        self._plain = all(isinstance(n, str) and n for n in self._needles)
        self._shortest = min((len(n) for n in self._needles), default=0) if self._plain else 0
        wanted = [n.encode("utf-8") for n in self._needles if self._plain and len(n) >= _DECODED_FLOOR]
        wanted += [n.encode("utf-16-le") for n in self._needles if self._plain and len(n) >= _DECODED_FLOOR]
        self._wanted = sorted(set(wanted), key=len)  # shortest first: a longer needle can't be in a run that decodes to fewer bytes
        self._smallest = len(self._wanted[0]) if self._wanted else 0
        self._seen: dict[str, str] = {}

    def __call__(self, text: str) -> str:
        if not self._plain:
            return _scrub(text, self._needles)
        if type(text) is not str:
            return self._scrub_one(text)
        done = self._seen.get(text)
        if done is None:
            done = self._scrub_one(text)
            if len(self._seen) < _WALK_MEMORY:
                self._seen[text] = done
        return done

    def _scrub_one(self, text: str) -> str:
        if self._needles and len(text) >= self._shortest:
            for needle in self._needles:
                text = text.replace(needle, _REDACTED)
        if self._wanted and len(text) >= 8:
            text = _BASE64_RUN.sub(self._cut, text)
        return text

    def _cut(self, match) -> str:
        run = match.group(0)
        standard = run.replace("-", "+").replace("_", "/").rstrip("=")
        if (3 * len(standard)) // 4 < self._smallest:  # no alignment of this run decodes to as many bytes as the shortest needle
            return run
        for start in range(4):
            body = standard[start:]
            try:
                decoded = base64.b64decode(body + "=" * (-len(body) % 4))
            except ValueError:
                continue
            for wanted in self._wanted:
                if len(wanted) > len(decoded):
                    break
                if wanted in decoded:
                    return _REDACTED
        return run


def _redact_command(command: list[str]) -> list[str]:
    """Redact file paths from command for ledger logging."""
    redacted = [command[0]] if command else []
    for arg in command[1:]:
        if os.sep in arg or "/" in arg:
            redacted.append("<path>")
        else:
            redacted.append(arg)
    return redacted


# --- Running it -----------------------------------------------------------------------------

def _kill_tree(proc: subprocess.Popen) -> None:
    """End the command and everything it started. kill() alone ends only the child, and a
    grandchild holding the output pipes would keep the call open."""
    if _IS_WINDOWS:
        if proc.poll() is None:
            # Popen holds the process handle, so the pid cannot have been reused.
            taskkill = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32", "taskkill.exe")
            try:
                subprocess.run([taskkill, "/F", "/T", "/PID", str(proc.pid)], shell=False,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
            except (OSError, subprocess.SubprocessError):
                pass
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)  # the child leads its own session
        except OSError:
            pass
    try:
        proc.kill()
    except OSError:
        pass


def _run_bounded(argv: list[str], env: dict[str, str], cwd: str, timeout: int,
                 stdin_bytes: bytes | None) -> tuple[int, bytes, bytes, bool]:
    """(exit code, stdout, stderr, timed out). Never waits much past ``timeout``."""
    extra = {} if _IS_WINDOWS else {"start_new_session": True}
    proc = subprocess.Popen(
        argv, env=env, cwd=cwd, shell=False,
        stdin=subprocess.PIPE if stdin_bytes else subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, **extra,
    )
    try:
        out, err = proc.communicate(input=stdin_bytes, timeout=timeout)
        return proc.returncode, out or b"", err or b"", False
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        try:
            out, err = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            # Something the kill could not reach still holds the pipes; stop waiting for it.
            out, err = b"", b""
        return -1, out or b"", err or b"", True


def run_cli(
    adapter_cfg: dict,
    secret: str,
    command: list[str],
    working_dir: str = ".",
    timeout: int = 120,
    stdin_data: str | None = None,
) -> dict:
    """Run a CLI command with the secret injected into its environment.

    Returns a dict with exit_code, stdout, stderr (secret stripped from output).
    """
    err = _check_command_allowed(command, adapter_cfg, working_dir)
    if err:
        return tool_error("business", err, exit_code=-1)
    argv, launcher, err = _launch_argv(command, adapter_cfg, working_dir)
    if err:
        return tool_error("business", err, exit_code=-1, program=_program_name(command))
    if not os.path.isdir(working_dir):
        return tool_error("validation", f"working_dir '{working_dir}' is not a directory", exit_code=-1, program=_program_name(command))
    # The report names the command the caller ran; when a pinned binary or a Node install
    # launched it, the report names that too, so a swap can't go unseen.
    shown = {"launcher": launcher} if launcher else {}

    env = _windows_env_pins(_build_env(adapter_cfg, secret))
    # For a pinned command, `launcher` is the pinned binary (the Node route never serves one).
    env.update(_companion_env(_normalize_exec(command[0])[0], adapter_cfg, launcher))

    stdin_bytes = None
    if adapter_cfg.get("stdin_inject") and stdin_data is None:
        stdin_bytes = secret.strip().encode("utf-8")
    elif stdin_data is not None:
        stdin_bytes = stdin_data.encode("utf-8")

    try:
        code, out, errb, timed_out = _run_bounded(argv, env, working_dir, timeout, stdin_bytes)
    except FileNotFoundError:
        return tool_error("validation", f"Command not found: {command[0]}", exit_code=-1, program=_program_name(command), **shown)
    except OSError as e:
        return tool_error("internal", f"Failed to run command ({type(e).__name__})", exit_code=-1, program=_program_name(command), **shown)

    # Scrub before truncating, so a cut can't leave part of the secret unmatched.
    needles = _run_cli_needles(secret)
    stdout = _scrub(out.decode("utf-8", errors="replace"), needles)
    stderr = _scrub(errb.decode("utf-8", errors="replace"), needles)
    stdout = stdout[-4000:] if len(stdout) > 4000 else stdout
    stderr = stderr[-2000:] if len(stderr) > 2000 else stderr

    if timed_out:
        return tool_error(
            "transient", f"Command timed out after {timeout}s; it and the processes it started were killed",
            retryable=False, exit_code=-1, timed_out=True, partial={"stdout": stdout, "stderr": stderr},
            program=_program_name(command), **shown,
        )
    return {
        "exit_code": code,
        "stdout": stdout,
        "stderr": stderr,
        "command": _redact_command(command),
        "success": code == 0,
        **shown,
    }
