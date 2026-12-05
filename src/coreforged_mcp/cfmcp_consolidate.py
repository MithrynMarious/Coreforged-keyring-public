"""Credential discovery and consolidation for CoreforgedMCP KeyRing.

Scans directory trees for scattered credentials (.env files, JSON client secrets,
API key text files), classifies by service, detects duplicates and conflicts,
generates .secrets.json and secret_manifest.json for the KeyRing plugin.

Security: values are held in memory for file generation and hashed for
conflict detection. They are NEVER printed to stdout/stderr.
"""

import hmac
import json
import os
import re
import stat
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date


# ── Data ──

@dataclass
class FoundCredential:
    var_name: str
    keyring_name: str
    service: str
    source: str
    value_hash: str
    description: str
    _value: str = field(repr=False)


@dataclass
class KeySlot:
    keyring_name: str
    service: str
    description: str
    sources: list  # [(source_file, var_name, value_hash)]
    _value: str = field(repr=False, default="")

    @property
    def has_conflict(self):
        return len({h for _, _, h in self.sources}) > 1

    @property
    def is_duplicate(self):
        return len(self.sources) > 1 and not self.has_conflict


# ── Parsers ──

def parse_env(path):
    """Parse KEY=VALUE pairs from a .env file."""
    pairs = []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" not in line:
                    continue
                key, _, val = line.partition("=")
                key, val = key.strip(), val.strip()
                if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
                    val = val[1:-1]
                if key and val and not val.startswith("#"):
                    pairs.append((key, val))
    except OSError:
        pass
    return pairs


def parse_json_credential(path):
    """Parse OAuth client secrets, Firebase SA keys, and similar JSON files."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return []

    basename = os.path.basename(path).lower()
    blob = json.dumps(data, separators=(",", ":"))

    if basename.startswith("client_secret_") or "installed" in data or "web" in data:
        m = re.search(r"(\d{10,})-([a-z0-9]{6,12})", basename)
        if m:
            name = f"google-oauth-{m.group(1)}-{m.group(2)}"
        else:
            m2 = re.search(r"(\d{10,})", basename)
            name = f"google-oauth-{m2.group(1)}" if m2 else "google-oauth-unknown"
        return [(name, blob)]

    if "firebase" in basename or data.get("type") == "service_account":
        project = data.get("project_id", "unknown")
        return [(f"firebase-sa-{project}", blob)]

    if basename == "credentials.json":
        parent = os.path.basename(os.path.dirname(path)).lower()
        scope = parent if parent not in (".", "") else "default"
        return [(f"google-credentials-{scope}", blob)]

    if basename == "client_secrets.json":
        parent = os.path.basename(os.path.dirname(path)).lower()
        scope = parent if parent not in (".", "") else "default"
        return [(f"google-client-secrets-{scope}", blob)]

    return []


def parse_text_key(path):
    """Parse a plain-text file containing a single secret value."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            val = f.read().strip()
    except OSError:
        return []
    if not val or len(val) > 50000:
        return []
    lines = val.split("\n")
    if len(lines) > 5:
        return []
    if len(val) > 2000:
        return []
    stem = os.path.splitext(os.path.basename(path))[0]
    name = re.sub(r"[^a-zA-Z0-9]+", "-", stem).strip("-").lower()
    return [(name, val)]


# ── Config vs Credential filtering ──

_CONFIG_KEY_PATTERNS = re.compile(r"""(?xi)
    ^(
      DEBUG|VERBOSE|LOG_LEVEL|LOGLEVEL|NODE_ENV|ENVIRONMENT|ENV|
      PORT|HOST|HOSTNAME|BIND_ADDRESS|LISTEN|
      DATABASE_URL|DB_HOST|DB_PORT|DB_NAME|DB_USER|
      REDIS_URL|REDIS_HOST|REDIS_PORT|
      APP_NAME|APP_URL|APP_ENV|APP_DEBUG|
      BASE_URL|SITE_URL|SITE_NAME|PUBLIC_URL|NEXT_PUBLIC_URL|
      TZ|TIMEZONE|LANG|LANGUAGE|LOCALE|
      MAX_\w+|MIN_\w+|TIMEOUT|RATE_LIMIT|BATCH_SIZE|
      WORKERS|THREADS|CONCURRENCY|
      ENABLE_\w+|DISABLE_\w+|USE_\w+|ALLOW_\w+|
      VITE_\w+|NEXT_PUBLIC_\w+|REACT_APP_\w+|
      \w+_NAME|\w+_TITLE|\w+_LABEL|\w+_DESCRIPTION|
      PROJECT_NAME|
      EXPORT_\w+|OUTPUT_\w+|INPUT_\w+|
      \w+_DIR|\w+_PATH|\w+_ROOT|\w+_HOME|
      \w+_BIN|\w+_EXECUTABLE|
      \w+_MODE|\w+_LEVEL|\w+_FORMAT|\w+_TYPE|
      \w+_ENABLED|\w+_DISABLED|
      \w+_VERSION
    )$
""")

_CONFIG_VALUE_PATTERNS = re.compile(r"""(?xi)
    ^(
      true|false|yes|no|on|off|
      none|null|undefined|
      \d{1,5}|
      [\w.-]+\.[\w.-]+
    )$
""")

_SECRET_KEY_SIGNALS = re.compile(r"""(?xi)
    (KEY|TOKEN|SECRET|PASSWORD|PASS|CREDENTIAL|AUTH|API.?KEY|
     PRIVATE|CERT|BEARER|ACCESS.?KEY|CLIENT.?SECRET)
""")


def _is_config_not_secret(key, value):
    """Return True if this env var looks like config, not a credential."""
    upper = key.upper().replace("-", "_")
    if _CONFIG_KEY_PATTERNS.match(upper):
        if not _SECRET_KEY_SIGNALS.search(upper):
            return True
    if _CONFIG_VALUE_PATTERNS.match(value):
        if not _SECRET_KEY_SIGNALS.search(upper):
            return True
    return False


# ── Classification ──

SERVICE_KEYWORDS = {
    "stripe": ("stripe",),
    "supabase": ("supabase",),
    "anthropic": ("anthropic", "claude-api"),
    "openai": ("openai",),
    "google-ai": ("google-api-key", "gemini-api"),
    "google-oauth": ("google-oauth", "client-secret-5", "client-secret-6",
                     "client-secret-8", "google-credentials"),
    "firebase": ("firebase",),
    "discord": ("discord",),
    "huggingface": ("hf-token", "huggingface"),
    "agentmail": ("agentmail",),
    "aws": ("aws-access", "aws-secret"),
    "azure": ("azure-api",),
    "github": ("github", "gh-token", "gh-pat"),
    "cohere": ("cohere",),
    "groq": ("groq",),
    "deepseek": ("deepseek",),
    "mistral": ("mistral",),
    "pinecone": ("pinecone",),
    "typesense": ("typesense",),
    "telegram": ("telegram",),
    "deepgram": ("deepgram",),
    "postgres": ("database-url", "postgres", "pgpassword"),
    "redis": ("redis-password", "redis-token"),
    "sendgrid": ("sendgrid",),
    "twilio": ("twilio",),
    "elevenlabs": ("elevenlabs",),
    "replicate": ("replicate",),
    "linear": ("linear-api",),
    "vercel": ("vercel",),
    "cloudflare": ("cloudflare",),
    "sentry": ("sentry",),
    "datadog": ("datadog",),
    "slack": ("slack-token", "slack-webhook", "slack-bot"),
    "notion": ("notion",),
    "airtable": ("airtable",),
    "mongodb": ("mongodb", "mongo-uri"),
    "docker": ("docker-token", "docker-password"),
    "npm": ("npm-token",),
    "pypi": ("pypi-token",),
    "resend": ("resend",),
    "polar": ("polar",),
    "fly": ("fly-api", "flyctl"),
    "railway": ("railway",),
    "render": ("render-api",),
    "netlify": ("netlify",),
    "heroku": ("heroku",),
}


def classify(name):
    lower = name.lower().replace("_", "-")
    for svc, keywords in SERVICE_KEYWORDS.items():
        if any(kw in lower for kw in keywords):
            return svc
    return "unknown"


def to_keyring_name(var_name, source_scope=None):
    name = var_name.lower()
    for prefix in ("vite_", "next_public_", "react_app_"):
        if name.startswith(prefix):
            name = name[len(prefix):]
            if source_scope:
                name = f"{source_scope}-{name}"
            break
    name = re.sub(r"[^a-z0-9]+", "-", name).strip("-")
    return name


def _source_scope(relpath):
    """Derive a scope prefix from the source filename for disambiguation."""
    stem = os.path.splitext(os.path.basename(relpath))[0].lower()
    stem = re.sub(r"[^a-z0-9]+", "-", stem).strip("-")
    for noise in ("env", "local", "production", "development"):
        stem = stem.replace(noise, "").strip("-")
    return stem if stem else None


# Made once, when the module is imported: a tag tells values apart within one run, and it matches no plain hash of a value a reader might guess.
_RUN_KEY = os.urandom(16)


def vhash(val):
    return hmac.new(_RUN_KEY, val.encode(), "sha256").hexdigest()[:8]


# ── Scanner ──

SKIP_DIRS = frozenset({
    "node_modules", ".git", "__pycache__", "venv", "env", ".venv",
    ".tox", "dist", "build", ".next", ".nuxt", ".cache", ".idea",
    ".vscode", "Thumbs.db", ".Trash", ".Spotlight-V100",
    "Library", "AppData",
    ".coreforged",  # the KeyRing's own folder: its master key and its store are never keys to offer
})
# The KeyRing's master key locks the ring, so a sweep never offers it, wherever the scan starts.
_NEVER_OFFERED = frozenset({".master_key"})


def _coreforged_folder():
    """~/.coreforged by real path, with case folded the way the platform folds it (os.path.normcase)."""
    return os.path.normcase(os.path.realpath(os.path.join(os.path.expanduser("~"), ".coreforged")))


def _inside(path, folder):
    """Whether ``path`` is ``folder`` or inside it, both by real path, so a link under another name still counts."""
    here = os.path.normcase(os.path.realpath(path))
    return here == folder or here.startswith(folder + os.sep)


def _leads_into(path, folder):
    """Whether ``path`` is a link, a symlink or on Windows a junction, that leads into ``folder``."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    return (stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & reparse)) and _inside(path, folder)


_ENV_TEMPLATE_SUFFIXES = frozenset({
    ".example", ".sample", ".template", ".defaults", ".dist",
})


def _is_env(name):
    lo = name.lower()
    if not (lo == ".env" or lo.startswith(".env.") or lo.endswith(".env")):
        return False
    for suffix in _ENV_TEMPLATE_SUFFIXES:
        if lo.endswith(suffix):
            return False
    return True


def _is_json_cred(name):
    lo = name.lower()
    return (
        (lo.startswith("client_secret_") and lo.endswith(".json"))
        or ("firebase" in lo and "adminsdk" in lo and lo.endswith(".json"))
        or lo in ("credentials.json", "client_secrets.json")
        or lo.endswith("_credentials.json")
    )


_NON_SECRET_TEXT_PATTERNS = re.compile(r"""(?xi)
    (readme|requirements|cover.?letter|resume|
     \.log$|changelog|license)
""")


def _is_text_key(name):
    lo = name.lower()
    if lo.endswith((".jpg", ".png", ".gif", ".jpeg", ".py", ".js", ".md",
                    ".ts", ".jsx", ".tsx", ".css", ".html", ".yaml", ".yml",
                    ".toml", ".cfg", ".ini", ".xml", ".csv", ".pdf")):
        return False
    if "dead" in lo or "expired" in lo or "old" in lo:
        return False
    if _NON_SECRET_TEXT_PATTERNS.search(lo):
        return False
    if lo.endswith(".txt"):
        return any(kw in lo for kw in ("key", "token", "secret", "api", "credential"))
    if not os.path.splitext(lo)[1]:
        return any(kw in lo for kw in ("secret", "token", "key"))
    return False


def scan_directory(root, verbose=False):
    found = []
    root = os.path.normpath(root)
    # The KeyRing's folder is skipped by name when a walk meets it. A root inside it never meets it, and a link under
    # another name leads in, so both are told by real path.
    keyrings_folder = _coreforged_folder()
    if _inside(root, keyrings_folder):
        return found

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames
                       if d not in SKIP_DIRS and not _leads_into(os.path.join(dirpath, d), keyrings_folder)]

        for name in filenames:
            if name.lower() in _NEVER_OFFERED:
                continue
            filepath = os.path.join(dirpath, name)
            try:
                relpath = os.path.relpath(filepath, root)
            except ValueError:
                continue

            pairs = []
            if _is_env(name):
                raw_pairs = parse_env(filepath)
                pairs = [(k, v) for k, v in raw_pairs if not _is_config_not_secret(k, v)]
                if verbose and pairs:
                    config_skipped = len(raw_pairs) - len(pairs)
                    msg = f"  env  {relpath} ({len(pairs)} creds"
                    if config_skipped:
                        msg += f", {config_skipped} config skipped"
                    msg += ")"
                    print(msg, file=sys.stderr)
            elif _is_json_cred(name):
                pairs = parse_json_credential(filepath)
                if verbose and pairs:
                    print(f"  json {relpath}", file=sys.stderr)
            elif _is_text_key(name):
                pairs = parse_text_key(filepath)
                if verbose and pairs:
                    print(f"  text {relpath}", file=sys.stderr)

            scope = _source_scope(relpath)
            for var_name, value in pairs:
                kname = to_keyring_name(var_name, scope)
                svc = classify(kname)
                found.append(FoundCredential(
                    var_name=var_name,
                    keyring_name=kname,
                    service=svc,
                    source=relpath,
                    value_hash=vhash(value),
                    description=f"{var_name} ({svc})",
                    _value=value,
                ))

    return found


# ── Consolidation ──

def consolidate(creds):
    by_name = {}
    for c in creds:
        if c.keyring_name not in by_name:
            by_name[c.keyring_name] = KeySlot(
                keyring_name=c.keyring_name,
                service=c.service,
                description=c.description,
                sources=[],
                _value=c._value,
            )
        by_name[c.keyring_name].sources.append(
            (c.source, c.var_name, c.value_hash)
        )
    return sorted(by_name.values(), key=lambda s: (s.service, s.keyring_name))


# ── Reporting ──

def print_report(slots, roots):
    by_svc = defaultdict(list)
    for s in slots:
        by_svc[s.service].append(s)

    conflicts = [s for s in slots if s.has_conflict]
    dupes = [s for s in slots if s.is_duplicate]

    total_occ = sum(len(s.sources) for s in slots)
    total_files = len({src for s in slots for src, _, _ in s.sources})

    W = 60
    print(f"\n{'=' * W}")
    print(f" CREDENTIAL SCAN")
    print(f" Scanned: {', '.join(roots)}")
    print(f"{'=' * W}")
    print(f" {len(slots)} unique keys | {total_occ} occurrences | {total_files} files")
    print()

    for svc in sorted(by_svc.keys()):
        svc_slots = by_svc[svc]
        print(f"  {svc.upper()} ({len(svc_slots)})")
        for s in svc_slots:
            srcs = ", ".join(src for src, _, _ in s.sources)
            flag = "  ** CONFLICT" if s.has_conflict else ""
            print(f"    {s.keyring_name:<40} <- {srcs}{flag}")
        print()

    if conflicts:
        print(f"{'~' * W}")
        print(f" CONFLICTS -- {len(conflicts)} keys with different values")
        print(f"{'~' * W}")
        for s in conflicts:
            print(f"\n  {s.keyring_name}:")
            by_hash = defaultdict(list)
            for src, var, h in s.sources:
                by_hash[h].append(src)
            for h, srcs in by_hash.items():
                print(f"    hash {h}: {', '.join(srcs)}")
        print(f"\n  Consolidation uses the first source found.")
        print()

    if dupes:
        dupe_summary = ", ".join(
            f"{s.keyring_name} ({len(s.sources)})" for s in dupes[:5]
        )
        print(f"  Duplicates: {len(dupes)} keys in multiple files, same value")
        print(f"    {dupe_summary}{'...' if len(dupes) > 5 else ''}")
        print()


# ── Generators ──

def gen_secrets(slots):
    return {s.keyring_name: s._value for s in slots}


def gen_manifest(slots):
    today = date.today().isoformat()
    entries = {}
    for s in slots:
        entries[s.keyring_name] = {
            "description": s.description,
            "service": s.service,
            "sources": [src for src, _, _ in s.sources],
            "added": today,
        }
    return {
        "_comment": "Secret names, descriptions, and service mappings. NO VALUES.",
        "secrets": entries,
    }


def gen_permissions_template(slots):
    return {
        "_comment": "Agent-to-secret ACL. Edit agent IDs and allowed lists.",
        "_admin": ["*"],
        "_default": [],
    }


# ── Platform-aware defaults ──

def default_scan_dirs():
    """Return reasonable default directories to scan for credentials."""
    home = os.path.expanduser("~")
    candidates = [home]

    if sys.platform == "win32":
        for sub in ("projects", "Documents", "source", "repos", "dev"):
            p = os.path.join(home, sub)
            if os.path.isdir(p):
                candidates.append(p)
    elif sys.platform == "darwin":
        for sub in ("projects", "Developer", "Documents", "dev", "code", "src"):
            p = os.path.join(home, sub)
            if os.path.isdir(p):
                candidates.append(p)
        config = os.path.join(home, ".config")
        if os.path.isdir(config):
            candidates.append(config)
    else:
        for sub in ("projects", "dev", "code", "src", "Documents"):
            p = os.path.join(home, sub)
            if os.path.isdir(p):
                candidates.append(p)
        config = os.path.join(home, ".config")
        if os.path.isdir(config):
            candidates.append(config)

    return candidates


# ── Target paths ──

KEYRING_DIR = os.path.join(os.path.expanduser("~"), ".coreforged", "keyring")
SECRETS_PATH = os.path.join(KEYRING_DIR, ".secrets.json")
MANIFEST_PATH = os.path.join(KEYRING_DIR, "secret_manifest.json")
PERMISSIONS_PATH = os.path.join(KEYRING_DIR, "permissions.json")


def _update_notes(slots):
    """Create blank KEYRING_NOTES.md sections for each service discovered."""
    try:
        from coreforged_mcp.plugins.keyring.cfkr_notes import add_section
    except ImportError:
        try:
            plugin_dir = os.path.join(
                os.path.dirname(__file__), "plugins", "keyring"
            )
            import importlib.util
            spec = importlib.util.spec_from_file_location(
                "cfkr_notes", os.path.join(plugin_dir, "cfkr_notes.py")
            )
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            add_section = mod.add_section
        except Exception:
            return 0

    by_service = defaultdict(list)
    for s in slots:
        by_service[s.service].append(s.keyring_name)

    added = 0
    for service, key_names in sorted(by_service.items()):
        if service == "unknown":
            continue
        if add_section(service, key_names):
            added += 1
    return added


# ── Encrypted store seam ──
#
# The KeyRing's store is encrypted (plugins/keyring/cfkr_crypto.py wraps it in a
# {"__coreforged_encrypted__": ...} envelope), so SECRETS_PATH is never read
# with a bare json.load or written with a bare json.dump. A bare read would take
# the envelope's own fields for existing secrets, and a bare write would put new
# secrets beside "data" as plaintext, where no reader looks. Every read goes
# through crypto.decrypt_store and every write through crypto.update_store, which
# encrypts with crypto.encrypt_store: the same seam the server and intake use, so
# what is written here is what they read.
# A store that can't go through the seam is refused, never rewritten or
# downgraded to plaintext.
# The by-path-with-dotted-fallback loader below mirrors _update_notes() above,
# applied to plugins/keyring/cfkr_crypto.py.

def _crypto_module():
    """Load plugins/keyring/cfkr_crypto.py -- the module cfkr_server.py and cfkr_intake.py use
    to read/write SECRETS_PATH. Unlike _update_notes()'s loader, a failure here
    must NOT degrade gracefully: _update_notes falling through to "0 sections
    added" loses a convenience; this loader falling through to a no-op would
    reopen the plaintext-write defect this seam exists to close.
    """
    try:
        from coreforged_mcp.plugins.keyring import cfkr_crypto as crypto
        return crypto
    except ImportError:
        pass
    plugin_dir = os.path.join(os.path.dirname(__file__), "plugins", "keyring")
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "coreforged_mcp_keyring_crypto", os.path.join(plugin_dir, "cfkr_crypto.py")
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _intake_refusal():
    """The KeyRing's one check on new keys (plugins/keyring/cfkr_intake_gate.py), loaded by path
    so it is this package's own, never an installed copy's: why consolidate may not add keys now
    (an out-of-date DAM copy is installed), or None. Like
    _crypto_module(), a failure to load it raises rather than letting the write through."""
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugins", "keyring",
                        "cfkr_intake_gate.py")
    spec = importlib.util.spec_from_file_location("coreforged_mcp_keyring_intake_gate", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.intake_refusal()


def _held_names_module():
    """plugins/keyring/cfkr_held_names.py -- the KeyRing's record of the names it held and let go of -- loaded the way
    _crypto_module() loads the store's seam. Like it, a failure to load raises rather than letting a write through."""
    try:
        from coreforged_mcp.plugins.keyring import cfkr_held_names as held
        return held
    except ImportError:
        pass
    import importlib.util
    plugin_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugins", "keyring")
    spec = importlib.util.spec_from_file_location(
        "coreforged_mcp_keyring_held_names", os.path.join(plugin_dir, "cfkr_held_names.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _read_existing_secrets(path):
    """(secrets dict, store existed) via the decrypt seam. Refuses -- raises --
    rather than treating undecryptable content as an empty ring: that would make
    the merge below think the ring is bare and happily overwrite real secrets."""
    if not os.path.exists(path):
        return {}, False
    with open(path, encoding="utf-8") as f:
        raw = f.read()
    crypto = _crypto_module()
    try:
        secrets = crypto.decrypt_store(raw)
    except Exception as e:
        if getattr(e, "needs_gateway_update", False):
            # A newer KeyRing wrote it: the remedy is the update, never the master key.
            raise RuntimeError(f"{path} cannot be used: {e}. Not written.") from e
        raise RuntimeError(
            f"{path} exists but could not be decrypted ({type(e).__name__}: {e}). "
            f"Not written -- consolidating now would overwrite secrets this run "
            f"can no longer read. Its master key could not be loaded."
        ) from e
    if not isinstance(secrets, dict):
        raise RuntimeError(f"{path} does not hold a JSON object; not written.")
    return secrets, True


def _write_encrypted_secrets(path, secrets):
    """Put ``secrets``, the keys this run sets, on the store at ``path`` through the KeyRing's one guarded
    writer, crypto.update_store.

    It replaces the file atomically (temp file + os.replace), re-reads the store under its lock and
    changes only the keys named here, so a key `coreforged-mcp keyring add` or `keyring oauth` stored or
    renewed while this run was scanning is kept as it is now, never put back to the copy this run read.
    The run is refused, and nothing is written, for a store it can't read.
    """
    crypto = _crypto_module()
    try:
        crypto.update_store(path, secrets)
    except (crypto.StoreDecryptError, crypto.StoreWriteRefused) as e:
        raise RuntimeError(f"{path} was not written: {e}") from e
    except OSError as e:
        # A replace still refused after update_store's retries, or a folder that can't be written: what `keyring
        # add` says, in its words.
        raise RuntimeError(crypto.not_written_message(path, e)) from None


# The manifest follows the store's rule: a run adds or updates the slots it
# names and never drops one it didn't. It used to replace the whole file with this run's slots, so a key `keyring add` had
# put on the ring stayed in the store but lost its entry here, and the server, which lists the manifest, stopped listing it.

def _read_manifest(path):
    """The manifest at ``path`` as a dict ({} when there is none yet). Refuses -- raises -- one that exists and can't
    be read as a JSON object, as the store's reader above does: a run must not write over what it can't see."""
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError) as e:
        raise RuntimeError(f"{path} could not be read ({type(e).__name__}). Not written.") from None
    if not isinstance(doc, dict):
        raise RuntimeError(f"{path} does not hold a JSON object. Not written.")
    return doc


# What a run computes for a slot it names. Whatever else an entry holds (the host binding `keyring add` set, when it was
# added, how it got there) is left as it is.
_OWN_FIELDS = ("description", "service", "sources")


def _manifest_with(doc, slots):
    """``doc`` with this run's slots added or updated and nothing else changed. An entry the run names takes the
    description, service and sources it found, as the slot takes the run's value, and keeps the rest. The map form and
    the list form of "secrets" are both kept as they are."""
    fresh = gen_manifest(slots)
    doc.setdefault("_comment", fresh["_comment"])
    secrets = doc.setdefault("secrets", {})
    if not isinstance(secrets, (dict, list)):
        raise RuntimeError("the manifest's 'secrets' entry is neither a map nor a list. Not written.")
    for name, entry in fresh["secrets"].items():
        if isinstance(secrets, dict):
            old = secrets.get(name)
            if not isinstance(old, dict):
                secrets[name] = entry
                continue
        else:
            old = next((e for e in secrets if isinstance(e, dict) and e.get("name") == name), None)
            if old is None:
                secrets.append({"name": name, **entry})
                continue
        old.update({field: entry[field] for field in _OWN_FIELDS})
        old.setdefault("added", entry["added"])
    return doc


def _checked_before_writing(slots):
    """What a real run reads before it writes anything, and a dry run reads to say what a real one would do: (the store's
    secrets, None), or (None, why a real run would be refused). Read-only, and nothing is created. A store this run can't
    use says its own next step (the update, the master key); a manifest it can't use says to fix that file or move it aside
    and run consolidate again. That sentence, "<reason> Fix <manifest path>, or move it aside, then run consolidate again.",
    is fixed buyer text. tests/test_up265_s06b_fixes.py holds it word for word; change both together
    (test_consolidates_next_step_and_its_dry_run_line_are_the_approved_sentences_word_for_word)."""
    try:
        existing_secrets, _ = _read_existing_secrets(SECRETS_PATH)
    except RuntimeError as e:
        return None, str(e)
    try:
        _manifest_with(_read_manifest(MANIFEST_PATH), slots)
    except RuntimeError as e:
        return None, f"{e} Fix {MANIFEST_PATH}, or move it aside, then run consolidate again."
    return existing_secrets, None


def _write_manifest(path, doc):
    """Replace the manifest at ``path`` atomically, as the store is: a run that stops part-way leaves the old one."""
    crypto = _crypto_module()
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, indent=2)
        crypto._replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


# ── CLI commands ──

def cmd_scan(args):
    """Scan directories for credentials and print a report."""
    dirs = args.dir or default_scan_dirs()
    creds = []
    for d in dirs:
        d = os.path.expanduser(d)
        if not os.path.isdir(d):
            if args.dir:
                print(f"Skip (not a directory): {d}", file=sys.stderr)
            continue
        if args.verbose:
            print(f"Scanning {d}...", file=sys.stderr)
        creds.extend(scan_directory(d, verbose=args.verbose))

    if not creds:
        print("No credentials found.")
        return

    slots = consolidate(creds)
    print_report(slots, dirs)

    conflicts = [s for s in slots if s.has_conflict]
    if conflicts:
        print(f"  Run `coreforged-mcp consolidate` to load these onto your KeyRing.")
        print(f"  {len(conflicts)} conflict(s) will need manual resolution.")
    else:
        print(f"  Run `coreforged-mcp consolidate` to load these onto your KeyRing.")


def _left_notice(name: str, on_the_ring: bool, plain: bool) -> str:
    """The lines for a key this run left as it was: already on the ring, or let go of (removed). They carry the `keyring add` command to
    run only when ``name`` is a plain word (cfkr_held_names.plain_word): the name came out of a file, and a file can say anything."""
    if on_the_ring:
        head = f"  Left as it is: {name} is already on your KeyRing, and consolidate never writes over a key. "
        how, flags = "To replace it", " --replace"
    else:
        head = f"  Not added: {name} was on your KeyRing before and was removed, and consolidate never puts a key back. "
        how, flags = "To put it back", ""
    if not plain:
        return (head + f"{how}, add it with `coreforged-mcp keyring add` yourself: its name isn't plain letters, digits, dots and "
                "dashes, so no command is given for it.")
    return (head + f"{how}, run this yourself in PowerShell, cmd or macOS Terminal:\n"
            f"      coreforged-mcp keyring add {name} --prompt --grant CALLER{flags}")


def cmd_consolidate(args):
    """Scan, consolidate, and write secrets to the KeyRing store.

    A real run that refuses, or stops without writing, exits 1, for every refusal: cfmcp_cli.py drops this function's
    return value, so the exit status is set here and a script can tell.
    """
    refusal = _intake_refusal()
    if refusal and args.dry_run:
        # A real run stops here, before it scans, so the dry run says so rather than previewing a write.
        print(f"\n  DRY RUN -- a real run would be refused: {refusal} Nothing would be scanned or written.")
        return
    if refusal:
        print(f"\n  REFUSED -- {refusal} Nothing was scanned or written.", file=sys.stderr)
        sys.exit(1)  # cfmcp_cli.py drops this function's return value, so the exit status is set here

    dirs = args.dir or default_scan_dirs()
    creds = []
    for d in dirs:
        d = os.path.expanduser(d)
        if not os.path.isdir(d):
            if args.dir:
                print(f"Skip (not a directory): {d}", file=sys.stderr)
            continue
        if args.verbose:
            print(f"Scanning {d}...", file=sys.stderr)
        creds.extend(scan_directory(d, verbose=args.verbose))

    if not creds:
        print("No credentials found.")
        return

    slots = consolidate(creds)
    print_report(slots, dirs)

    conflicts = [s for s in slots if s.has_conflict]
    if conflicts and not args.force:
        print(f"  {len(conflicts)} conflict(s) found. Resolve before consolidating,")
        print(f"  or use --force to pick the first value found.")
        if not args.dry_run:
            sys.exit(1)  # nothing was written; a dry run only previews, so it still exits 0
        return

    if args.dry_run:
        _, refusal = _checked_before_writing(slots)
        if refusal:
            # A real run would stop at the same place, so the preview says that and not "would write": "DRY RUN -- a real
            # run would be refused: <reason>", fixed buyer text. tests/test_up265_s06b_fixes.py holds it word for word;
            # change both together
            # (test_consolidates_next_step_and_its_dry_run_line_are_the_approved_sentences_word_for_word).
            print(f"DRY RUN -- a real run would be refused: {refusal}")
            return
        print(f"DRY RUN -- would write to {KEYRING_DIR}:")
        print(f"  .secrets.json        ({len(slots)} keys, encrypted)")
        print(f"  secret_manifest.json ({len(slots)} entries added or updated; the others stay)")
        print(f"  permissions.json     (template)")
        return

    os.makedirs(KEYRING_DIR, exist_ok=True)

    # A store or a manifest this run can't use is refused before anything is written.
    existing_secrets, refusal = _checked_before_writing(slots)
    if refusal:
        print(f"\n  REFUSED -- {refusal}", file=sys.stderr)
        sys.exit(1)

    # Consolidate never writes over a key: one already on the ring is left as it is, and so is a name the ring held and
    # let go of (cfkr_held_names), which it never puts back. Replacing one is `keyring add ... --replace` at a terminal.
    # New keys still go on.
    held = _held_names_module()
    try:
        let_go = held.removed()
    except held.HeldNamesRefused as e:
        print(f"\n  REFUSED -- {e}\n  Not written.", file=sys.stderr)
        sys.exit(1)
    new_secrets = gen_secrets(slots)
    left = {n: n in existing_secrets for n in new_secrets if n in existing_secrets or n in let_go}  # name -> on the ring
    new_secrets = {n: v for n, v in new_secrets.items() if n not in left}
    written = [s for s in slots if s.keyring_name not in left]  # the slots this run sets
    merged = {**existing_secrets, **new_secrets}
    added = len(merged) - len(existing_secrets)

    if new_secrets:
        try:
            _write_encrypted_secrets(SECRETS_PATH, new_secrets)
        except RuntimeError as e:
            print(f"\n  REFUSED -- {e}", file=sys.stderr)
            sys.exit(1)

    try:
        with _crypto_module().records_lock():  # the records' one lock, which every KeyRing writer takes
            manifest = _manifest_with(_read_manifest(MANIFEST_PATH), written)  # read again: an entry added meanwhile is kept
            _write_manifest(MANIFEST_PATH, manifest)
    except (RuntimeError, OSError) as e:
        why = str(e) if isinstance(e, RuntimeError) else type(e).__name__
        print(f"\n  The keys are on the KeyRing, but secret_manifest.json could not be updated ({why}), so the server "
              "won't list them until this is run again.", file=sys.stderr)
        sys.exit(1)

    if not os.path.exists(PERMISSIONS_PATH):
        with _crypto_module().records_lock():
            if not os.path.exists(PERMISSIONS_PATH):
                with open(PERMISSIONS_PATH, "w", encoding="utf-8") as f:
                    json.dump(gen_permissions_template(slots), f, indent=2)

    notes_added = _update_notes(slots)

    W = 60
    print(f"\n{'=' * W}")
    print(f" CONSOLIDATION COMPLETE")
    print(f"{'=' * W}")
    print(f"  KeyRing store: {KEYRING_DIR} (encrypted)")
    print(f"  Total keys:    {len(merged)} ({added} new, {len(existing_secrets)} existing)")
    print(f"  Manifest:      {len(manifest['secrets'])} entries ({len(written)} set by this run)")
    if notes_added:
        print(f"  Notes:         {notes_added} new service section(s) in KEYRING_NOTES.md")
    if conflicts:
        print(f"  Conflicts:     {len(conflicts)} (first value used with --force)")
    for name, on_the_ring in left.items():
        print(_left_notice(name, on_the_ring, held.plain_word(name)))
    print()
    print("  Your KeyRing is loaded. Restart the program you use to access your AI, so CoreForged uses the new "
          "secrets.")
    print()
