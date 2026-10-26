"""A sweep prunes ~/.coreforged by real path, not only by the folder's name (CipherWard's INFO on the 1.5.1 head).

SKIP_DIRS skips a folder named .coreforged when a walk meets it. A scan that starts inside the folder (`scan --dir
~/.coreforged/keyring`) never meets it, and a link under another name leads straight in, so both walked the KeyRing's
folder, where the copies of a project's config hold every server's keys. The sweep now compares real paths, with case folded
the way the platform folds it (os.path.normcase: Windows treats C:\\Users and c:\\users alike), refuses a root inside the
folder and skips a link that leads into it. The words don't change: a refused root finds nothing, as any folder without keys
does. Every value here is made up.
"""
import os

import pytest

from coreforged_mcp import cfmcp_consolidate as consolidate

FAKE_API_KEY = "sk-test-0123456789abcdefghijklmnopqrstuv"  # pragma: allowlist secret


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def sources(root) -> list:
    return sorted(found.source.replace("\\", "/") for found in consolidate.scan_directory(str(root)))


def link_folder(link, target) -> None:
    """``link`` as a link to the folder ``target``: a junction on Windows, which needs no privilege, else a symlink."""
    target.mkdir(parents=True, exist_ok=True)
    link.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
        return
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError as e:
        pytest.skip(f"this machine can't make a link ({type(e).__name__})")


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A scratch home: ``~`` reads HOME on Mac and Linux and USERPROFILE on Windows."""
    folder = tmp_path / "home"
    folder.mkdir()
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.setenv("USERPROFILE", str(folder))
    return folder


def test_a_scan_that_starts_inside_the_keyrings_folder_offers_nothing(home):
    write(home / ".coreforged" / "keyring" / "api_token", FAKE_API_KEY)
    write(home / ".coreforged" / "backups" / "claude-code" / ".env", f"OPENAI_API_KEY={FAKE_API_KEY}\n")
    assert sources(home / ".coreforged" / "keyring") == []
    assert sources(home / ".coreforged" / "backups") == []
    assert sources(home / ".coreforged") == []


def test_a_scan_of_the_home_folder_still_finds_the_keys_beside_the_keyrings_folder(home):
    """The guard against pruning too much."""
    write(home / ".coreforged" / "keyring" / "api_token", FAKE_API_KEY)
    write(home / "projects" / "shop" / ".env", f"OPENAI_API_KEY={FAKE_API_KEY}\n")
    assert sources(home) == ["projects/shop/.env"]


def test_a_link_to_the_keyrings_folder_under_another_name_is_not_walked(home):
    write(home / ".coreforged" / "keyring" / "api_token", FAKE_API_KEY)
    write(home / "projects" / "shop" / ".env", f"OPENAI_API_KEY={FAKE_API_KEY}\n")
    link_folder(home / "projects" / "shared", home / ".coreforged")
    assert sources(home) == ["projects/shop/.env"]


def test_a_scan_that_starts_at_a_link_into_the_keyrings_folder_offers_nothing(home):
    write(home / ".coreforged" / "keyring" / "api_token", FAKE_API_KEY)
    link_folder(home / "elsewhere" / "ring", home / ".coreforged" / "keyring")
    assert sources(home / "elsewhere" / "ring") == []


def test_case_is_folded_the_way_the_platform_folds_it(home, monkeypatch):
    """Under a platform that folds case, as Windows does, a home spelled in capitals is the same home. No links are
    resolved here: only the comparison is under test."""
    write(home / ".coreforged" / "keyring" / "api_token", FAKE_API_KEY)
    monkeypatch.setattr(os.path, "normcase", lambda path: path.lower())
    monkeypatch.setattr(os.path, "realpath", lambda path: path)
    monkeypatch.setenv("HOME", str(home).upper())
    monkeypatch.setenv("USERPROFILE", str(home).upper())
    assert sources(home / ".coreforged" / "keyring") == []
