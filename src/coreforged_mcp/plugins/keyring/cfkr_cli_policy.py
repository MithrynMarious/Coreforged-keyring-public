"""What the keyring knows about the programs a CLI adapter may run (KEYRING-220 S-67).

A program run by bare name takes the caller's arguments, and some arguments decide where the
credential goes (a registry, a repository URL, a host) or which code runs while it sits in
the environment (npm exec, a package's lifecycle scripts, a gh alias or extension, a signing
program). An adapter lists the programs it may run. This module decides which subcommands
and flags may ever reach them, whatever an adapter declares:

- A program whose job is to run another program, or code it is handed (env, xargs, cmd, a
  build tool, a package manager without a policy here), is refused in every adapter. An
  interpreter is not on that list: the bridge runs only the scripts its adapter pins.
- A program with a policy here (twine, gh, npm) has a ceiling, the subcommands it may ever
  run. An adapter's "subcommands" can narrow the ceiling and never widen it. Flags that send
  the credential elsewhere or run other code are refused, and so are abbreviations of them
  where the program's parser expands abbreviations. npm runs package code as readily as an
  interpreter runs a script, so it gets only the subcommands that run no package code, an
  allowlist of flags, and `npm publish` must carry --ignore-scripts.
- Any other program runs only the subcommands its adapter declares; with none declared it
  runs bare, with no arguments. Flags with redirect or exec names are refused for it too.
- The subcommand comes first, before any flag, so a flag's value can never be read as the
  subcommand by one parser and not by another. A refused subcommand pair (gh pr checkout) is
  matched against every later word, wherever flags put it. A bare `--`, which hands what
  follows to another program, is refused for every program.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

WORD = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
MAX_PATH_WORDS = 4
_PLAIN_FLAG = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_URL_LIKE = re.compile(r"^(?:[A-Za-z][A-Za-z0-9+.-]*://|//)")
_FALSE_WORDS = {"false", "0", "no", "off"}

# Programs that run whatever they are handed. No subcommand list makes them safe, so no
# adapter may name them; a pinned script is the way to use them with a credential.
RUNS_ANYTHING = frozenset({
    # launchers and shells that are not interpreters with pins
    "cmd", "command", "env", "xargs", "nohup", "timeout", "start", "sudo", "su", "doas", "runas",
    "wsl", "busybox", "script", "expect", "osascript", "cscript", "wscript", "mshta", "rundll32",
    "regsvr32", "msiexec", "schtasks", "at", "crontab", "watch", "parallel", "find", "forfiles",
    # languages and runtimes that are not listed as interpreters
    "awk", "gawk", "mawk", "nawk", "sed", "java", "javaw", "dotnet", "mono", "lua", "tclsh",
    "wish", "rscript", "julia", "erl", "elixir", "scala", "kotlin", "groovy", "swift", "ts-node",
    "tsx",
    # build tools and package managers that run a project's code
    "make", "nmake", "cmake", "ninja", "gradle", "mvn", "ant", "pip", "pip3", "pipx", "uv", "uvx",
    "poetry", "pdm", "hatch", "conda", "cargo", "go", "yarn", "pnpm", "corepack", "bundle", "gem",
    "composer",
    # tools whose options run commands or put the environment into a request
    "git", "ssh", "scp", "sftp", "rsync", "curl", "wget", "docker", "podman", "kubectl", "helm",
    "terraform",
})

# Flag names (dashes stripped, lower case, '_' read as '-', a leading 'no-' dropped) that send
# a credential somewhere else, change what the program trusts, or run other code. Refused for
# every program, whether or not the keyring has a policy for it.
REDIRECT_OR_EXEC = frozenset({
    "registry", "repository", "repository-url", "index-url", "extra-index-url", "url", "base-url",
    "api-url", "endpoint", "endpoint-url", "server", "server-url", "host", "hostname", "proxy",
    "http-proxy", "https-proxy", "socks-proxy", "all-proxy", "noproxy",
    "config", "config-file", "configfile", "userconfig", "globalconfig", "cafile", "ca-file", "ca",
    "cacert", "ca-cert", "ca-bundle", "cert", "client-cert", "strict-ssl", "insecure", "tls-verify",
    "exec", "exec-path", "upload-pack", "receive-pack", "shell", "script-shell", "node-options",
    "editor", "pager", "browser", "viewer", "sign-with", "command", "cmd", "eval", "require",
    "import", "plugin", "plugins", "hook", "hooks", "preload", "loader",
})

# For a program the keyring has no policy for, a flag is also refused when any dash-separated
# word of its name is one of these: --registry-url, --api-host, --config-dir, --exec-cmd.
REDIRECT_OR_EXEC_WORDS = frozenset({
    "registry", "repository", "url", "uri", "host", "hostname", "endpoint", "server", "proxy",
    "config", "cafile", "ca", "cert", "insecure", "exec", "shell", "cmd", "command", "script",
    "hook", "plugin", "editor", "pager", "browser",
})


@dataclass(frozen=True)
class Policy:
    ceiling: frozenset  # the subcommands (first word) this program may ever run
    refused_paths: tuple = ()  # word pairs refused wherever flags put the second word
    refused_flags: frozenset = frozenset()  # this program's own redirect or exec flags
    allowed_flags: frozenset | None = None  # when set, the only long flags allowed
    allowed_short: frozenset = frozenset()  # with allowed_flags: the only short flags allowed
    abbreviates: bool = False  # the parser expands a unique prefix of a long flag
    short: dict = field(default_factory=dict)  # short letter -> long name, for refusals
    required: dict = field(default_factory=dict)  # subcommand -> flags that must be on
    extra: Callable[[list], str | None] | None = None  # program-specific checks


def _gh_extra(args: list) -> str | None:
    """gh: a --repo naming a host, and an absolute URL handed to gh api, both pick where the
    token goes."""
    for i, tok in enumerate(args):
        value = None
        if tok in ("-R", "--repo"):
            value = args[i + 1] if i + 1 < len(args) else ""
        elif tok.startswith("--repo="):
            value = tok.split("=", 1)[1]
        elif tok.startswith("-R") and len(tok) > 2:
            value = tok[2:].lstrip("=")
        if value is not None and ("://" in value or value.count("/") >= 2):
            return "gh's --repo may name OWNER/REPO only, never a host"
    if args and args[0] == "api":
        if any(_URL_LIKE.match(tok) for tok in args[1:] if not tok.startswith("-")):
            return "gh api takes an API path, never an absolute URL"
    return None


TWINE = Policy(
    ceiling=frozenset({"upload", "check"}),
    refused_flags=frozenset({"repository", "repository-url", "config-file", "cert", "client-cert",
                             "sign", "sign-with", "identity"}),
    abbreviates=True,  # argparse expands a unique prefix: --repository-u is --repository-url
    short={"r": "repository", "s": "sign", "i": "identity"},
)

GH = Policy(
    # gh's own command groups. An alias or an extension is any other word, and runs code.
    ceiling=frozenset({"api", "attestation", "cache", "gist", "gpg-key", "issue", "label", "org",
                       "pr", "project", "release", "repo", "ruleset", "run", "search", "secret",
                       "ssh-key", "status", "variable", "workflow"}),
    # These run git in the caller's working tree, whose config and hooks can run commands.
    refused_paths=(("pr", "checkout"), ("pr", "create"), ("pr", "merge"), ("repo", "sync"),
                   ("issue", "develop")),
    extra=_gh_extra,  # --hostname is refused for every program (REDIRECT_OR_EXEC)
)

NPM = Policy(
    # Only subcommands that run no package code. exec, run, install, ci, test, start, rebuild,
    # init, update, version, pack and the rest run scripts or packages with the token at hand.
    ceiling=frozenset({"access", "audit", "deprecate", "dist-tag", "dist-tags", "org", "outdated",
                       "owner", "author", "ping", "publish", "search", "find", "s", "se", "star",
                       "stars", "unstar", "team", "token", "unpublish", "view", "v", "info",
                       "show", "whoami"}),
    refused_paths=(("audit", "fix"), ("token", "create")),
    allowed_flags=frozenset({"access", "auth-type", "audit-level", "color", "dry-run", "help",
                             "ignore-scripts", "include-workspace-root", "json", "long", "loglevel",
                             "otp", "parseable", "provenance", "quiet", "silent", "tag", "usage",
                             "verbose", "version", "workspace", "workspaces"}),
    allowed_short=frozenset({"-s", "-q", "-l", "-p", "-w", "-d", "-h"}),
    abbreviates=True,  # npm expands abbreviations; an exact name is required instead
    required={"publish": ("ignore-scripts",)},
)

POLICIES = {"twine": TWINE, "gh": GH, "npm": NPM}


def bare(name: str) -> str:
    """A program's name as the bridge compares it: lower case, no path, no .exe/.cmd/.bat."""
    base = re.split(r"[\\/]", name)[-1].lower()
    for suffix in (".exe", ".cmd", ".bat"):
        if base.endswith(suffix):
            return base[: -len(suffix)]
    return base


def _long_name(token: str) -> tuple[str, bool]:
    """('repository-url', negated) for '--Repository_URL=x' or '--no-repository-url'."""
    name = token.lstrip("-").split("=", 1)[0].lower().replace("_", "-")
    if name.startswith("no-"):
        return name[3:], True
    return name, False


def declared_paths(adapter_cfg: dict | None, program: str) -> list[tuple] | None:
    """The subcommand paths the adapter declares for ``program``, or None if it declares none."""
    table = (adapter_cfg or {}).get("subcommands")
    if not isinstance(table, dict):
        return None
    for key, paths in table.items():
        if isinstance(key, str) and bare(key) == program and isinstance(paths, list):
            return [tuple(p.split()) for p in paths if isinstance(p, str) and p.split()]
    return None


def path_problem(program: str, path: tuple) -> str | None:
    """Why an adapter may not declare ``path`` for ``program``; None when it may."""
    if not path or len(path) > MAX_PATH_WORDS or not all(WORD.match(w) for w in path):
        return (f"'{' '.join(path)}' is not a subcommand path: 1 to {MAX_PATH_WORDS} words of "
                "letters, digits, '.', '_' and '-'")
    policy = POLICIES.get(program)
    if policy is None:
        return None
    if path[0] not in policy.ceiling:
        return (f"'{program} {path[0]}' is not a subcommand the keyring allows for {program} "
                f"(allowed: {', '.join(sorted(policy.ceiling))})")
    for refused in policy.refused_paths:
        if path[: len(refused)] == refused:
            return f"'{program} {' '.join(refused)}' is refused by the keyring"
    return None


def _refused_pair(policy: Policy, words: list) -> tuple | None:
    """A refused pair whose first word leads and whose later words follow anywhere."""
    for refused in policy.refused_paths:
        if words and words[0] == refused[0]:
            rest = iter(words[1:])
            if all(any(w == want for w in rest) for want in refused[1:]):
                return refused
    return None


def _flag_problem(program: str, policy: Policy | None, tok: str) -> str | None:
    if tok.startswith("--"):
        name, _ = _long_name(tok)
        if not _PLAIN_FLAG.match(name):
            return f"'{tok}' is not a plain flag name"
        names = [name]
    else:
        head = tok[1:].split("=", 1)[0]
        name, _ = _long_name("--" + head)
        if _PLAIN_FLAG.match(name):
            # A cluster of short flags (-sr), or a one-dash long name (Go's -host=x).
            names = [name] + [policy.short[c] for c in head if policy and c in policy.short]
        elif head[:1].isalnum():
            # One short flag with its value attached (-Rowner/repo): the value is not a name.
            name = head[0].lower()
            names = [name] + ([policy.short[head[0]]] if policy and head[0] in policy.short else [])
        else:
            return f"'{tok}' is not a plain flag name"
    own = policy.refused_flags if policy else frozenset()
    for n in names:
        if n in REDIRECT_OR_EXEC or n in own:
            return f"'{tok}' could send the credential elsewhere or run other code, so it is refused"
    if policy is None and any(word in REDIRECT_OR_EXEC_WORDS for word in name.split("-")):
        return f"'{tok}' names a redirect or exec setting, so it is refused"
    if policy and policy.abbreviates and tok.startswith("--") and any(r.startswith(name) for r in own):
        return f"'{tok}' abbreviates a refused flag"
    if policy and policy.allowed_flags is not None:
        if tok.startswith("--") and name not in policy.allowed_flags:
            return f"'{tok}' is not a flag the keyring allows for {program}"
        if not tok.startswith("--") and tok.split("=", 1)[0] not in policy.allowed_short:
            return f"'{tok}' is not a flag the keyring allows for {program}"
    return None


def _flag_is_on(args: list, flag: str) -> bool:
    """True when --flag is given and nothing turns it off (=false, --no-flag, '--flag false')."""
    on = False
    for i, tok in enumerate(args):
        if not tok.startswith("--"):
            continue
        name, negated = _long_name(tok)
        if name != flag:
            continue
        if negated:
            return False
        value = tok.split("=", 1)[1].lower() if "=" in tok else None
        if value is None and i + 1 < len(args) and args[i + 1].lower() in _FALSE_WORDS | {"true"}:
            value = args[i + 1].lower()
        if value is not None and value != "true":
            return False
        on = True
    return on


def _words(args: list) -> list:
    """Every word that is not a flag, flag values included: which word a parser takes as a
    flag's value is its own business, so a refused pair is looked for in all of them."""
    return [tok for tok in args if not tok.startswith("-")]


def check(program: str, args: list, adapter_cfg: dict | None) -> str | None:
    """Why ``program args`` may not run under this adapter; None when it may."""
    service = (adapter_cfg or {}).get("service", "?")
    if program in RUNS_ANYTHING:
        return (f"'{program}' runs whatever it is handed, so no adapter may run it; use an "
                "interpreter with a pinned script instead")
    if "--" in args:
        return "'--' hands what follows to another program, so it is refused"
    policy = POLICIES.get(program)
    declared = declared_paths(adapter_cfg, program)
    if not args:
        return None
    if policy is None and declared is None:
        return (f"the '{service}' adapter declares no subcommands for '{program}', so it runs "
                f"bare; list them under \"subcommands\": {{\"{program}\": [...]}}")
    # Flags alone (gh --version) need no subcommand, unless the adapter declared which may run.
    flags_only = all(tok.startswith("-") for tok in args) and declared is None
    if not flags_only:
        if args[0].startswith("-"):
            return f"'{program}': the subcommand comes first, before any flag"
        leading = []
        for tok in args:
            if tok.startswith("-"):
                break
            leading.append(tok)
        if declared is not None and not any(tuple(leading[: len(p)]) == p for p in declared):
            allowed = ", ".join(" ".join(p) for p in declared)
            return f"'{program} {leading[0]}' is not a subcommand the '{service}' adapter declares ({allowed})"
        if policy is not None:
            if leading[0] not in policy.ceiling:
                return (f"'{program} {leading[0]}' is not a subcommand the keyring allows for "
                        f"{program} (allowed: {', '.join(sorted(policy.ceiling))})")
            refused = _refused_pair(policy, _words(args))
            if refused:
                return f"'{program} {' '.join(refused)}' is refused by the keyring"
    for tok in args:
        if tok.startswith("-") and tok != "-":
            problem = _flag_problem(program, policy, tok)
            if problem:
                return problem
    if policy is not None:
        if not flags_only:
            for flag in policy.required.get(args[0], ()):
                if not _flag_is_on(args, flag):
                    return f"'{program} {args[0]}' must carry --{flag}"
        if policy.extra:
            return policy.extra(args)
    return None
