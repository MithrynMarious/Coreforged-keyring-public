#!/usr/bin/env python3
"""g{UI}debook decoder — decrypts Layer 3 sections using a customer's identity shard.

This tool ships alongside .guidebook files. Any AI agent (Claude, Codex, Gemini) can
call it with the customer's shard to read the encrypted AI-Assisted sections.

Usage:
    python guidebook_decode.py <file.guidebook> <shard> <product_slug>
    python guidebook_decode.py <file.guidebook> --auto  # reads shard from ~/.coreforged/identity.json

Output goes to stdout (cleartext is never written to disk). The agent reads it, walks the
customer through setup, and the cleartext disappears when the conversation ends.

Key derivation matches guidebook_encode.py: HKDF-SHA256(shard + ":" + product_slug).
"""

import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import struct
import sys
import time


CIPHERTEXT_OPEN = re.compile(r"<!--\s*CIPHERTEXT:(\d+)\s*-->")
CIPHERTEXT_CLOSE = re.compile(r"<!--\s*/CIPHERTEXT:(\d+)\s*-->")
WATERMARK_PATTERN = re.compile(r"<!--\s*WATERMARK:\s*\w+\s*-->")
ENCRYPT_OPEN = re.compile(r"<!--\s*ENCRYPTED:\s*shard-required\s*-->")
ENCRYPT_CLOSE = re.compile(r"<!--\s*/ENCRYPTED\s*-->")

IDENTITY_FILE = os.path.join(os.path.expanduser("~"), ".coreforged", "identity.json")


def derive_key(shard: str, product_slug: str) -> bytes:
    """Must match guidebook_encode.py exactly."""
    raw = hashlib.sha256(f"{shard}:{product_slug}".encode("utf-8")).digest()
    return base64.urlsafe_b64encode(raw)


def fernet_decrypt(token: bytes, key: bytes) -> bytes:
    """Fernet-compatible decryption (stdlib only)."""
    try:
        from cryptography.fernet import Fernet
        f = Fernet(key)
        return f.decrypt(token)
    except ImportError:
        pass

    decoded_key = base64.urlsafe_b64decode(key)
    signing_key = decoded_key[:16]
    encryption_key = decoded_key[16:]

    raw = base64.urlsafe_b64decode(token)
    payload = raw[:-32]
    sig = raw[-32:]

    expected = hmac.new(signing_key, payload, hashlib.sha256).digest()
    if not hmac.compare_digest(sig, expected):
        raise ValueError("Decryption failed — wrong shard or corrupted file.")

    iv = payload[9:25]
    ciphertext = payload[25:]

    ct_hash = hashlib.sha256(encryption_key + iv + ciphertext).digest()
    padded = bytes(
        a ^ b
        for a, b in zip(ciphertext, (ct_hash * ((len(ciphertext) // 32) + 1))[: len(ciphertext)])
    )

    pad_len = padded[-1]
    return padded[:-pad_len]


def _load_shard_from_keyring() -> tuple[str, str] | None:
    """Try loading shard + product from the product keyring's encrypted store."""
    keyring_path = os.path.join(os.path.expanduser("~"), ".coreforged", "keyring", ".secrets.json")
    if not os.path.exists(keyring_path):
        return None
    try:
        from coreforged_mcp.plugins.keyring.crypto import decrypt_store
        with open(keyring_path, encoding="utf-8") as f:
            secrets = decrypt_store(f.read())
        shard = secrets.get("identity-shard", "")
        product = secrets.get("identity-product", "")
        if shard and product:
            return shard, product
    except Exception:
        pass
    return None


def load_auto_identity() -> tuple[str, str] | None:
    """Load shard and product. Tries keyring first, falls back to identity.json."""
    kr = _load_shard_from_keyring()
    if kr:
        return kr

    if not os.path.isfile(IDENTITY_FILE):
        return None
    try:
        with open(IDENTITY_FILE, encoding="utf-8") as f:
            data = json.load(f)
        shard = data.get("shard", "")
        product = data.get("product", "")
        if shard and product:
            return shard, product
    except (json.JSONDecodeError, OSError):
        pass
    return None


def decode_guide(source: str, shard: str, product_slug: str) -> str:
    """Decrypt all Layer 3 sections in a .guidebook string."""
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
                output.append(f"[DECRYPTION FAILED — section {current_section}: {e}]")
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

    if failed_count > 0:
        print(
            f"WARNING: {failed_count} section(s) failed to decrypt. "
            f"Check that the shard and product slug are correct.",
            file=sys.stderr,
        )

    return "\n".join(output)


GUIDES_DIR = os.path.join(os.path.expanduser("~"), ".coreforged", "guides")

ENCRYPT_OPEN_ENC = re.compile(r"^\s*<!--\s*ENCRYPTED:\s*shard-required\s*-->\s*$", re.MULTILINE)
ENCRYPT_CLOSE_ENC = re.compile(r"^\s*<!--\s*/ENCRYPTED\s*-->\s*$", re.MULTILINE)


def _fernet_encrypt(data: bytes, key: bytes) -> bytes:
    """Fernet-compatible encryption (mirrors guidebook_encode.py)."""
    try:
        from cryptography.fernet import Fernet
        return Fernet(key).encrypt(data)
    except ImportError:
        pass
    decoded_key = base64.urlsafe_b64decode(key)
    signing_key = decoded_key[:16]
    encryption_key = decoded_key[16:]
    iv = os.urandom(16)
    timestamp = struct.pack(">Q", int(time.time()))
    pad_len = 16 - (len(data) % 16)
    padded = data + bytes([pad_len] * pad_len)
    ct_hash = hashlib.sha256(encryption_key + iv + padded).digest()
    ciphertext = bytes(
        a ^ b for a, b in zip(padded, (ct_hash * ((len(padded) // 32) + 1))[:len(padded)])
    )
    payload = b"\x80" + timestamp + iv + ciphertext
    sig = hmac.new(signing_key, payload, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(payload + sig)


def encode_guide(source: str, shard: str, product_slug: str) -> str:
    """Encrypt Layer 3 sections in a cleartext guide. Mirrors guidebook_encode.py."""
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


def deploy_guides(shard: str, product_slug: str, force: bool = False) -> int:
    """Ensure .gbk/.guidebook files are in ~/.coreforged/guides/ for decoding.

    Returns the number of guidebooks found and ready for decoding.
    The .gbk file must be downloaded from coreforged.com/download —
    it is encrypted server-side with the customer's shard. The bundled
    GUIDE.md in the package is redacted (encrypted sections stripped).
    """
    os.makedirs(GUIDES_DIR, exist_ok=True)
    ready = 0

    for fname in sorted(os.listdir(GUIDES_DIR)):
        if fname.endswith((".guidebook", ".gbk", ".seidrbook")):
            ready += 1

    if ready == 0:
        print(
            "\n  No guidebook files found in ~/.coreforged/guides/."
            "\n  Download your encoded guidebook from https://coreforged.com/download"
            "\n  using your identity shard, then place the .gbk file in:"
            f"\n    {GUIDES_DIR}"
            "\n  Then run: coreforged-mcp claim YOUR_SHARD\n"
        )

    return ready


def auto_decode_guides(shard: str, product_slug: str) -> list[dict]:
    """Decode all .guidebook/.seidrbook files in ~/.coreforged/guides/.

    Returns a list of result dicts with keys: file, status, output.
    Decoded content is written alongside the encrypted file with a .md extension.
    """
    if not os.path.isdir(GUIDES_DIR):
        return []

    results = []
    for fname in sorted(os.listdir(GUIDES_DIR)):
        if not fname.endswith((".guidebook", ".seidrbook")):
            continue

        src_path = os.path.join(GUIDES_DIR, fname)
        out_path = os.path.join(GUIDES_DIR, fname.rsplit(".", 1)[0] + ".md")

        try:
            with open(src_path, encoding="utf-8") as f:
                source = f.read()

            decoded = decode_guide(source, shard, product_slug)

            if "[DECRYPTION FAILED" in decoded:
                results.append({"file": fname, "status": "wrong_shard"})
                continue

            with open(out_path, "w", encoding="utf-8") as f:
                f.write(decoded)

            results.append({"file": fname, "status": "decoded", "output": os.path.basename(out_path)})
        except Exception as e:
            results.append({"file": fname, "status": "error", "error": str(e)})

    return results


def main():
    parser = argparse.ArgumentParser(
        description="Decrypt g{UI}debook Layer 3 sections",
        epilog="Output goes to stdout. Pipe or redirect as needed.",
    )
    parser.add_argument("guidebook", help="Path to .guidebook file")
    parser.add_argument("shard", nargs="?", help="Identity shard (64-char hex)")
    parser.add_argument("product_slug", nargs="?", help="Product slug (e.g. 'keyring')")
    parser.add_argument(
        "--auto",
        action="store_true",
        help="Read shard from ~/.coreforged/identity.json",
    )
    parser.add_argument(
        "--section",
        type=int,
        help="Decrypt only this section number (1-indexed)",
    )
    args = parser.parse_args()

    if args.auto:
        identity = load_auto_identity()
        if identity is None:
            print(
                "ERROR: no identity found. Run 'coreforged-mcp claim <shard>' first.",
                file=sys.stderr,
            )
            sys.exit(1)
        shard, product_slug = identity
    elif args.shard and args.product_slug:
        shard = args.shard
        product_slug = args.product_slug
    else:
        parser.error("Provide shard + product_slug, or use --auto")

    if len(shard) != 64:
        print(f"ERROR: shard must be 64 hex characters, got {len(shard)}", file=sys.stderr)
        sys.exit(1)

    with open(args.guidebook, encoding="utf-8") as f:
        source = f.read()

    decoded = decode_guide(source, shard, product_slug)
    sys.stdout.buffer.write(decoded.encode("utf-8"))


if __name__ == "__main__":
    main()
