"""The KeyRing's encryption library: a floor every install keeps, and a note for an ARM64 Python on Windows.

cryptography, which the KeyRing encrypts with, has published no Windows ARM64 build after 46.0.3, so pip on an ARM64
Python tries to compile it and fails. Every Windows buyer uses the standard 64-bit (x64) Python instead, which Windows
11 on ARM runs through its own emulation, and gets the x64 build. The gateway asks for 50.0.2 or newer on every system,
and an ARM64 Python on Windows gets a note that names the x64 command. pip picks a build by the interpreter's platform,
which sysconfig.get_platform() names, so that is what the note checks, not the machine underneath.
"""
import platform
import sysconfig
import tomllib
from pathlib import Path

import pytest
from packaging.requirements import Requirement

PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"


@pytest.fixture
def build():
    from coreforged_mcp import cfmcp_python_build
    return cfmcp_python_build


def cryptography_requirement() -> Requirement:
    dependencies = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]["dependencies"]
    found = [Requirement(line) for line in dependencies if Requirement(line).name == "cryptography"]
    assert len(found) == 1, dependencies
    return found[0]


def test_no_install_lands_below_cryptography_50_0_2_on_any_system():
    requirement = cryptography_requirement()
    assert requirement.marker is None, "the floor holds on every system"
    assert requirement.specifier.contains("50.0.2") and not requirement.specifier.contains("50.0.1")
    assert not requirement.specifier.contains("46.0.7"), "46.0.7 still misses a security fix that 50.0.0 has"
    assert not requirement.specifier.contains("46.0.3"), "46.0.3, the last build with a Windows ARM64 wheel, is below it"


def test_an_arm64_python_on_windows_gets_the_note_and_it_names_the_x64_command(build, monkeypatch):
    monkeypatch.setattr(sysconfig, "get_platform", lambda: "win-arm64")
    note = build.x64_note()
    assert note and build.x64_command() in note


@pytest.mark.parametrize("platform", ["win-amd64", "win32", "macosx-11.0-arm64", "linux-aarch64", "linux-x86_64"])
def test_every_other_python_gets_no_note(build, monkeypatch, platform):
    monkeypatch.setattr(sysconfig, "get_platform", lambda: platform)
    assert build.x64_note() is None


@pytest.mark.parametrize("machine, interpreter, noted", [
    ("ARM64", "win-arm64", True),  # an ARM64 Python on Windows on ARM
    ("ARM64", "win-amd64", False),  # the x64 Python under Windows 11's emulation, which the fix asks for
    ("AMD64", "win-amd64", False),  # the x64 Python on an Intel or AMD machine
])
def test_the_note_follows_the_pythons_own_build_not_the_machine_it_runs_on(build, monkeypatch, machine, interpreter,
                                                                            noted):
    monkeypatch.setattr(platform, "machine", lambda: machine)
    monkeypatch.setattr(sysconfig, "get_platform", lambda: interpreter)
    assert (build.x64_note() is not None) is noted
