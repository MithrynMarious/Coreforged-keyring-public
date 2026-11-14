"""Identity shard intake and verification.

Bridges 'I activated on the website' to 'my CLI knows I'm a verified customer.'
The shard is an HMAC-SHA256 of email:license_key:product_slug, keyed with a secret
that stays on the server. It is generated during activation and verified against a
Supabase Edge Function.

Supports multiple products per customer — each product has its own shard slot.
"""

import contextlib
import json
import logging
import os
import stat
import tempfile
import urllib.request
import urllib.error


COREFORGED_DIR = os.path.join(os.path.expanduser("~"), ".coreforged")
IDENTITY_FILE = os.path.join(COREFORGED_DIR, "identity.json")
KEYRING_SECRETS_PATH = os.path.join(COREFORGED_DIR, "keyring", ".secrets.json")

VERIFY_ENDPOINT = "https://ndklgfuimyfbtzdosfem.supabase.co/functions/v1/verify-shard"

log = logging.getLogger("coreforged.identity")

# True once this process has read identity.json and looked at its mode (_tighten_identity_file_mode).
_identity_mode_checked = False


def _migrate_identity(data: dict) -> dict:
    """Migrate single-product identity.json to multi-product format."""
    if "products" in data:
        return data
    if not data.get("shard") or not data.get("product"):
        return {"products": {}}
    slug = data["product"]
    entry = {
        "shard": data["shard"],
        "email_masked": data.get("email_masked", ""),
        "activated_at": data.get("activated_at", ""),
        "capabilities": data.get("capabilities", []),
    }
    return {"products": {slug: entry}}


def _is_identity_shape(data) -> bool:
    """Is this parsed identity.json something a writer may merge into?

    The multi-product shape, a legacy flat file that names its shard and product,
    or an empty object. Anything else (a legacy file with a shard and no product, a
    list, products that aren't objects) holds data this code can't place.
    """
    if not isinstance(data, dict):
        return False
    if "products" in data:
        products = data["products"]
        return isinstance(products, dict) and all(isinstance(v, dict) for v in products.values())
    return not data or bool(data.get("shard") and data.get("product"))


def _tighten_identity_file_mode() -> None:
    """Make an identity.json that other accounts can read owner-only (0600), the first time this process reads it.

    An earlier version wrote the file at the umask's mode, usually 0644, so on a computer with other accounts they
    could read every shard in it. Best effort: it never raises, so a read is never failed or held up by it, and what
    it logs is the path and nothing from the file. Windows has no POSIX modes. There identity.json takes the access
    list of the user profile folder it sits in, which is private to the user by default, so nothing is done.
    """
    global _identity_mode_checked
    if _identity_mode_checked or os.name != "posix":
        return
    _identity_mode_checked = True
    try:
        if os.stat(IDENTITY_FILE).st_mode & (stat.S_IRGRP | stat.S_IROTH):
            os.chmod(IDENTITY_FILE, 0o600)
            log.warning("%s was readable by other accounts. It is now owner-only (0600).", IDENTITY_FILE)
    except OSError:
        pass


def _read_identity_file(strict: bool = False, write_back: bool = True) -> dict:
    """Read and auto-migrate identity.json. Returns multi-product format.

    For display an unreadable file counts as empty. A writer passes strict=True:
    merging its entry into "empty" and writing that back would drop every other
    product's entry, so an unreadable or unrecognised file raises ValueError and
    nothing is changed. A file is written back only when a legacy file really
    migrated; reading never replaces content this code could not place.
    """
    if not os.path.isfile(IDENTITY_FILE):
        return {"products": {}}
    _tighten_identity_file_mode()
    try:
        with open(IDENTITY_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError, UnicodeDecodeError) as e:
        if strict:
            raise ValueError(
                f"{IDENTITY_FILE} could not be read ({type(e).__name__}). Nothing was "
                f"changed. Fix that file or move it aside, then run claim again."
            ) from e
        return {"products": {}}
    if strict and not _is_identity_shape(data):
        raise ValueError(
            f"{IDENTITY_FILE} does not look like an identity file. Nothing was changed. "
            f"Fix that file or move it aside, then run claim again."
        )
    if not isinstance(data, dict):
        return {"products": {}}
    migrated = _migrate_identity(data)
    if write_back and migrated is not data and migrated.get("products"):
        _write_identity_file(migrated)
    return migrated


def identity_file_fault() -> BaseException | None:
    """Why identity.json can't be read or decoded, or None when it reads or there is none. Status asks it, so an
    unreadable file shows as a failure, never as no claim, while display and decode go on reading it as empty."""
    try:
        with open(IDENTITY_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError as e:  # only nothing at the path is no file: a folder or a link to nothing is a fault
        return e if os.path.lexists(IDENTITY_FILE) else None
    except (json.JSONDecodeError, OSError, UnicodeDecodeError) as e:
        return e
    if not isinstance(data, dict) or not isinstance(data.get("products", {}), dict):  # [], null, or products: 5
        return ValueError("identity.json holds JSON that isn't a claims file")
    return None


def _write_identity_file(data: dict):
    """Write identity.json in one swap, so a failed write leaves the old file whole.

    The swap goes through a temp file of its own in the same folder, so two writers never share one. mkstemp creates it
    0600 on POSIX, and the swap puts that file, mode and all, in identity.json's place: the file is owner-only after
    every write, an older one that other accounts could read included. Windows has no POSIX modes. There the temp file
    and identity.json take the access list of the user profile folder, which is private to the user by default, so
    nothing more is done.
    """
    os.makedirs(COREFORGED_DIR, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="identity.json.", suffix=".tmp", dir=COREFORGED_DIR)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, IDENTITY_FILE)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def file_codes() -> dict[str, str]:
    """{product slug: code} for each Activation code identity.json still holds, in the order the products were claimed.

    Before 1.5.4 a claim kept each code in identity.json as well as on the KeyRing. migrate_codes_to_keyring takes them off
    at the next start, and this is what is left to read until it has: a code that couldn't be moved stays where it was, and
    still opens the buyer's guides. Reads only, and never raises: a file that can't be read holds none.
    """
    try:
        data = _read_identity_file(write_back=False)
    except Exception:
        return {}
    products = data.get("products") if isinstance(data, dict) else None
    if not isinstance(products, dict):
        return {}
    return {slug: entry["shard"] for slug, entry in products.items()
            if isinstance(entry, dict) and isinstance(entry.get("shard"), str) and entry["shard"]}


def read_codes() -> dict[str, str]:
    """The one place an Activation code is read (S-40): {product slug: code} for every product claimed here, in the order
    they were claimed. The KeyRing's store holds each code and answers first. A code identity.json still holds, because the
    move onto the KeyRing hasn't happened yet or couldn't, answers for a product the store has none for, so a buyer whose
    store couldn't be written still has every code. The licence check at start, the guide unlock, each download and decode
    all read here, and no other module reads the store's code names or identity.json for a code.

    A store a newer KeyRing wrote raises the error that says so (needs_gateway_update), as no answer from the file stands for
    "nothing claimed": a caller that goes on without the store asks file_codes for what the file still holds. Nothing is
    written, and a code goes no further than the caller that asked for it.
    """
    stored = {slug: code for slug, (code, _product) in _load_shards_from_keyring().items()}
    products = _read_identity_file(write_back=False).get("products")
    codes = {}
    for slug, entry in (products.items() if isinstance(products, dict) else ()):
        held = stored.get(slug) or (entry.get("shard") if isinstance(entry, dict) else None)
        if isinstance(held, str) and held:
            codes[slug] = held
    for slug, code in stored.items():
        codes.setdefault(slug, code)
    return codes


def _keyring_code(slug: str) -> str:
    """The code the KeyRing's store holds for ``slug``, or "" when it holds none, or can't be read: a store that can't be read
    holds no code that anything can count on, so claim_held_code keeps a copy in identity.json."""
    try:
        return _load_shards_from_keyring().get(slug, ("", ""))[0] or ""
    except Exception:
        return ""


def activation_code(product: str) -> str | None:
    """``product``'s Activation code, through read_codes, or None when none is claimed here."""
    return read_codes().get(product)


def load_identity(product: str | None = None) -> dict | None:
    """Load cached identity.

    If product is given, returns that product's identity dict (with 'product' key added).
    If product is None, returns the first registered product's identity (backward compat).
    Returns None if no identity is registered. The code is read through read_codes and is in the dict as 'shard',
    in memory only: it is never written back to identity.json.
    """
    products = _identities_with_codes(True)  # not load_all_identities: a start reads no claims through that one
    if not products:
        return None

    if product:
        entry = products.get(product)
        if not entry:
            return None
        return {**entry, "product": product}

    slug = next(iter(products))
    return {**products[slug], "product": slug}


def load_all_identities(write_back: bool = True) -> dict[str, dict]:
    """Load all registered product identities. Returns {slug: identity_dict}.

    write_back=False reads without migrating a legacy identity.json on disk, for a caller that must write nothing.
    As an unreadable file reads as empty, products that aren't an object read as none, and an entry that isn't an object
    gives way to the code the KeyRing holds for that product, so a hand-edited file can't end decode in a traceback.
    Each entry carries its code as 'shard', put there from read_codes and kept in memory only (S-40)."""
    return _identities_with_codes(write_back)


def _identities_with_codes(write_back: bool) -> dict[str, dict]:
    """load_all_identities's answer, which load_identity shares without going through that name."""
    file_data = _read_identity_file(write_back=write_back)
    products = file_data.get("products")
    products = dict(products) if isinstance(products, dict) else {}

    for slug, code in read_codes().items():
        entry = products.get(slug)
        products[slug] = {**entry, "shard": code} if isinstance(entry, dict) else {"shard": code}

    return products


def first_claim() -> dict | None:
    """The first product claimed here as identity.json records it: its slug as 'product', and what isn't secret (the masked
    email, the time, the capabilities), or None. It reads the file and nothing of the KeyRing, and leaves out a code the file
    still holds, so a start that logs the claim (the gateway's _load_identity) reads and decrypts no code (S-40). A legacy
    flat file is migrated to the products layout, as load_identity always did."""
    products = _read_identity_file().get("products")
    for slug, entry in (products.items() if isinstance(products, dict) else ()):
        if isinstance(entry, dict):
            return {**{key: value for key, value in entry.items() if key != "shard"}, "product": slug}
    return None


def _store_codes_on_keyring(codes: dict[str, str]) -> None:
    """Write each of ``codes`` ({slug: code}) to the KeyRing's store in one update, under the per-product names only. The
    writer re-reads the store under its lock and changes nothing else. Raises what the store raises."""
    from coreforged_mcp.plugins.keyring.cfkr_crypto import update_store
    update_store(KEYRING_SECRETS_PATH, {name: value for slug, code in codes.items()
                                        for name, value in ((f"identity-shard-{slug}", code),
                                                            (f"identity-product-{slug}", slug))})


_CLAIM_WAIT = 10.0  # seconds a claim or an unclaim waits for another writer of identity.json to let go of it
_MOVE_WAIT = 5.0  # and the move of a code waits for a claim: past that the code stays in the file and the next start tries again


class IdentityBusy(Exception):
    """Another claim, or the move of a code, held identity.json for longer than the wait."""


@contextlib.contextmanager
def _identity_locked(wait: float, create: bool = False):
    """Hold the OS lock beside identity.json (identity.json.lock), which every writer of the file takes from its read to its
    swap: a claim, an unclaim, and the move of a code off the file. It is cfmcp_docked's lock, taken for this file, so it
    holds across threads and across processes and lets go if its holder dies. Raises IdentityBusy after ``wait`` seconds.
    With no folder there is no file to race for, so nothing is locked, unless ``create``: a claim makes the folder.
    Don't nest it: a second hold in one thread waits for the first."""
    from coreforged_mcp.cfmcp_docked import DockedListRefused, _lock_beside
    if not os.path.isdir(COREFORGED_DIR):
        if not create:
            yield
            return
        os.makedirs(COREFORGED_DIR, exist_ok=True)
    stack = contextlib.ExitStack()
    try:
        stack.enter_context(_lock_beside(IDENTITY_FILE, wait))
    except DockedListRefused:
        raise IdentityBusy from None
    with stack:
        yield


def _strip_codes_from_file(slugs) -> None:
    """Take the code out of identity.json's entry for each of ``slugs``, in one swap, from a fresh read of the file. The
    caller holds _identity_locked from before this read, so no claim writes between the read and the swap."""
    data = _read_identity_file(strict=True, write_back=False)
    products = data.get("products", {})
    changed = False
    for slug in slugs:
        entry = products.get(slug)
        if isinstance(entry, dict) and "shard" in entry:
            del entry["shard"]
            changed = True
    if changed:
        _write_identity_file(data)


def migrate_codes_to_keyring() -> dict:
    """Move each Activation code identity.json still holds onto the KeyRing's store, then take it out of the file, so the
    store alone keeps it (S-40). The gateway runs this at each start, and a claim runs it after its own write.

    The order is the safety. The store is written, then read back to see that it holds each code that was written, and
    only then does the file lose them, in one swap. A store that can't be written or read back (a newer KeyRing's, a replace
    the OS refuses, no crypto module) leaves identity.json as it was: nothing is lost, and the next start tries again. A code
    the store already holds is only taken out of the file, as the store is what every reader gives way to. The whole move
    holds the lock a claim takes (_identity_locked), from its read of the file to its swap, so a claim that lands meanwhile
    waits for the swap and then reads the file as it is; when a claim holds it past _MOVE_WAIT the codes stay for the next start.

    Returns {"moved": the slugs whose code left the file, "kept": the slugs whose code is still in it}. Never raises. It logs
    a count and an error's type, never a code and never an error's text, which can quote what it was handed.
    """
    result = {"moved": [], "kept": []}
    try:
        if not file_codes():
            return result  # nothing to move, so a start with nothing in the file takes no lock
        try:
            with _identity_locked(_MOVE_WAIT):
                _move_codes(result)
        except IdentityBusy:
            result["kept"] = list(file_codes())
            log.info("Activation codes stay in identity.json for now: a claim holds it")
    except Exception as e:
        log.warning("Activation codes stay in identity.json for now (%s)", type(e).__name__)
    return result


def _move_codes(result: dict) -> None:
    """migrate_codes_to_keyring's work, under the lock, on the codes the file holds now: a claim may have changed the file
    since the first look."""
    held = file_codes()
    result["moved"], result["kept"] = [], list(held)
    if not held:
        return
    try:
        stored = {slug: code for slug, (code, _product) in _load_shards_from_keyring().items()}
        to_write = {slug: code for slug, code in held.items() if not stored.get(slug)}
        if to_write:
            _store_codes_on_keyring(to_write)
            stored = {slug: code for slug, (code, _product) in _load_shards_from_keyring().items()}
        if any(stored.get(slug) != code for slug, code in to_write.items()):
            return  # the store said yes and doesn't hold it: the file keeps the code
        gone = [slug for slug in held if stored.get(slug)]
        _strip_codes_from_file(gone)
    except Exception as e:
        log.warning("Activation codes stay in identity.json for now: it couldn't be moved (%s)", type(e).__name__)
        return
    result["moved"] = gone
    result["kept"] = [slug for slug in held if slug not in gone]
    if gone:
        log.info("Moved %d Activation code(s) onto the KeyRing", len(gone))


def claim_held_code(slugs) -> dict:
    """Claim again with the Activation code the KeyRing already holds for one of ``slugs`` (a product's slugs): read through
    read_codes, checked by verify_shard, and recorded as claim records it, without a code in identity.json. The code goes
    nowhere: not into the answer, not into a log line, and not into the words of an error, which are fixed.

    Returns {"code": None, "product": the slug, "email_masked", "activated_at", "capabilities"} once claimed, else
    {"code": why}: claims_unreadable (the store or the file can't be read), no_activation_code (none held for the product),
    not_recognized (the service doesn't know it, or it is for another product), could_not_verify (the service couldn't be
    reached or failed) or busy (identity.json is being changed by a claim, an unclaim or the move of a code, or the code
    that was checked is not the one the KeyRing holds any more). It writes nothing to the store, and never touches the
    buyer's switch.

    The call to the licence service takes a while, and the buyer can unclaim, or claim again, meanwhile. So the lock is
    taken after the call, the KeyRing is read again under it, and the entry is written only while the code that was checked is
    the code held: a code that has gone is no_activation_code, and one that has become another is busy.

    When the KeyRing holds no code for the product, the code read was the copy in identity.json: the start's move onto the
    KeyRing was refused (the store held open, read-only or locked), and S-40 keeps the code where it was until the move works.
    The entry is then written with that copy beside the fresh facts, since it is the only copy, and the next start tries the
    move again. Where the KeyRing holds the code the entry is written without one. Either way the answer carries none.
    """
    try:
        codes = read_codes()
    except Exception:
        return {"code": "claims_unreadable"}
    slug = next((one for one in slugs if codes.get(one)), None)
    if slug is None:
        return {"code": "no_activation_code"}
    checked = codes[slug]  # kept, to see under the lock that it is still the code the KeyRing holds
    try:
        verified = verify_shard(checked)
    except ValueError as refused:
        met = refused.__context__  # as the menu's claim reads it: no context, or an HTTP 404, is the service saying no
        known = met is None or (isinstance(met, urllib.error.HTTPError) and met.code == 404)
        return {"code": "not_recognized" if known else "could_not_verify"}
    except Exception:
        return {"code": "could_not_verify"}
    if not isinstance(verified, dict) or str(verified.get("product", "")).lower() not in slugs:
        return {"code": "not_recognized"}
    entry = {
        "email_masked": verified.get("email_masked", ""),
        "activated_at": verified.get("activated_at", ""),
        "capabilities": verified.get("capabilities", []),
    }
    try:
        with _identity_locked(_CLAIM_WAIT, create=True):
            held = read_codes().get(slug)  # again, under the lock: an unclaim in the meantime is not to be undone
            if not held:
                return {"code": "no_activation_code"}
            if held != checked:
                return {"code": "busy"}  # the buyer claimed again with another code: what was checked isn't what is held
            data = _read_identity_file(strict=True, write_back=False)
            before = data["products"].get(slug)
            record = dict(entry)
            if isinstance(before, dict) and isinstance(before.get("shard"), str) and before["shard"] and not _keyring_code(slug):
                record["shard"] = before["shard"]  # the KeyRing never got this code: the file holds the only copy, so it stays
            data["products"][slug] = record
            _write_identity_file(data)
    except IdentityBusy:
        return {"code": "busy"}
    except Exception:
        return {"code": "claims_unreadable"}  # the claims or the KeyRing couldn't be read, or the entry couldn't be written
    return {"code": None, "product": slug, **entry}


def claimed_plugins(report=None) -> set[str] | None:
    """The plugin of each product a licence claimed here is for, or None when the claims can't be read (a KeyRing store
    a newer KeyRing wrote, say), which is not the same as none claimed. A slug no product has is left out. The gateway
    and the menu page's pipeline both ask it. Nothing is written back to identity.json. ``report`` is called with the
    error that made the claims unreadable, so each caller can say so in its own words; the error's text is never logged
    here, as it can quote what it was handed."""
    try:
        claimed = load_all_identities(write_back=False)
    except Exception as e:
        if report is not None:
            report(e)
        return None
    from coreforged_mcp.cfmcp_product_install import product_for
    return {product.plugin for product in map(product_for, claimed) if product is not None}


def verify_shard(shard: str, timeout: float = 15.0) -> dict:
    """Verify a shard against the remote endpoint.

    Returns the response dict on success. Raises ValueError with a
    human-readable message on failure.
    """
    payload = json.dumps({"shard": shard}).encode("utf-8")
    req = urllib.request.Request(
        VERIFY_ENDPOINT,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            try:
                body = json.loads(e.read().decode("utf-8"))
                err = body.get("error", "shard_not_found")
            except Exception:
                err = "shard_not_found"
            raise ValueError(f"This Activation code is not recognized ({err}).")
        raise ValueError(f"Verification failed (HTTP {e.code}).")
    except urllib.error.URLError as e:
        raise ValueError(f"Could not reach verification server: {e.reason}")
    except Exception as e:
        raise ValueError(f"Verification failed: {e}")

    if not body.get("valid"):
        raise ValueError(
            body.get("error", "This Activation code is not recognized.")
        )

    return body


def _claim_refusal(e: Exception) -> ValueError:
    """claim's words for a store it can't use: found so by its own read of the store, or by the writer's read under
    the store's lock just after it."""
    if getattr(e, "needs_gateway_update", False):
        # A newer KeyRing wrote it: the remedy is the update, never a fresh store.
        return ValueError(
            f"KeyRing store at {KEYRING_SECRETS_PATH} cannot be used: {e}. "
            f"Refusing to touch it -- nothing was changed."
        )
    return ValueError(
        f"KeyRing store at {KEYRING_SECRETS_PATH} could not be read ({e}). "
        f"Refusing to touch it -- nothing was changed. Run 'coreforged-mcp "
        f"health' to check the store, or back it up and remove it to start fresh."
    )


def _unclaim_refusal(e: Exception) -> ValueError:
    """unclaim's words for the same."""
    if getattr(e, "needs_gateway_update", False):
        return ValueError(
            f"KeyRing store at {KEYRING_SECRETS_PATH} cannot be used: {e}. "
            f"Refusing to modify it -- nothing was changed."
        )
    return ValueError(
        f"KeyRing store at {KEYRING_SECRETS_PATH} could not be read ({e}). "
        f"Refusing to modify it -- nothing was changed."
    )


def _store_shard_on_keyring(shard: str, product: str):
    """Write an identity shard into the keyring's encrypted store (per-product).

    Raises ValueError if an existing store can't be read. Callers must treat
    that as a hard refusal -- never fall through and write identity.json as if
    this succeeded. A store that fails to decrypt must never be silently
    treated as empty and overwritten; the broad except
    here is deliberate so this refuses the same way regardless of whether the
    real crypto module or a test's stand-in raised (StoreDecryptError,
    json.JSONDecodeError, or anything else). The writer's own read under the
    store's lock is refused the same way.
    """
    try:
        from coreforged_mcp.plugins.keyring.cfkr_crypto import decrypt_store, not_written_message, update_store
    except ImportError as e:
        # The KeyRing alone keeps the code (S-40), so a claim with no KeyRing to keep it claims nothing.
        # DRAFT: his yes
        raise ValueError("The KeyRing could not keep your Activation code, so nothing was claimed. "
                         "Write to corporate@coreforged.com.") from e

    # The store is read first only to refuse one that can't be used, with the words below. The write itself
    # hands the writer just the four identity keys: it re-reads the store under its lock and changes nothing
    # else, so a key another KeyRing writer added or renewed meanwhile is kept.
    if os.path.exists(KEYRING_SECRETS_PATH):
        with open(KEYRING_SECRETS_PATH, encoding="utf-8") as f:
            raw = f.read()
        try:
            secrets = decrypt_store(raw)
        except Exception as e:
            raise _claim_refusal(e) from e
        if not isinstance(secrets, dict):
            raise ValueError(
                f"KeyRing store at {KEYRING_SECRETS_PATH} does not hold the expected "
                f"data. Refusing to touch it -- nothing was changed."
            )

    try:
        update_store(KEYRING_SECRETS_PATH, {
            f"identity-shard-{product}": shard,
            f"identity-product-{product}": product,
            # Keep legacy keys pointing to most recently claimed product for backward compat
            "identity-shard": shard,
            "identity-product": product,
        })
    except OSError as e:
        # A replace still refused after update_store's retries, or a folder that can't be written: the owner is
        # told what `keyring add` tells them, and claim writes no identity.json.
        raise ValueError(not_written_message(KEYRING_SECRETS_PATH, e)) from None
    except ValueError:
        raise  # the writer's own refusal, in its own words (another KeyRing process kept the lock)
    except Exception as e:
        # The writer reads the store again under its lock and can refuse it there although the read above passed:
        # it stopped being text or decrypting, or a newer KeyRing wrote it, in between.
        raise _claim_refusal(e) from e


def _remove_shard_from_keyring(product: str | None = None):
    """Remove identity shard(s) from the keyring store."""
    try:
        from coreforged_mcp.plugins.keyring.cfkr_crypto import decrypt_store, not_written_message, update_store
    except ImportError:
        return False

    if not os.path.exists(KEYRING_SECRETS_PATH):
        return False

    with open(KEYRING_SECRETS_PATH, encoding="utf-8") as f:
        raw = f.read()
    try:
        secrets = decrypt_store(raw)
    except Exception as e:
        raise _unclaim_refusal(e) from e

    # The names this removal chooses, from what the read above found. The write hands the writer those names
    # and nothing else, so a key another KeyRing writer added or renewed since the read is kept.
    names = set()
    if product:
        names.update(key for key in (f"identity-shard-{product}", f"identity-product-{product}") if key in secrets)
        # If removing the product that legacy keys point to, clear legacy too
        if secrets.get("identity-product") == product:
            names.update(key for key in ("identity-shard", "identity-product") if key in secrets)
    else:
        # Remove all identity keys
        names.update(k for k in secrets if k.startswith("identity-shard") or k.startswith("identity-product"))

    if names:
        try:
            update_store(KEYRING_SECRETS_PATH, remove=sorted(names))
        except OSError as e:
            raise ValueError(not_written_message(KEYRING_SECRETS_PATH, e)) from None
        except ValueError:
            raise
        except Exception as e:
            raise _unclaim_refusal(e) from e  # the writer's read under the lock refused the store, as in claim
    return bool(names)


def _load_shards_from_keyring() -> dict[str, tuple[str, str]]:
    """Load all per-product shards from the keyring. Returns {slug: (shard, product)}."""
    try:
        from coreforged_mcp.plugins.keyring.cfkr_crypto import decrypt_store
    except ImportError:
        return {}

    if not os.path.exists(KEYRING_SECRETS_PATH):
        return {}

    try:
        with open(KEYRING_SECRETS_PATH, encoding="utf-8") as f:
            secrets = decrypt_store(f.read())
    except Exception as e:
        if getattr(e, "needs_gateway_update", False):
            # A newer KeyRing wrote the store. {} would read as "no license shard here" and send the buyer
            # to claim again; say what is true. Callers that show a result catch it.
            raise
        return {}

    result = {}
    # Collect per-product keys (identity-shard-{slug})
    for key, value in secrets.items():
        if key.startswith("identity-shard-") and value:
            slug = key[len("identity-shard-"):]
            product = secrets.get(f"identity-product-{slug}", slug)
            result[slug] = (value, product)

    # Fallback: legacy single-product keys
    if not result:
        shard = secrets.get("identity-shard", "")
        product = secrets.get("identity-product", "")
        if shard and product:
            result[product] = (shard, product)

    return result


def claim(shard: str) -> dict:
    """Verify and store an identity shard.

    Adds to the multi-product identity — does not overwrite other products. The code goes to the KeyRing's store alone
    (S-40); identity.json keeps the product, the masked email, the time and the capabilities.
    Returns the identity dict that was stored, which carries no code.
    Raises ValueError if the shard is invalid, if identity.json exists but can't
    be read, or if the keyring's existing store can't be read. Both reads happen
    BEFORE anything is written, so a bad file refuses the whole claim instead of
    leaving identity.json saying "claimed" while the keyring never got the shard,
    or replacing an unreadable identity.json and dropping the other products in it.
    """
    result = verify_shard(shard)
    slug = result.get("product", "unknown")

    entry = {
        "email_masked": result.get("email_masked", ""),
        "activated_at": result.get("activated_at", ""),
        "capabilities": result.get("capabilities", []),
    }

    try:
        with _identity_locked(_CLAIM_WAIT, create=True):  # from the read to the swap: no other claim or move writes between
            file_data = _read_identity_file(strict=True, write_back=False)
            _store_shard_on_keyring(shard, slug)

            file_data["products"][slug] = entry
            _write_identity_file(file_data)
    except IdentityBusy:
        # DRAFT: his yes
        raise ValueError("Your Activation codes are being changed just now (another claim, an unclaim, or the move of a code "
                         "onto the KeyRing), so nothing was claimed. Try again in a moment, or write to "
                         "corporate@coreforged.com.") from None
    migrate_codes_to_keyring()  # the store takes writes: a code an older claim left in the file for another product leaves it

    return {**entry, "product": slug}


def unclaim(product: str | None = None) -> bool:
    """Remove identity. If product given, removes only that product. Otherwise removes all.

    Returns True if any identity existed. The shard comes off the KeyRing first: a store that refuses the write (one a
    newer KeyRing wrote, a replace the OS keeps refusing) raises before anything else has changed, so identity.json
    and the ring never end up split, one saying claimed and the other not.
    """
    try:
        with _identity_locked(_CLAIM_WAIT):
            existed = _remove_shard_from_keyring(product)

            if os.path.isfile(IDENTITY_FILE):
                if product:
                    file_data = _read_identity_file()
                    if product in file_data.get("products", {}):
                        del file_data["products"][product]
                        _write_identity_file(file_data)
                        existed = True
                else:
                    os.remove(IDENTITY_FILE)
                    existed = True
    except IdentityBusy:
        # DRAFT: his yes
        raise ValueError("Your Activation codes are being changed just now (a claim, another unclaim, or the move of a code "
                         "onto the KeyRing), so nothing was removed. Try again in a moment, or write to "
                         "corporate@coreforged.com.") from None

    return existed


_PRODUCT_DISPLAY = {
    "coreforgedmcp-keyring": "CoreforgedMCP KeyRing",
    "keyring": "CoreforgedMCP KeyRing",
    "coreforgedmcp": "CoreforgedMCP",
    "digital-analytics-manager": "Digital Analytics Manager",
    "coreforgedmcp-digital-analytics": "Digital Analytics Manager",
    "paid-media-manager": "Paid Media Manager",
    "coreforgedmcp-paid-media": "Paid Media Manager",
    "engine-optimization-manager": "Engine Optimization Manager",
    "coreforgedmcp-eom": "Engine Optimization Manager",
    "business-plan-builder": "Business Plan Builder",
    "coreforgedmcp-business-plan": "Business Plan Builder",
    "financial-foundation": "Financial Foundation",
    "coreforgedmcp-financial-foundation": "Financial Foundation",
}


def _friendly_product(slug: str) -> str:
    """Map a product slug to its display name."""
    return _PRODUCT_DISPLAY.get(slug.lower(), slug.replace("-", " ").title())


def format_identity_line(identity: dict | None) -> str:
    """One-line identity summary for status display."""
    if identity is None:
        return "Not registered (run 'coreforged-mcp claim' to register)"
    email = identity.get("email_masked", "unknown")
    product = _friendly_product(identity.get("product", "unknown"))
    return f"Registered to: {email} — {product}"


def format_all_identities_line() -> str:
    """Multi-line identity summary showing all registered products."""
    try:
        products = load_all_identities()
    except Exception as e:
        if not getattr(e, "needs_gateway_update", False):
            raise
        return f"could not be read: {e}"
    if not products:
        return "Not registered (run 'coreforged-mcp claim' to register)"
    lines = []
    for slug, entry in products.items():
        email = entry.get("email_masked", "unknown")
        display = _friendly_product(slug)
        lines.append(f"  {display}: {email}")
    return "Registered products:\n" + "\n".join(lines)
