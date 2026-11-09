"""A sweep for API keys leaves the KeyRing's own files alone.

A scan of the home folder walked into ~/.coreforged/keyring, and the KeyRing's .master_key, a name with "key" in it and
no extension, passed for a key file. Consolidating it would put the key that locks the ring into the ring, as an
ordinary secret an agent could be allowed to send. The sweep now skips the .coreforged folder, and never offers a file
named .master_key, wherever it sits and whichever folder the scan starts from. Every value here is made up.
"""
from coreforged_mcp import cfmcp_consolidate as consolidate

FAKE_MASTER_KEY = "bWFkZS11cC1tYXN0ZXIta2V5LWZvci1hLXRlc3QtMDA="  # pragma: allowlist secret
FAKE_API_KEY = "sk-test-0123456789abcdefghijklmnopqrstuv"  # pragma: allowlist secret


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def sources(root) -> list:
    return sorted(found.source.replace("\\", "/") for found in consolidate.scan_directory(str(root)))


def test_a_sweep_of_the_home_folder_leaves_the_keyrings_folder_alone(tmp_path):
    write(tmp_path / ".coreforged" / "keyring" / ".master_key", FAKE_MASTER_KEY)
    write(tmp_path / ".coreforged" / "keyring" / "api_token", FAKE_API_KEY)
    write(tmp_path / "projects" / "shop" / ".env", f"OPENAI_API_KEY={FAKE_API_KEY}\n")
    assert sources(tmp_path) == ["projects/shop/.env"]


def test_a_file_named_master_key_is_never_offered_outside_the_keyrings_folder(tmp_path):
    write(tmp_path / "backup" / ".master_key", FAKE_MASTER_KEY)
    write(tmp_path / "backup" / "api_token", FAKE_API_KEY)
    assert sources(tmp_path) == ["backup/api_token"]


def test_a_scan_that_starts_inside_the_keyrings_folder_still_never_offers_the_master_key(tmp_path):
    keyring = tmp_path / ".coreforged" / "keyring"
    write(keyring / ".master_key", FAKE_MASTER_KEY)
    assert sources(keyring) == []


def test_the_coreforged_folder_is_skipped_by_name_like_the_others():
    assert ".coreforged" in consolidate.SKIP_DIRS
