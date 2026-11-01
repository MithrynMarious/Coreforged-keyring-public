"""Secret health dashboard — see credential status at a glance.

Checks:
- Store encryption status (encrypted vs plaintext)
- Master key presence and permissions
- Per-secret expiration (expired, expiring soon, healthy)
- Staleness (never used, not used in 90+ days)
- Coverage gaps (manifest entries with no corresponding secret)
- Store integrity (can decrypt without errors)
"""

import json
import os
from datetime import date, datetime, timezone
from dataclasses import dataclass


COREFORGED_DIR = os.path.join(os.path.expanduser("~"), ".coreforged")
KEYRING_DIR = os.path.join(COREFORGED_DIR, "keyring")
SECRETS_PATH = os.path.join(KEYRING_DIR, ".secrets.json")
MANIFEST_PATH = os.path.join(KEYRING_DIR, "secret_manifest.json")
LEDGER_PATH = os.path.join(KEYRING_DIR, "checkout_ledger.jsonl")
MASTER_KEY_PATH = os.path.join(KEYRING_DIR, ".master_key")


@dataclass
class HealthFinding:
    level: str  # CRITICAL, WARNING, INFO, OK
    category: str
    message: str


def _load_json(path: str) -> dict | None:
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return None


def _check_store_exists() -> list[HealthFinding]:
    if not os.path.isfile(SECRETS_PATH):
        return [HealthFinding("CRITICAL", "store", "No secret store found. Run 'coreforged-mcp setup' or 'coreforged-mcp consolidate'.")]
    return [HealthFinding("OK", "store", "Secret store exists.")]


def _check_encryption() -> list[HealthFinding]:
    if not os.path.isfile(SECRETS_PATH):
        return []
    data = _load_json(SECRETS_PATH)
    if data is None:
        return [HealthFinding("CRITICAL", "encryption", "Secret store is not valid JSON — may be corrupted.")]
    if data.get("__coreforged_encrypted__"):
        return [HealthFinding("OK", "encryption", "Secret store is encrypted.")]
    return [HealthFinding("CRITICAL", "encryption", "Secret store is PLAINTEXT. Run 'coreforged-mcp setup --auto' to encrypt.")]


def _master_key_present() -> bool:
    """Whether a master key exists, in the OS keystore (where it now lives) or the legacy file on an
    older install. Falls back to the file check if the keyring plugin cannot be imported."""
    try:
        from coreforged_mcp.plugins.keyring.cfkr_crypto import master_key_exists
        return master_key_exists()
    except Exception:
        return os.path.isfile(MASTER_KEY_PATH)


def _check_master_key() -> list[HealthFinding]:
    if not _master_key_present():
        if os.path.isfile(SECRETS_PATH):
            data = _load_json(SECRETS_PATH)
            if data and data.get("__coreforged_encrypted__"):
                return [HealthFinding("CRITICAL", "master_key", "Encrypted store exists but master key is missing — secrets are locked.")]
        return [HealthFinding("INFO", "master_key", "No master key (generated on first encryption).")]
    return [HealthFinding("OK", "master_key", "Master key present.")]


def _check_integrity() -> list[HealthFinding]:
    if not os.path.isfile(SECRETS_PATH):
        return []
    data = _load_json(SECRETS_PATH)
    if data is None:
        return [HealthFinding("CRITICAL", "integrity", "Cannot parse secret store.")]
    if not data.get("__coreforged_encrypted__"):
        return [HealthFinding("OK", "integrity", "Store is plaintext (readable).")]
    try:
        from coreforged_mcp.plugins.keyring.cfkr_crypto import decrypt_store
        secrets = decrypt_store(json.dumps(data))
        if isinstance(secrets, dict):
            return [HealthFinding("OK", "integrity", f"Store decrypts cleanly — {len(secrets)} secret(s).")]
        return [HealthFinding("WARNING", "integrity", "Decrypted store is not a dict.")]
    except Exception as e:
        return [HealthFinding("CRITICAL", "integrity", f"Decryption failed: {e}")]


def _check_expirations() -> list[HealthFinding]:
    manifest_data = _load_json(MANIFEST_PATH)
    if not manifest_data:
        return [HealthFinding("INFO", "expiration", "No manifest — expiration tracking unavailable.")]
    secrets_meta = manifest_data.get("secrets", {})
    if not secrets_meta:
        return [HealthFinding("INFO", "expiration", "Manifest has no secrets entries.")]

    findings = []
    today = date.today()
    expired_count = 0
    soon_count = 0

    for name, info in secrets_meta.items():
        exp_str = info.get("expires")
        if not exp_str:
            continue
        try:
            exp = date.fromisoformat(exp_str)
        except ValueError:
            findings.append(HealthFinding("WARNING", "expiration", f"{name}: invalid expiry date '{exp_str}'."))
            continue
        days_left = (exp - today).days
        if days_left <= 0:
            expired_count += 1
            findings.append(HealthFinding("CRITICAL", "expiration", f"{name}: EXPIRED {abs(days_left)} day(s) ago."))
        elif days_left <= 7:
            soon_count += 1
            findings.append(HealthFinding("WARNING", "expiration", f"{name}: expires in {days_left} day(s)."))
        elif days_left <= 30:
            soon_count += 1
            findings.append(HealthFinding("INFO", "expiration", f"{name}: expires in {days_left} day(s)."))

    if not findings:
        findings.append(HealthFinding("OK", "expiration", "No expiring or expired credentials."))

    return findings


def _check_staleness() -> list[HealthFinding]:
    if not os.path.isfile(LEDGER_PATH):
        return [HealthFinding("INFO", "staleness", "No checkout ledger — usage tracking not available.")]

    last_used: dict[str, str] = {}
    try:
        with open(LEDGER_PATH, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                    secret = entry.get("secret", "")
                    ts = entry.get("ts", "")
                    if secret and ts:
                        existing = last_used.get(secret, "")
                        if ts > existing:
                            last_used[secret] = ts
                except json.JSONDecodeError:
                    continue
    except OSError:
        return [HealthFinding("WARNING", "staleness", "Cannot read checkout ledger.")]

    manifest_data = _load_json(MANIFEST_PATH)
    manifest_secrets = set()
    if manifest_data:
        manifest_secrets = set(manifest_data.get("secrets", {}).keys())

    findings = []
    today = datetime.now(timezone.utc)
    stale_count = 0

    for secret_name in manifest_secrets:
        if secret_name not in last_used:
            findings.append(HealthFinding("INFO", "staleness", f"{secret_name}: never used."))
            continue
        try:
            last_dt = datetime.fromisoformat(last_used[secret_name])
            days_since = (today - last_dt).days
            if days_since > 90:
                stale_count += 1
                findings.append(HealthFinding("WARNING", "staleness", f"{secret_name}: last used {days_since} days ago."))
        except (ValueError, TypeError):
            pass

    if not findings:
        if manifest_secrets:
            findings.append(HealthFinding("OK", "staleness", "All secrets have recent activity."))
        else:
            findings.append(HealthFinding("INFO", "staleness", "No secrets in manifest to track."))

    return findings


def _check_coverage() -> list[HealthFinding]:
    manifest_data = _load_json(MANIFEST_PATH)
    if not manifest_data:
        return [HealthFinding("INFO", "coverage", "No manifest — coverage check skipped.")]

    manifest_secrets = set(manifest_data.get("secrets", {}).keys())
    if not manifest_secrets:
        return [HealthFinding("INFO", "coverage", "Manifest has no secrets defined.")]

    if not os.path.isfile(SECRETS_PATH):
        return [HealthFinding("WARNING", "coverage", f"{len(manifest_secrets)} secret(s) defined in manifest but store is missing.")]

    try:
        from coreforged_mcp.plugins.keyring.cfkr_crypto import decrypt_store
        with open(SECRETS_PATH, encoding="utf-8") as f:
            store_secrets = decrypt_store(f.read())
    except Exception:
        return [HealthFinding("WARNING", "coverage", "Cannot read store for coverage check.")]

    store_names = set(store_secrets.keys())
    missing = manifest_secrets - store_names
    extra = store_names - manifest_secrets

    findings = []
    if missing:
        for name in sorted(missing):
            findings.append(HealthFinding("WARNING", "coverage", f"{name}: in manifest but missing from store."))
    if extra:
        for name in sorted(extra):
            findings.append(HealthFinding("INFO", "coverage", f"{name}: in store but not in manifest."))
    if not missing and not extra:
        findings.append(HealthFinding("OK", "coverage", f"Manifest and store match ({len(manifest_secrets)} secret(s))."))

    return findings


def run_health_check() -> dict:
    """Run all health checks and return structured results.

    Returns dict with 'findings' list and 'summary' dict.
    No secret values appear in any output.
    """
    all_findings: list[HealthFinding] = []
    all_findings.extend(_check_store_exists())
    all_findings.extend(_check_encryption())
    all_findings.extend(_check_master_key())
    all_findings.extend(_check_integrity())
    all_findings.extend(_check_expirations())
    all_findings.extend(_check_staleness())
    all_findings.extend(_check_coverage())

    counts = {"CRITICAL": 0, "WARNING": 0, "INFO": 0, "OK": 0}
    for f in all_findings:
        counts[f.level] = counts.get(f.level, 0) + 1

    if counts["CRITICAL"] > 0:
        overall = "CRITICAL"
    elif counts["WARNING"] > 0:
        overall = "WARNING"
    else:
        overall = "HEALTHY"

    return {
        "overall": overall,
        "counts": counts,
        "findings": [{"level": f.level, "category": f.category, "message": f.message} for f in all_findings],
    }


def format_health_report(result: dict) -> str:
    """Format health check results for CLI output."""
    lines = []
    overall = result["overall"]
    counts = result["counts"]

    if overall == "HEALTHY":
        lines.append("KeyRing Health: HEALTHY")
    elif overall == "WARNING":
        lines.append(f"KeyRing Health: WARNING ({counts['WARNING']} issue(s))")
    else:
        lines.append(f"KeyRing Health: CRITICAL ({counts['CRITICAL']} critical, {counts['WARNING']} warning(s))")

    lines.append("")

    prev_category = None
    for f in result["findings"]:
        if f["level"] == "OK":
            continue
        cat = f["category"]
        if cat != prev_category:
            lines.append(f"  [{cat}]")
            prev_category = cat
        marker = "!!" if f["level"] == "CRITICAL" else "!" if f["level"] == "WARNING" else " "
        lines.append(f"  {marker} {f['message']}")

    ok_count = counts.get("OK", 0)
    if ok_count and not any(f["level"] != "OK" for f in result["findings"]):
        lines.append("  All checks passed.")

    return "\n".join(lines)
