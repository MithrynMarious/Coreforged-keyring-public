#!/usr/bin/env python3
"""Guidebook decoder — decrypts Layer 3 sections using a customer's identity shard.

This tool ships alongside .guidebook files. Any AI agent (Claude, Codex, Gemini) can
call it with the customer's shard to read the encrypted AI-Assisted sections.

Usage:
    python cfmcp_guidebook_decode.py <file.guidebook> <activation-code> <product_slug>
    python cfmcp_guidebook_decode.py <file.guidebook> --auto  # reads the Activation code from your KeyRing

Output goes to stdout (cleartext is never written to disk). The agent reads it, walks the
customer through setup, and the cleartext disappears when the conversation ends.

With --auto and more than one product claimed, the guide is decoded as the product whose shard opens it.

Key derivation matches the download service's encoder: SHA-256 of shard + ":" + product_slug.

A v3 file (GUIDEBOOK-FORMAT: afm-journey v3) is AES-256-GCM instead, under keys HKDF-SHA256 derives from the shard and
the product slug, and its KEY-CHECK line names the claimed product that opens it without decrypting anything.
"""

import argparse
import base64
import glob
import hashlib
import hmac
import json
import os
import re
import shutil
import struct
import sys
import time
from coreforged_mcp.cfmcp_errors import tool_error  # one shape for every failure


CIPHERTEXT_OPEN = re.compile(r"<!--\s*CIPHERTEXT:(\d+)\s*-->")
CIPHERTEXT_CLOSE = re.compile(r"<!--\s*/CIPHERTEXT:(\d+)\s*-->")
WATERMARK_PATTERN = re.compile(r"<!--\s*WATERMARK:\s*\w+\s*-->")
ENCRYPT_OPEN = re.compile(r"<!--\s*ENCRYPTED:\s*shard-required\s*-->")
ENCRYPT_CLOSE = re.compile(r"<!--\s*/ENCRYPTED\s*-->")

# Whole-file envelope the product download's per-buyer encoder emits
# for a product's guide (when it has no inline ENCRYPTED markers) and every journey/*.md file:
# the ENTIRE source is the one ciphertext section, wrapped in a fixed preamble/postamble.
# Matching this exactly lets decode_guide() return pure original bytes instead of the
# generic per-line pass leaving the wrapper comments behind as residue.
WHOLE_FILE_ENVELOPE = re.compile(
    r"\A<!-- GUIDEBOOK-FORMAT: afm-journey v2 -->\n"
    r"<!-- ENCRYPTED: shard-required -->\n"
    r"<!-- Source: [^\n]* -->\n"
    r"<!-- CIPHERTEXT:1 -->\n"
    r"(?P<ciphertext>.*?)\n"
    r"<!-- /CIPHERTEXT:1 -->\n"
    r"<!-- WATERMARK:\s*\w+\s*-->\n"
    r"<!-- /ENCRYPTED -->\s*\Z",
    re.DOTALL,
)

# The v3 whole-file envelope: v2's eight lines with a KEY-CHECK line added, and one AES-256-GCM blob (base64url with its
# '=' padding, of nonce, ciphertext and tag) where v2 has its token. It is strict about its content and tolerates
# exactly two things a save does to a file: CRLF line endings and a leading BOM. The class at the end is spelled out
# because Python and JavaScript disagree on whether U+FEFF is whitespace. The KEY-CHECK line also keeps
# WHOLE_FILE_ENVELOPE from matching a v3 file, whatever its first line says.
WHOLE_FILE_ENVELOPE_V3 = re.compile(
    r"\A\ufeff?<!-- GUIDEBOOK-FORMAT: afm-journey v3 -->\r?\n"
    r"<!-- ENCRYPTED: shard-required -->\r?\n"
    r"<!-- Source: (?P<source>[^\r\n]+?) — whole-file encrypted for per-buyer delivery -->\r?\n"
    r"<!-- KEY-CHECK: (?P<key_check>[0-9a-f]{64}) -->\r?\n"
    r"<!-- CIPHERTEXT:1 -->\r?\n"
    r"(?P<blob>[A-Za-z0-9_-]+={0,2})\r?\n"
    r"<!-- /CIPHERTEXT:1 -->\r?\n"
    r"<!-- WATERMARK: (?P<watermark>[0-9a-f]{16}) -->\r?\n"
    r"<!-- /ENCRYPTED -->[ \t\r\n]*\Z"
)

# How a v3 file is keyed: HKDF-SHA256 over the shard string as stored, under one salt and two info strings, one for the
# AES-256-GCM key and one for the key check, each followed by the product slug. The two strings share their first 20
# bytes, "coreforged-guide-v3:", and the labels after them, "aead-key" and "key-check", differ at their first byte.
_V3_HKDF_SALT = b"coreforged-guide-v3"
_V3_INFO_AEAD_KEY = b"coreforged-guide-v3:aead-key:"
_V3_INFO_KEY_CHECK = b"coreforged-guide-v3:key-check:"
_V3_NONCE_LEN, _V3_TAG_LEN = 12, 16
# fernet_decrypt's text for a signature that doesn't verify, word for word: every way a v3 file fails to open says it.
_V3_FAILED = "Decryption failed — wrong shard or corrupted file."

# The guide files the per-buyer encoder targets: a guide name at the tree root, or
# anything under journey/. A guide name, compared without regard to case, is GUIDE.md,
# a product's <Product>_Guide.md, or one of the stage family RefinedWisdom<N>.md, which
# may carry a <Product>_ in front and may leave out the number. The products ship
# DAM_RefinedWisdom1.md, PMM_RefinedWisdom1.md and CFKR_RefinedWisdom1.md (stage 1 of
# each guide's path); the other names are the ones earlier downloads carry, and they
# still open. Every accepted name is in these two, so a rename is a change here and in
# its tests; the download's encoder has to encrypt a name before a guide ships under it.
# Used by decode_path() to decide which files in an unzipped product directory are
# candidates for decryption, without having to hardcode a product's exact file list.
GUIDE_FILE_NAMES = frozenset({"guide.md", "keyring_guide.md", "dam_guide.md", "pmm_guide.md"})  # lowercase
GUIDE_STAGE_NAME = re.compile(r"^(?:[A-Za-z0-9-]+_)?RefinedWisdom\d*\.md$", re.IGNORECASE | re.ASCII)
GUIDE_FILE_PREFIX = "journey" + os.sep



class ScanRefused(Exception):
    """decode_path()'s directory walk refused to proceed.

    Raised instead of silently walking an unbounded tree: a no---path `claim`
    defaults to the current directory, and if that happens to be the buyer's
    home directory (or a drive/filesystem root), an unrestricted recursive walk
    can run for tens of thousands of entries and reach into installed packages.
    Callers (cfmcp_cli.py) catch this and tell the user to pass --path at the folder
    they actually mean.
    """


# Bounds for the directory walk in _decode_dir_in_place. A legitimate unzipped
# product folder (its guide + a shallow journey/ directory) never comes close to
# either limit; a home directory or repo root does almost immediately.
_MAX_SCAN_DEPTH = 3
_MAX_SCAN_ENTRIES = 2000

_SITE_PACKAGES_MARKERS = ("site-packages", "dist-packages")


def _is_unsafe_scan_root(path: str) -> bool:
    """Is `path` too broad to walk recursively looking for guide files?

    Catches the home directory itself and filesystem/drive roots -- the "ran
    claim from ~ and it tried to walk the whole disk" failure mode. A
    legitimate unzipped product folder is never one of these.
    """
    norm = os.path.normpath(os.path.abspath(path))
    home = os.path.normpath(os.path.expanduser("~"))
    if norm == home:
        return True
    drive, tail = os.path.splitdrive(norm)
    if tail in (os.sep, "", "\\", "/"):
        return True  # drive root (C:\) or POSIX root (/)
    return False


def _under_site_packages(path: str) -> bool:
    """Does `path` pass through a site-packages/dist-packages directory?

    Guards against the walk reaching an installed package's own bundled guide
    templates and "decrypting" (or rewriting) them in place -- they belong to
    the install, not to the buyer's unzipped product folder.
    """
    parts = {p.lower() for p in os.path.normpath(path).split(os.sep)}
    return any(marker in parts for marker in _SITE_PACKAGES_MARKERS)


def _is_guide_name(name: str) -> bool:
    """Is ``name`` one a guide may have at the tree root, in any case (GUIDE_FILE_NAMES, GUIDE_STAGE_NAME)?"""
    return name.isascii() and (name.lower() in GUIDE_FILE_NAMES or GUIDE_STAGE_NAME.fullmatch(name) is not None)


def _is_guide_candidate(rel_path: str) -> bool:
    """Does this path (relative to the scan root) match the known guide shape?

    Mirrors the shape the product download's encoder targets:
    a guide name at the root (_is_guide_name), or any .md under GUIDE_FILE_PREFIX
    (journey/), or a raw guidebook extension. Restricting the walk to these
    candidates is what keeps a no---path `claim` from treating every .md file
    under the scan root as fair game.
    """
    norm = rel_path.replace("\\", "/")
    base = os.path.basename(norm)
    if "/" not in norm and _is_guide_name(norm):
        return True
    prefix = GUIDE_FILE_PREFIX.replace("\\", "/")
    if norm.startswith(prefix) and base.endswith(".md"):
        return True
    if base.endswith((".guidebook", ".gbk", ".seidrbook")):
        return True
    return False


def derive_key(shard: str, product_slug: str) -> bytes:
    """Must match the download service's encoder exactly."""
    raw = hashlib.sha256(f"{shard}:{product_slug}".encode("utf-8")).digest()
    return base64.urlsafe_b64encode(raw)


class _DecodeFailure(ValueError):
    """A failure in this module's own words: the one kind whose sentence a decoded guide shows."""


def fernet_decrypt(token: bytes, key: bytes) -> bytes:
    """Fernet-compatible decryption using XOR-with-hash stream cipher."""
    decoded_key = base64.urlsafe_b64decode(key)
    signing_key = decoded_key[:16]
    encryption_key = decoded_key[16:]

    raw = base64.urlsafe_b64decode(token)
    payload = raw[:-32]
    sig = raw[-32:]

    expected = hmac.new(signing_key, payload, hashlib.sha256).digest()
    if not hmac.compare_digest(sig, expected):
        raise _DecodeFailure("Decryption failed — wrong shard or corrupted file.")

    iv = payload[9:25]
    ciphertext = payload[25:]

    ct_hash = hashlib.sha256(encryption_key + iv).digest()
    padded = bytes(
        a ^ b
        for a, b in zip(ciphertext, (ct_hash * ((len(ciphertext) // 32) + 1))[: len(ciphertext)])
    )

    pad_len = padded[-1]
    return padded[:-pad_len]


def derive_keys_v3(shard: str, product_slug: str) -> tuple[bytes, bytes]:
    """(AES-256-GCM key, key check) for one shard and product: two 32-byte HKDF-SHA256 outputs over the shard string as
    stored. The two come from info strings that share their first 20 bytes and differ at the first byte of the label
    after them (aead-key, key-check), so knowing the key check, which a v3 file carries in its KEY-CHECK line, tells
    nothing of the key. Must match the download service's encoder exactly."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    ikm, product = shard.encode("utf-8"), product_slug.encode("utf-8")

    def derive(info: bytes) -> bytes:
        return HKDF(algorithm=hashes.SHA256(), length=32, salt=_V3_HKDF_SALT, info=info + product).derive(ikm)

    return derive(_V3_INFO_AEAD_KEY), derive(_V3_INFO_KEY_CHECK)


def _aad_v3(product_slug: str, source: str, key_check: str, watermark: str) -> bytes:
    """What GCM authenticates besides the ciphertext: the product and the header values, a line each, every line ending
    in LF. A changed Source, KEY-CHECK or WATERMARK line, or the file read as another product's, fails the tag. They are
    the values parsed from the header, not its line bytes, which is why a CRLF save and a BOM change nothing."""
    return (
        "GUIDEBOOK-FORMAT: afm-journey v3\n"
        f"Product: {product_slug}\n"
        f"Source: {source}\n"
        f"KEY-CHECK: {key_check}\n"
        f"WATERMARK: {watermark}\n"
    ).encode("utf-8")


def _v3_key_check_matches(key_check: str, shard: str, product_slug: str) -> bool:
    """Is ``key_check``, the 64 hex characters of a v3 file's KEY-CHECK line, the one this shard and product derive?
    Nothing is decrypted: the key check is a separate HKDF output from the AES key, so this is how the file says whose
    it is, and exactly one shard and product can match it."""
    return hmac.compare_digest(derive_keys_v3(shard, product_slug)[1].hex(), key_check)


def _v3_blob(blob: str) -> bytes | None:
    """The bytes of a v3 blob, or None if it isn't padded base64url holding at least a nonce and a tag."""
    if len(blob) % 4:
        return None
    try:
        raw = base64.b64decode(blob, altchars=b"-_", validate=True)
    except ValueError:
        return None
    return raw if len(raw) >= _V3_NONCE_LEN + _V3_TAG_LEN else None


def decrypt_whole_file_v3(source: str, shard: str, product_slug: str) -> bytes:
    """The cleartext of the v3 whole-file envelope ``source`` for this shard and product, as the bytes that were locked.

    Raises ValueError("Decryption failed — wrong shard or corrupted file."), the text fernet_decrypt raises for a
    signature that doesn't verify, whichever way the file fails to open: text that isn't a v3 envelope, a blob that
    isn't base64url of a nonce, ciphertext and tag, a KEY-CHECK line that is another shard's or product's, or a tag
    that fails. They are tried in that order, and AES-GCM runs only once the key check has passed. derive_keys_v3
    derives both keys together, so the key check computes the AES key as well and drops it.
    """
    envelope = WHOLE_FILE_ENVELOPE_V3.match(source)
    if not envelope:
        raise _DecodeFailure(_V3_FAILED)
    raw = _v3_blob(envelope.group("blob"))
    if raw is None or not _v3_key_check_matches(envelope.group("key_check"), shard, product_slug):
        raise _DecodeFailure(_V3_FAILED)
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    aad = _aad_v3(product_slug, envelope.group("source"), envelope.group("key_check"), envelope.group("watermark"))
    try:
        return AESGCM(derive_keys_v3(shard, product_slug)[0]).decrypt(raw[:_V3_NONCE_LEN], raw[_V3_NONCE_LEN:], aad)
    except InvalidTag:
        raise _DecodeFailure(_V3_FAILED) from None


def _parse_identity_data(data: dict) -> tuple[str, str] | None:
    """Extract (shard, product) from identity.json's content.

    Understands both the legacy flat format ({"shard": ..., "product": ...})
    and the migrated multi-product layout cfmcp_identity.py writes today
    ({"products": {slug: {"shard": ...}, ...}}) — picking the first registered
    product, matching identity.load_identity()'s own backward-compat choice.
    Without this, a buyer whose keyring write didn't happen (crypto import
    unavailable, or the store was refused as unreadable) has ONLY the
    multi-product file, and decode/auto-decode couldn't find their identity
    even though claim() reported success.
    """
    products = data.get("products")
    if isinstance(products, dict) and products:
        slug = next(iter(products))
        shard = products[slug].get("shard", "")
        if shard:
            return shard, slug
        return None

    shard = data.get("shard", "")
    product = data.get("product", "")
    if shard and product:
        return shard, product
    return None


def _load_identity_file() -> tuple[str, str] | None:
    """(code, product) for the first code identity.json still holds, or None: what an older claim left that hasn't moved onto
    the KeyRing yet. identity.json's own reading is cfmcp_identity's (file_codes)."""
    from coreforged_mcp.cfmcp_identity import file_codes
    return next(((code, slug) for slug, code in file_codes().items()), None)


def load_auto_identity() -> tuple[str, str] | None:
    """(code, product) the decoder uses when it is given none: the first product claimed, as cfmcp_identity.load_identity()
    chooses, read through cfmcp_identity.read_codes, the one place the code is read."""
    from coreforged_mcp.cfmcp_identity import read_codes
    codes = read_codes()
    if not codes:
        return None
    slug = next(iter(codes))
    return codes[slug], slug


# What `coreforged-mcp decode` and the decoder run by itself say, on stderr, when they used identity.json
# because a newer KeyRing wrote the store. One line.
NEWER_STORE_NOTE = ("Note: a newer KeyRing wrote the KeyRing store, so this used the Activation code saved in identity.json "
                    "(update the gateway to read the store).")


def load_auto_identity_past_a_newer_store() -> tuple[tuple[str, str] | None, Exception | None]:
    """load_auto_identity, except that a store a newer KeyRing wrote doesn't stop it. claim wrote the same shard
    to identity.json beside the store, and a buyer's shard never changes (Invariant 1), so identity.json answers.
    Returns (identity, the newer-store error): the error is None unless the store couldn't be read for that
    reason, and the identity is None when nothing answers. Any other failure is load_auto_identity's own."""
    try:
        return load_auto_identity(), None
    except Exception as e:
        if not getattr(e, "needs_gateway_update", False):
            raise
        return _load_identity_file(), e


def identity_file_choices() -> list[tuple[str, str]]:
    """(code, product) for every code identity.json still holds, the most recently claimed first, or [].

    The file keeps its products in the order they were claimed. A product whose code has moved onto the KeyRing is left out.
    """
    from coreforged_mcp.cfmcp_identity import file_codes
    return [(code, slug) for slug, code in reversed(list(file_codes().items()))]


def claimed_records() -> tuple[list[tuple[str, str]], Exception | None]:
    """(shard, product) for every product claimed on this machine, and the error when a newer KeyRing's store kept the
    store's names from being read.

    Each product has its own shard, so each has one record: identity.json's per-product records and the KeyRing store's
    per-product names, merged by cfmcp_identity.read_codes(). The pair claim also writes for
    gateways up to 1.3.0, which names whichever product was claimed last, is not one of them. Which record decodes a guide
    is the guide's to say (pick_identity_for), so the order here, the order of claiming, decides nothing but which record a
    failure is reported with. With a store a newer KeyRing wrote, the store's names can't be read and identity.json
    answers alone. Nothing is written: a legacy identity.json is read as it is, not migrated.
    """
    from coreforged_mcp.cfmcp_identity import load_all_identities
    try:
        products = load_all_identities(write_back=False)
    except Exception as e:
        if not getattr(e, "needs_gateway_update", False):
            raise
        return list(reversed(identity_file_choices())), e
    return records_of(products), None


def records_of(products: dict) -> list[tuple[str, str]]:
    """(shard, product) for each of load_all_identities()'s products that has a shard, in its order."""
    return [(entry["shard"], slug) for slug, entry in products.items()
            if isinstance(entry, dict) and isinstance(entry.get("shard"), str) and entry["shard"]]


def _first_ciphertext(source: str) -> str | None:
    """The first encrypted section of ``source``: the whole-file envelope's, else the first CIPHERTEXT block's."""
    whole_file = WHOLE_FILE_ENVELOPE.match(source)
    if whole_file:
        return whole_file.group("ciphertext").strip()
    lines, inside = [], False
    for line in source.split("\n"):
        if not inside:
            inside = bool(CIPHERTEXT_OPEN.search(line))
        elif CIPHERTEXT_CLOSE.search(line):
            return "".join(lines).strip()
        else:
            lines.append(line)
    return None


def _key_opens(ciphertext: str, key: bytes) -> bool:
    """Does ``key`` open ``ciphertext``? Only the signature is checked, the first thing fernet_decrypt checks, so the
    answer comes without decrypting anything. Every section is signed with its product's key, so one key opens it."""
    try:
        raw = base64.urlsafe_b64decode(ciphertext.encode("ascii"))
        signing_key = base64.urlsafe_b64decode(key)[:16]
    except (ValueError, TypeError):
        return False
    if len(raw) <= 32:
        return False
    return hmac.compare_digest(raw[-32:], hmac.new(signing_key, raw[:-32], hashlib.sha256).digest())


def _opener(source: str, choices: list[tuple[str, str]]) -> tuple[str, str] | None:
    """The (shard, product) among ``choices`` whose key opens the first encrypted section of ``source``, or None when
    none does or the text has no encrypted section. Nothing is decrypted, printed or written, and the order of
    ``choices`` can't change the answer. A v3 file is one section, and the choice that opens it is the one whose key
    check its KEY-CHECK line holds."""
    whole_file_v3 = WHOLE_FILE_ENVELOPE_V3.match(source)
    if whole_file_v3:
        for shard, product_slug in choices:
            if _v3_key_check_matches(whole_file_v3.group("key_check"), shard, product_slug):
                return shard, product_slug
        return None
    ciphertext = _first_ciphertext(source)
    if ciphertext:
        for shard, product_slug in choices:
            if _key_opens(ciphertext, derive_key(shard, product_slug)):
                return shard, product_slug
    return None


def pick_identity_for(source: str, choices: list[tuple[str, str]]) -> tuple[str, str]:
    """The (shard, product) among ``choices`` whose key opens the first encrypted section of ``source``: the product it
    is a guide for. The first choice when none opens it, or when the text has no encrypted section, so what decode does
    then, and says, is what it does for any wrong shard. Nothing is printed here, and no section is decoded."""
    return _opener(source, choices) or choices[0]


_NOT_DECODED = "The guide could not be decoded ({fault})."
_NOT_READ = "The guide could not be read ({fault})."


def _for_the_buyer(text: str) -> str:
    """A failure's text as the buyer reads it. The sentence the decoders raise, "Decryption failed — wrong shard or
    corrupted file.", is the one the shared v3 vectors pin in both repos, so it stays as it is where it is raised and is
    worded for the buyer here, where it is printed."""
    return text.replace("wrong shard or corrupted file", "wrong Activation code or corrupted file")


_FAILED_OPENING = "Decryption failed — "


def _whole_file_reason(e: BaseException) -> str:
    """The reason the whole-file WARNING gives: the decoder's own sentence without its opening "Decryption failed — ", which
    the WARNING's first words already say."""
    return _for_the_buyer(str(e)).rstrip(".").removeprefix(_FAILED_OPENING)


def _failure_words(e: BaseException) -> str:
    """The words a decoded guide shows for a failure: this module's own sentence, raised as _DecodeFailure, with any
    key shape cut, and for anything else only the exception's type, never its text."""
    if isinstance(e, _DecodeFailure):
        from coreforged_mcp.cfmcp_errors import scrub
        return _for_the_buyer(scrub(str(e))) or type(e).__name__
    kind = type(e)
    return kind.__name__ if kind.__module__ == "builtins" else f"{kind.__module__}.{kind.__qualname__}"


def decode_guide(source: str, shard: str, product_slug: str, warn: bool = True) -> str:
    """Decrypt all Layer 3 sections in a .guidebook string. A failure prints its WARNING to stderr unless ``warn`` is False,
    which a caller passes when it will say the file is damaged in its own words.

    Tries the whole-file envelope first (a product's guide and journey/*.md as the per-buyer
    zip ships them — the entire file is one CIPHERTEXT block), v3 before v2. On a
    match this returns the pure original bytes with none of the wrapper comments
    left in. Anything else falls through to the generic per-line pass below, which
    handles inline/partial ENCRYPTED sections mixed with plaintext.
    """
    if WHOLE_FILE_ENVELOPE_V3.match(source):
        # The cleartext is decoded as strict UTF-8 inside this try, as v2's is. A tag that verifies over bytes that are
        # not UTF-8 text therefore fails like any other failure here, and the file is reported as wrong_shard. A new
        # download can't fix that: the guide's own bytes are the problem.
        try:
            return decrypt_whole_file_v3(source, shard, product_slug).decode("utf-8")
        except Exception as e:
            if warn:
                print(
                    f"WARNING: whole-file decryption failed — {_whole_file_reason(e)}. "
                    f"Check that the Activation code and product slug are correct.",
                    file=sys.stderr,
                )
            return f"[DECRYPTION FAILED — whole-file: {_failure_words(e)}]"

    whole_file = WHOLE_FILE_ENVELOPE.match(source)
    if whole_file:
        key = derive_key(shard, product_slug)
        ciphertext_b64 = whole_file.group("ciphertext").strip()
        try:
            cleartext = fernet_decrypt(ciphertext_b64.encode("ascii"), key)
            return cleartext.decode("utf-8")
        except (ValueError, Exception) as e:
            if warn:
                print(
                    f"WARNING: whole-file decryption failed — {_whole_file_reason(e)}. "
                    f"Check that the Activation code and product slug are correct.",
                    file=sys.stderr,
                )
            return f"[DECRYPTION FAILED — whole-file: {_failure_words(e)}]"

    key = derive_key(shard, product_slug)

    lines = source.split("\n")
    output = []
    cipher_buf = []
    in_ciphertext = False
    current_section = None
    decrypted_count = 0
    failed_count = 0

    for line in lines:
        open_match = CIPHERTEXT_OPEN.search(line)
        if open_match and not in_ciphertext:
            in_ciphertext = True
            current_section = open_match.group(1)
            cipher_buf = []
            continue

        close_match = CIPHERTEXT_CLOSE.search(line)
        if close_match and in_ciphertext:
            in_ciphertext = False
            ciphertext_b64 = "".join(cipher_buf).strip()

            try:
                cleartext = fernet_decrypt(ciphertext_b64.encode("ascii"), key)
                output.append(cleartext.decode("utf-8"))
                decrypted_count += 1
            except (ValueError, Exception) as e:
                output.append(f"[DECRYPTION FAILED — section {current_section}: {_failure_words(e)}]")
                failed_count += 1

            cipher_buf = []
            current_section = None
            continue

        if WATERMARK_PATTERN.search(line):
            continue

        if in_ciphertext:
            cipher_buf.append(line)
        else:
            output.append(line)

    if in_ciphertext:
        # A CIPHERTEXT section was opened but never closed -- a truncated
        # download or a corrupted file. Report failure instead of silently
        # dropping the unterminated section's content: without this, `output`
        # ends here and the buffered lines simply vanish, producing a shorter
        # "successfully decoded" file.
        failed_count += 1
        output.append(
            f"[DECRYPTION FAILED — section {current_section}: unclosed "
            f"CIPHERTEXT marker (truncated or corrupted file)]"
        )

    if failed_count > 0 and warn:
        print(
            f"WARNING: {failed_count} section(s) failed to decrypt. "
            f"Check that the Activation code and product slug are correct.",
            file=sys.stderr,
        )

    return "\n".join(output)


GUIDES_DIR = os.path.join(os.path.expanduser("~"), ".coreforged", "guides")

ENCRYPT_OPEN_ENC = re.compile(r"^\s*<!--\s*ENCRYPTED:\s*shard-required\s*-->\s*$", re.MULTILINE)
ENCRYPT_CLOSE_ENC = re.compile(r"^\s*<!--\s*/ENCRYPTED\s*-->\s*$", re.MULTILINE)


def _fernet_encrypt(data: bytes, key: bytes) -> bytes:
    """Fernet-compatible encryption using XOR-with-hash stream cipher."""
    decoded_key = base64.urlsafe_b64decode(key)
    signing_key = decoded_key[:16]
    encryption_key = decoded_key[16:]
    iv = os.urandom(16)
    timestamp = struct.pack(">Q", int(time.time()))
    pad_len = 16 - (len(data) % 16)
    padded = data + bytes([pad_len] * pad_len)
    ct_hash = hashlib.sha256(encryption_key + iv).digest()
    ciphertext = bytes(
        a ^ b for a, b in zip(padded, (ct_hash * ((len(padded) // 32) + 1))[:len(padded)])
    )
    payload = b"\x80" + timestamp + iv + ciphertext
    sig = hmac.new(signing_key, payload, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(payload + sig)


def encode_guide(source: str, shard: str, product_slug: str) -> str:
    """Encrypt Layer 3 sections in a cleartext guide. Mirrors the download service's encoder."""
    key = derive_key(shard, product_slug)
    fp = hashlib.sha256(f"wm:{shard}:{product_slug}".encode()).hexdigest()[:16]
    lines = source.split("\n")
    output = []
    section_buf = []
    in_encrypted = False
    section_count = 0
    for line in lines:
        if ENCRYPT_OPEN_ENC.search(line) and not in_encrypted:
            in_encrypted = True
            section_buf = []
            output.append(line)
            continue
        if ENCRYPT_CLOSE_ENC.search(line) and in_encrypted:
            in_encrypted = False
            section_count += 1
            cleartext = "\n".join(section_buf).encode("utf-8")
            ct = _fernet_encrypt(cleartext, key)
            output.append(f"<!-- CIPHERTEXT:{section_count} -->")
            output.append(ct.decode("ascii"))
            output.append(f"<!-- /CIPHERTEXT:{section_count} -->")
            output.append(f"<!-- WATERMARK: {fp} -->")
            output.append(line)
            section_buf = []
            continue
        if in_encrypted:
            section_buf.append(line)
        else:
            output.append(line)
    return "\n".join(output)


def _seal_whole_file_v3(data: bytes, shard: str, product_slug: str, source: str, nonce: bytes) -> str:
    """``data`` as a v3 whole-file envelope for this shard and product, sealed under ``nonce``: nine lines joined with LF,
    no trailing newline. The two encoders below are its only callers.

    ``source`` is the file's path inside the zip, as the download writes it. The envelope is written a line at a
    time, so a ValueError refuses a source with a CR, an LF or "-->" in it, a product slug with a CR or an LF in it,
    and either one empty, and a nonce that is not 12 bytes.
    """
    if not product_slug or "\r" in product_slug or "\n" in product_slug:
        raise _DecodeFailure("the product slug can't go into a v3 envelope")
    if not source or "\r" in source or "\n" in source or "-->" in source:
        raise _DecodeFailure("the source path can't go into a v3 envelope")
    if not isinstance(nonce, (bytes, bytearray)) or len(nonce) != _V3_NONCE_LEN:
        raise _DecodeFailure(f"the nonce must be {_V3_NONCE_LEN} bytes")
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    aead_key, key_check = derive_keys_v3(shard, product_slug)
    key_check = key_check.hex()
    watermark = hashlib.sha256(f"wm:{shard}:{product_slug}".encode("utf-8")).hexdigest()[:16]
    sealed = AESGCM(aead_key).encrypt(nonce, data, _aad_v3(product_slug, source, key_check, watermark))
    return "\n".join([
        "<!-- GUIDEBOOK-FORMAT: afm-journey v3 -->",
        "<!-- ENCRYPTED: shard-required -->",
        f"<!-- Source: {source} — whole-file encrypted for per-buyer delivery -->",
        f"<!-- KEY-CHECK: {key_check} -->",
        "<!-- CIPHERTEXT:1 -->",
        base64.urlsafe_b64encode(nonce + sealed).decode("ascii"),
        "<!-- /CIPHERTEXT:1 -->",
        f"<!-- WATERMARK: {watermark} -->",
        "<!-- /ENCRYPTED -->",
    ])


def encode_whole_file_v3(data: bytes, shard: str, product_slug: str, source: str) -> str:
    """``data`` as a v3 whole-file envelope for this shard and product (see _seal_whole_file_v3 for what it refuses).
    Mirrors the download service's production encoder, for tools.

    The nonce is 12 fresh bytes from os.urandom for every file, and no caller can pass one: the key is fixed for a shard
    and product, so a nonce repeated under it breaks AES-GCM.
    """
    return _seal_whole_file_v3(data, shard, product_slug, source, os.urandom(_V3_NONCE_LEN))


def encode_whole_file_v3_for_tests_only(data: bytes, shard: str, product_slug: str, source: str, nonce: bytes) -> str:
    """FOR TESTS ONLY. The cross-language vectors fix their nonces, so the tests need an encoder that takes one. Nothing in
    the package calls this, and a test holds that."""
    return _seal_whole_file_v3(data, shard, product_slug, source, nonce)


def deploy_guides(shard: str, product_slug: str, force: bool = False) -> int:
    """Ensure .gbk/.guidebook files are in ~/.coreforged/guides/ for decoding.

    Returns the number of guidebook files in the folder, whether or not a claimed product's
    key opens them (claim counts the ones that open from auto_decode_guides' results), and
    prints nothing: with none in the folder, claim prints no_guidebooks_message() once it
    knows it decrypted nothing in place either.
    The .gbk file must be downloaded from coreforged.com/download —
    it is encrypted server-side with the customer's shard. The bundled
    guides/keyring/CFKR_RefinedWisdom1.md in the package is redacted (encrypted sections stripped).
    """
    os.makedirs(GUIDES_DIR, exist_ok=True)
    ready = 0

    for fname in sorted(os.listdir(GUIDES_DIR)):
        if fname.endswith((".guidebook", ".gbk", ".seidrbook")):
            ready += 1

    return ready


def no_guidebooks_message() -> str:
    """What claim prints when ~/.coreforged/guides/ holds no guidebook and nothing was decrypted in place."""
    return (
        "\n  No guidebook files found in ~/.coreforged/guides/."
        "\n  Download your encoded guidebook from https://coreforged.com/download"
        "\n  using your Activation code, then place the .gbk file in:"
        f"\n    {GUIDES_DIR}"
        "\n  Then run: coreforged-mcp claim\n"
    )


def auto_decode_guides(shard: str, product_slug: str, choices: list[tuple[str, str]] | None = None) -> list[dict]:
    """Decode all .guidebook/.gbk/.seidrbook files in ~/.coreforged/guides/.

    Returns a list of result dicts with keys: file, status, output. A "wrong_shard" one also has
    "no_claimed_record": True when no claimed record's key opens the file at all (claim names such a file
    and leaves it alone), as against a file whose first section opens and a later one fails.
    Decoded content is written alongside the encrypted file with a .md extension,
    and only for a file whose encrypted sections all parsed and decrypted. A file
    with nothing to decrypt is "not_encrypted"; a cut-off one is "damaged".
    A differing .md already there is kept as <name>.md.bak (see "backup").
    With `choices`, each file is decoded with the claimed record whose key opens it
    (see _decode_whole).
    """
    if not os.path.isdir(GUIDES_DIR):
        return []

    results = []
    for fname in sorted(os.listdir(GUIDES_DIR)):
        if not fname.endswith((".guidebook", ".gbk", ".seidrbook")):
            continue

        src_path = os.path.join(GUIDES_DIR, fname)
        out_path = os.path.join(GUIDES_DIR, fname.rsplit(".", 1)[0] + ".md")

        try:
            with open(src_path, encoding="utf-8", newline="") as f:
                source = f.read()

            decoded, status = _decode_whole(source, shard, product_slug, choices=choices)

            if decoded is None:
                result = {"file": fname, "status": status}
                if status == "wrong_shard":
                    result["hint"] = ("This .gbk was encrypted for a different identity. "
                                      "Re-download from coreforged.com/download with your current Activation code.")
                    # Not a file whose first section opens and a later one fails: no record opens this one at all.
                    if _opener(source, choices if choices is not None else [(shard, product_slug)]) is None:
                        result["no_claimed_record"] = True
                elif status == "damaged":
                    result["hint"] = _DAMAGED_HINT
                results.append(result)
                continue

            backup = _write_decoded_guide(out_path, decoded)

            result = {"file": fname, "status": "decoded", "output": os.path.basename(out_path)}
            if backup:
                result["backup"] = os.path.basename(backup)
            results.append(result)
        except Exception as e:
            results.append(tool_error("internal", _NOT_DECODED.format(fault=type(e).__name__), file=fname, status="error"))

    return results


def _looks_encrypted(text: str) -> bool:
    """Content-based check: does this file have a shard-encrypted section at all?

    Checked by content, not filename, so this works for any product's guide
    layout (not just one guide name + journey/) and never touches a file that's
    already plaintext (LEXICON.md, AGENTS.md, success.html, ...).
    """
    return "ENCRYPTED: shard-required" in text or "CIPHERTEXT:" in text


_DAMAGED_HINT = (
    "The encrypted part of this file is incomplete or damaged, so it was left exactly as it is. If it came in a "
    "kit you unzipped, unzip the kit again into the same folder and replace the files when asked. If it came as a "
    "single file you downloaded, download it again from coreforged.com/download. If it happens again, write to "
    "corporate@coreforged.com."
)


def _section_check(source: str) -> tuple[int, str | None]:
    """How many CIPHERTEXT sections `source` holds, and whether its markers pair up.

    Returns (sections, problem). problem is None when every CIPHERTEXT marker opens
    and closes in order under the same number and every ENCRYPTED marker has its
    closing marker; otherwise it says what is wrong. A file with no CIPHERTEXT marker
    at all is (0, None): there is nothing in it to decrypt. This is the parse
    decode_guide() does, asked as a yes or no, so a file is rewritten only when every
    part of it was read.
    """
    sections = 0
    open_number = None
    encrypted_open = encrypted_close = 0
    for line in source.split("\n"):
        opening = CIPHERTEXT_OPEN.search(line)
        if opening and open_number is None:
            open_number = opening.group(1)
            continue
        closing = CIPHERTEXT_CLOSE.search(line)
        if closing:
            if open_number is None:
                return sections, "a closing CIPHERTEXT marker has no opening one"
            if closing.group(1) != open_number:
                return sections, "a CIPHERTEXT section closes under a different number than it opened"
            open_number = None
            sections += 1
            continue
        if open_number is None:
            if ENCRYPT_OPEN_ENC.search(line):
                encrypted_open += 1
            elif ENCRYPT_CLOSE_ENC.search(line):
                encrypted_close += 1
    if open_number is not None:
        return sections, "a CIPHERTEXT section is never closed"
    if sections and encrypted_open != encrypted_close:
        return sections, "an ENCRYPTED marker has no matching closing marker"
    return sections, None


def _decode_whole(source: str, shard: str, product_slug: str,
                  choices: list[tuple[str, str]] | None = None) -> tuple[str | None, str]:
    """Decrypt `source` for writing back, or say why it must be left alone.

    Returns (cleartext, "decoded") when the envelope parsed complete and every
    section decrypted. Otherwise (None, status): "not_encrypted" (no CIPHERTEXT
    section, so nothing to decrypt), "damaged" (the markers don't pair up: a
    cut-off or corrupted file, or, given `choices`, a later section that the record opening the first one can't decrypt, or
    a v3 file whose key check names a claimed record but whose tag fails) or "wrong_shard" (a section failed to decrypt with
    the code given, or none of `choices` opens the guide).
    Every place that writes decoded text over a file goes through this.

    Given `choices`, the (shard, product) of every product claimed, the file is
    decrypted with the one whose key opens it, in place of shard and
    product_slug. When none opens it, it is "wrong_shard" with no attempt to
    decrypt it, so another product's guide brings no warning.
    """
    v3 = bool(WHOLE_FILE_ENVELOPE_V3.match(source))
    v2_whole_file = bool(WHOLE_FILE_ENVELOPE.match(source)) and not v3
    if v3 or v2_whole_file:
        sections, problem = 1, None
    else:
        sections, problem = _section_check(source)
    if problem:
        return None, "damaged"
    if sections == 0:
        return None, "not_encrypted"
    if choices is not None:
        opener = _opener(source, choices)
        if opener is None:
            return None, "wrong_shard"
        shard, product_slug = opener
    # A guide that will read damaged says so in its own words, so decode_guide's WARNING stays quiet for it: that is every
    # failure given `choices` but a v2 whole-file envelope's, and none a typed code's.
    decoded = decode_guide(source, shard, product_slug, warn=choices is None or v2_whole_file)
    if "[DECRYPTION FAILED" in decoded:
        # Given `choices`, a record opened the guide's first section, or a v3 file's key check named it (the opener
        # above), so what still fails is a guide that isn't whole, not one no code opened: "damaged", which tells the
        # buyer to unzip the kit again. A code the buyer typed (no `choices`) that fails stays "wrong_shard", and so does
        # a v2 whole-file envelope, whose one failure keeps its old words.
        return None, "damaged" if choices is not None and not v2_whole_file else "wrong_shard"
    return decoded, "decoded"


def _atomic_write_text(path: str, text: str) -> None:
    """Write `text` to `path` via temp-file-then-replace.

    A crash or interruption mid-write can truncate a direct open(path, "w");
    writing to a sibling temp file and os.replace()-ing it over the original
    makes the swap atomic on both POSIX and Windows. A symlink is written
    through to the file it names, so the link itself survives. The text's own
    line endings are written as they are (newline=""): on Windows a translating
    write turned each CRLF of a decrypted guide into CR CR LF.
    """
    import tempfile

    path = os.path.realpath(path)
    directory = os.path.dirname(os.path.abspath(path)) or "."
    fd, tmp_path = tempfile.mkstemp(prefix=".guide-decode-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        os.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def _write_decoded_guide(out_path: str, decoded: str) -> str | None:
    """Write a decoded guide beside its .gbk. Returns the backup's path if it kept one.

    An .md already there that differs is not ours to destroy (a note someone wrote,
    or an older decode): its content is kept once as <name>.md.bak before the swap.
    The write is temp-then-replace, so a failure leaves the old file whole.
    """
    kept = None
    if os.path.isfile(out_path):
        try:
            with open(out_path, encoding="utf-8", newline="") as f:
                current = f.read()
        except (OSError, UnicodeDecodeError):
            current = None
        if current == decoded:
            return None
        backup = out_path + ".bak"
        if not os.path.exists(backup):
            shutil.copyfile(out_path, backup)
            kept = backup
    _atomic_write_text(out_path, decoded)
    return kept


def _decode_file_in_place(path: str, shard: str, product_slug: str,
                          choices: list[tuple[str, str]] | None = None) -> dict:
    """Decrypt one file at `path` and overwrite it with the cleartext.

    Returns a result dict shaped like auto_decode_guides()'s entries. The file is
    written only when its envelope parsed complete and every section decrypted
    (see _decode_whole). Anything else leaves it byte for byte as it was: a wrong
    shard can't destroy the only copy of the ciphertext, a cut-off file is not
    shortened, and a cleartext file that merely mentions the marker text (or
    carries a watermark line but no ciphertext) is reported `not_encrypted`
    and not touched. `choices`: as for _decode_whole.
    """
    try:
        with open(path, encoding="utf-8", newline="") as f:  # as the install check reads it, untranslated
            source = f.read()
    except (OSError, UnicodeDecodeError) as e:
        return tool_error("internal", _NOT_READ.format(fault=type(e).__name__), file=path, status="error")

    if not _looks_encrypted(source):
        return {"file": path, "status": "not_encrypted"}

    decoded, status = _decode_whole(source, shard, product_slug, choices=choices)
    if decoded is None:
        result = {"file": path, "status": status}
        if status == "wrong_shard":
            result["hint"] = ("Encrypted for a different Activation code or product. "
                              "Re-download from coreforged.com/download with your current Activation code.")
        elif status == "damaged":
            result["hint"] = _DAMAGED_HINT
        return result

    _atomic_write_text(path, decoded)
    return {"file": path, "status": "decoded", "output": path}


def _guide_candidates(root_dir: str) -> list[tuple[str, str]]:
    """The guide files under root_dir worth decoding, as (full path, path relative to root_dir).

    Bounded to _MAX_SCAN_DEPTH directories deep and _MAX_SCAN_ENTRIES total
    filesystem entries visited, restricted to the known guide filename shape
    (a guide name such as DAM_RefinedWisdom1.md or GUIDE.md, journey/*.md, *.gbk/.guidebook/.seidrbook — see
    _is_guide_candidate), and skips any site-packages/dist-packages subtree and
    any symlink. Raises ScanRefused if the entry cap is exceeded. This only looks:
    nothing is opened for writing, so a refusal leaves every file as it was.
    """
    found = []
    entries_visited = 0
    root_abs = os.path.abspath(root_dir)

    for dirpath, dirnames, filenames in os.walk(root_abs):
        if _under_site_packages(dirpath):
            dirnames[:] = []
            continue

        rel_dir = os.path.relpath(dirpath, root_abs)
        depth = 0 if rel_dir == "." else rel_dir.count(os.sep) + 1
        if depth >= _MAX_SCAN_DEPTH:
            dirnames[:] = []  # still scan this level, just don't descend further

        entries_visited += len(dirnames) + len(filenames)
        if entries_visited > _MAX_SCAN_ENTRIES:
            raise ScanRefused(
                f"'{root_dir}' has more than {_MAX_SCAN_ENTRIES} entries under it — "
                f"refusing to keep scanning, and nothing was changed. Unzip the kit into a folder of its own and "
                f"run `coreforged-mcp decode .` inside it."
            )

        for fname in sorted(filenames):
            rel_path = fname if rel_dir == "." else os.path.join(rel_dir, fname)
            full_path = os.path.join(dirpath, fname)
            if os.path.islink(full_path) or not _is_guide_candidate(rel_path):
                continue
            found.append((full_path, rel_path))
    return found


def _decode_dir_in_place(root_dir: str, shard: str, product_slug: str,
                         choices: list[tuple[str, str]] | None = None) -> list[dict]:
    """Walk root_dir for known guide files and decrypt each in place.

    The walk is bounded and restricted to the known guide filename shape (see
    _guide_candidates). Raises ScanRefused outright for a root that looks like a
    home directory or a filesystem/drive root, and if the entry cap is exceeded.
    The whole walk finishes before the first file is opened for writing, so a
    refusal never leaves a half-decoded folder behind.
    """
    if _is_unsafe_scan_root(root_dir):
        raise ScanRefused(
            f"'{root_dir}' is your home folder or a drive root, which is too broad "
            f"to scan, so nothing was changed. Unzip the kit into a folder of its own and run "
            f"`coreforged-mcp decode .` inside it."
        )

    results = []
    for full_path, rel_path in _guide_candidates(root_dir):
        result = _decode_file_in_place(full_path, shard, product_slug, choices=choices)
        if result["status"] == "not_encrypted":
            continue  # plain content files (LEXICON.md, AGENTS.md, ...) — not a finding
        result["file"] = rel_path
        if result.get("output"):
            result["output"] = rel_path
        results.append(result)
    return results


def _decode_zip_in_place(zip_path: str, shard: str, product_slug: str,
                         choices: list[tuple[str, str]] | None = None) -> list[dict]:
    """Decrypt matching guide entries inside a zip, rewriting the archive in place.

    Restricted to the same known guide-file shape as _decode_dir_in_place (see
    _is_guide_candidate) — a zip can hold other .md files that aren't this
    product's guides. zipfile has no true in-place edit, so the archive is
    rebuilt into a sibling temp file and swapped over the original with
    os.replace() once it's whole; if nothing inside actually needed decrypting,
    the temp file is discarded and the original zip is left untouched.
    """
    import zipfile
    import tempfile

    results = []
    any_changed = False
    fd, tmp_path = tempfile.mkstemp(suffix=".zip", dir=os.path.dirname(os.path.abspath(zip_path)))
    os.close(fd)
    try:
        with zipfile.ZipFile(zip_path, "r") as src, zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as dst:
            dst.comment = src.comment
            for item in src.infolist():
                data = src.read(item.filename)
                if _is_guide_candidate(item.filename):
                    try:
                        text = data.decode("utf-8")
                    except UnicodeDecodeError:
                        text = None
                    if text is not None and _looks_encrypted(text):
                        decoded, status = _decode_whole(text, shard, product_slug, choices=choices)
                        if status == "wrong_shard":
                            results.append({
                                "file": item.filename,
                                "status": "wrong_shard",
                                "hint": "Encrypted for a different Activation code or product.",
                            })
                        elif status == "damaged":
                            results.append({"file": item.filename, "status": "damaged", "hint": _DAMAGED_HINT})
                        elif decoded is not None:
                            data = decoded.encode("utf-8")
                            any_changed = True
                            results.append({"file": item.filename, "status": "decoded", "output": item.filename})
                dst.writestr(item, data)
        if any_changed:
            os.replace(tmp_path, zip_path)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
    return results


def decode_path(path: str, shard: str, product_slug: str,
                choices: list[tuple[str, str]] | None = None) -> list[dict]:
    """Find and decrypt a product's encrypted guide files in place.

    `path` may be:
      - a directory (e.g. where the buyer unzipped the product download) —
        every .md file under it with a shard-encrypted section is decrypted
        in place, recursively (covers a guide such as PMM_RefinedWisdom1.md + journey/*.md
        without hardcoding either name);
      - a .zip file (e.g. the downloaded product zip, not yet extracted) —
        matching entries are decrypted and the archive is rewritten in place;
      - a single file — decrypted in place if it has an encrypted section.

    Returns a list of result dicts ({file, status, [output|error|hint]}),
    shaped like auto_decode_guides()'s entries. A path with nothing to decrypt
    (already plaintext, or not a guide at all) returns an empty list — this is
    meant to be safe to call speculatively (e.g. claim scanning the cwd).

    With `choices`, the (shard, product) of every product claimed, each file is
    decrypted with the one whose key opens it, so a folder holding two
    products' guides decrypts both (see _decode_whole).
    """
    if not os.path.exists(path):
        return []
    if os.path.isdir(path):
        return _decode_dir_in_place(path, shard, product_slug, choices=choices)
    if path.endswith(".zip"):
        return _decode_zip_in_place(path, shard, product_slug, choices=choices)
    result = _decode_file_in_place(path, shard, product_slug, choices=choices)
    return [] if result["status"] == "not_encrypted" else [result]


def peek_plugin_name(path: str) -> str | None:
    """Best-effort hint: the shipped plugin's internal name (plugin.json's
    "name" field), read from a plugin.json one level inside `path` (a
    directory or .zip) -- e.g. "digital-analytics" from plugin/plugin.json.

    This is the plugin's internal slug, NOT necessarily the Polar/license
    product slug used for key derivation (those can differ -- e.g. the
    license slug "digital-analytics-manager" vs. the plugin.json name
    "digital-analytics"), so it is surfaced only as a hint in wrong-product
    messages, never used to pick a slug to retry decryption with.

    Checks only the shallow, known shape (top level and one directory down)
    -- not a recursive walk, so this can't reopen the unbounded-scan risk
    for what is ultimately a cosmetic hint.
    """
    try:
        if os.path.isdir(path):
            candidates = [os.path.join(path, "plugin.json")]
            candidates.extend(glob.glob(os.path.join(path, "*", "plugin.json")))
            for candidate in candidates:
                if os.path.isfile(candidate):
                    with open(candidate, encoding="utf-8") as f:
                        name = json.load(f).get("name")
                    if name:
                        return name
        elif path.endswith(".zip") and os.path.isfile(path):
            import zipfile
            with zipfile.ZipFile(path) as zf:
                shallow = sorted(
                    n for n in zf.namelist()
                    if n.endswith("plugin.json") and n.count("/") <= 1
                )
                if shallow:
                    name = json.loads(zf.read(shallow[0])).get("name")
                    if name:
                        return name
    except Exception:
        pass
    return None


def main():
    # decode --help's description.
    parser = argparse.ArgumentParser(
        description="Decrypt the locked sections of a RefinedWisdom™ guide",
        epilog="Output goes to stdout. Pipe or redirect as needed.",
    )
    parser.add_argument("guidebook", help="Path to .guidebook file")
    parser.add_argument("shard", nargs="?", metavar="ACTIVATION_CODE", help="Activation code (64-char hex)")
    parser.add_argument("product_slug", nargs="?", help="Product slug (e.g. 'coreforgedmcp-keyring')")
    parser.add_argument(
        "--auto",
        action="store_true",
        help="Read the Activation code from your KeyRing",
    )
    parser.add_argument(
        "--section",
        type=int,
        help="Decrypt only this section number (1-indexed)",
    )
    args = parser.parse_args()

    if args.auto:
        choices, newer = claimed_records()
        if newer is not None:
            if not choices:
                print(f"ERROR: the KeyRing store can't be read: {newer}.", file=sys.stderr)
                sys.exit(1)
            print(NEWER_STORE_NOTE, file=sys.stderr)
        if not choices:
            print(
                "ERROR: no identity found. Run 'coreforged-mcp claim' first.",
                file=sys.stderr,
            )
            sys.exit(1)
    elif args.shard and args.product_slug:
        choices = [(args.shard, args.product_slug)]
    else:
        parser.error("Provide an Activation code + product_slug, or use --auto")

    shard, product_slug = choices[0]
    if len(shard) != 64:
        print(f"ERROR: Activation code must be 64 hex characters, got {len(shard)}", file=sys.stderr)
        sys.exit(1)

    with open(args.guidebook, encoding="utf-8", newline="") as f:
        source = f.read()

    # With more than one product claimed, the guide says which: the one whose key opens it.
    shard, product_slug = pick_identity_for(source, choices)
    decoded = decode_guide(source, shard, product_slug)
    sys.stdout.buffer.write(decoded.encode("utf-8"))
    # decode_guide marks each part it could not decrypt in the text it returns, and has said so on stderr.
    if "[DECRYPTION FAILED" in decoded:
        sys.exit(1)


if __name__ == "__main__":
    main()
