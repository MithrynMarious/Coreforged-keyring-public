"""UNBOXING-228 S-17: CoreForged as a one-click Claude Desktop extension, built by packaging/mcpb/build.py.

The fast tests pack bundles here from stub locks, with no network, and check the build's rules on them:
- the manifest meets the MCPB v0.4 schema;
- the zip holds exactly the bundle's files;
- Desktop starts it with `uv run --frozen` and never with --with;
- the lock pins coreforged-mcp at the manifest's version, and every package by hash;
- no file that ships carries the City's internal language;
- the launcher falls back to the defaults whenever ~/.coreforged/desktop.json can't name a loadout it can run.

The slow test builds a real bundle from this checkout and starts it the way Desktop does, first cold (an empty uv cache
and no Python) and then warm, and prints both times. It downloads about 90 MB, so it runs only with CF_MCPB_SLOW=1.
"""
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from checkout_fixtures import CHECKOUT, child_env
from test_s31_h3_wheel_scrub import scan
from test_up265_sdist_scrub import INTERNAL

MCPB = CHECKOUT / "packaging" / "mcpb"
VERSION = "1.4.1"
WHEEL = f"coreforged_mcp-{VERSION}-py3-none-any.whl"
TOOLS = [{"name": "coreforged_status", "description": "Gateway status."}]
CUTOFF = "2026-10-13T20:00:00Z"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mcpb = _load("mcpb_build", MCPB / "build.py")
launcher = _load("coreforged_launch", MCPB / "src" / "coreforged_launch.py")


FILES = "https://files.pythonhosted.org/packages"


def _lock(wheel: tuple[str, bytes] | None = None, *, gateway_version: str = VERSION,
          gateway_source: str | None = None, hash_duckdb: bool = True,
          duckdb_platforms: tuple[str, ...] = ("win_amd64", "macosx_11_0_arm64"), typer_wheel: bool = True,
          cutoff: str | None = CUTOFF) -> str:
    """A uv.lock in uv's own shape, with the exclude-newer it was resolved as of. The extension's project needs the
    gateway, which needs duckdb (a wheel for each platform tag given), mcp with its cli extra (which adds typer), and
    pywin32 on Windows only, with no Mac wheel, as on PyPI."""
    if wheel is None:
        source = gateway_source or '{ registry = "https://pypi.org/simple" }'
        files = f'{{ url = "{FILES}/{WHEEL}", hash = "sha256:{"a" * 64}" }}'
    else:
        source = gateway_source or f'{{ path = "wheels/{wheel[0]}" }}'
        files = f'{{ filename = "{wheel[0]}", hash = "sha256:{hashlib.sha256(wheel[1]).hexdigest()}" }}'
    duckdb_hash = f', hash = "sha256:{"b" * 64}"' if hash_duckdb else ""
    duckdb = ", ".join(f'{{ url = "{FILES}/duckdb-1.5.6-cp312-cp312-{tag}.whl"{duckdb_hash} }}'
                       for tag in duckdb_platforms)
    typer = (f'wheels = [{{ url = "{FILES}/typer-0.20.0-py3-none-any.whl", hash = "sha256:{"d" * 64}" }}]'
             if typer_wheel else f'sdist = {{ url = "{FILES}/typer-0.20.0.tar.gz", hash = "sha256:{"d" * 64}" }}')
    options = f'\n[options]\nexclude-newer = "{cutoff}"\n' if cutoff else ""
    return f"""version = 1
revision = 3
requires-python = "==3.12.*"
{options}
[[package]]
name = "coreforged-desktop"
version = "{VERSION}"
source = {{ virtual = "." }}
dependencies = [{{ name = "coreforged-mcp" }}]

[[package]]
name = "coreforged-mcp"
version = "{gateway_version}"
source = {source}
dependencies = [
    {{ name = "duckdb" }},
    {{ name = "mcp", extra = ["cli"] }},
    {{ name = "pywin32", marker = "sys_platform == 'win32'" }},
]
wheels = [{files}]

[[package]]
name = "duckdb"
version = "1.5.6"
source = {{ registry = "https://pypi.org/simple" }}
wheels = [{duckdb}]

[[package]]
name = "mcp"
version = "1.30.0"
source = {{ registry = "https://pypi.org/simple" }}
wheels = [{{ url = "{FILES}/mcp-1.30.0-py3-none-any.whl", hash = "sha256:{"c" * 64}" }}]

[package.optional-dependencies]
cli = [{{ name = "typer" }}]

[[package]]
name = "pywin32"
version = "312"
source = {{ registry = "https://pypi.org/simple" }}
wheels = [{{ url = "{FILES}/pywin32-312-cp312-cp312-win_amd64.whl", hash = "sha256:{"e" * 64}" }}]

[[package]]
name = "typer"
version = "0.20.0"
source = {{ registry = "https://pypi.org/simple" }}
{typer}
"""


def _bundle(tmp_path: Path, *, wheel: bool = False, lock: str | None = None, edit=None) -> Path:
    """A bundle that build.py stages and packs, as a real build does, from a stub lock and stub tools."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    carried = None
    if wheel:
        carried = tmp_path / WHEEL
        carried.write_bytes(b"a stand-in for the gateway's wheel")
    folder = tmp_path / "staged"
    mcpb.stage(folder, VERSION, CUTOFF, carried)
    text = lock if lock is not None else _lock((carried.name, carried.read_bytes()) if carried else None)
    (folder / "uv.lock").write_text(text, encoding="utf-8")
    manifest = mcpb.render_manifest(VERSION, TOOLS)
    if edit is not None:
        edit(manifest)
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    out = tmp_path / "coreforged.mcpb"
    mcpb.pack(folder, out)
    return out


# ── the bundle ──

def test_a_release_bundle_holds_exactly_its_five_files_and_passes_every_check(tmp_path):
    out = _bundle(tmp_path)
    assert sorted(zipfile.ZipFile(out).namelist()) == sorted(mcpb.BUNDLE_FILES)
    report = mcpb.check_bundle(out)
    assert (report["version"], report["wheel"], report["tools"]) == (VERSION, None, 1)


def test_a_walk_bundle_carries_its_wheel_and_its_lock_pins_that_wheel_by_hash(tmp_path):
    out = _bundle(tmp_path, wheel=True)
    assert f"wheels/{WHEEL}" in zipfile.ZipFile(out).namelist()
    assert mcpb.check_bundle(out)["wheel"] == WHEEL


def test_the_manifest_meets_the_vendored_mcpb_schema(tmp_path):
    assert mcpb.SCHEMA.is_file(), f"the MCPB v0.4 schema is vendored at {mcpb.SCHEMA}"
    assert "MCPB v0.4 schema" in mcpb.check_bundle(_bundle(tmp_path))["checked"]


def test_packing_the_same_files_twice_gives_the_same_bytes(tmp_path):
    first, second = _bundle(tmp_path / "one"), _bundle(tmp_path / "two")
    assert first.read_bytes() == second.read_bytes()
    assert {info.date_time for info in zipfile.ZipFile(first).infolist()} == {mcpb.ZIP_DATE}


@pytest.mark.parametrize("extra", [".venv/pyvenv.cfg", "src/__pycache__/coreforged_launch.cpython-312.pyc",
                                   "wheels/coreforged_mcp-1.4.0-py3-none-any.whl"])
def test_a_bundle_holding_anything_more_is_refused(tmp_path, extra):
    out = _bundle(tmp_path, wheel=extra.startswith("wheels/"))
    with zipfile.ZipFile(out, "a") as archive:
        archive.writestr(extra, b"left behind")
    with pytest.raises(mcpb.BuildError, match="not the bundle's files"):
        mcpb.check_bundle(out)


# ── the manifest's rules ──

@pytest.mark.parametrize("edit, rule", [
    (lambda m: m["server"]["mcp_config"]["args"].remove("--frozen"), "`uv run --frozen`"),
    (lambda m: m["server"]["mcp_config"]["args"].remove("--no-build"), "it starts with --no-build"),
    (lambda m: m["server"]["mcp_config"]["args"].insert(1, "--with"), "never starts with --with"),
    (lambda m: m["server"]["mcp_config"]["args"].insert(1, "--with-requirements=x.txt"), "never starts with --with"),
    (lambda m: m.update(name="coreforged-desktop"), "the extension's name is coreforged"),
    (lambda m: m["server"].update(entry_point="src/other.py"), "the entry point is src/coreforged_launch.py"),
    (lambda m: m.update(tools_generated=False), "tools_generated is true"),
    (lambda m: m.update(tools=[{"name": "keyring_usage"}]), "the tools come from a real start"),
    (lambda m: m.update(version="1.4.0"), "pins coreforged-mcp 1.4.1, not 1.4.0"),
])
def test_a_manifest_that_breaks_a_rule_is_refused_and_the_rule_named(tmp_path, edit, rule):
    with pytest.raises(mcpb.BuildError, match=re.escape(rule)):
        mcpb.check_bundle(_bundle(tmp_path, edit=edit))


# ── the lock's rules ──

def test_a_lock_that_pins_another_gateway_version_is_refused(tmp_path):
    with pytest.raises(mcpb.BuildError, match="pins coreforged-mcp 1.4.0, not 1.4.1"):
        mcpb.check_bundle(_bundle(tmp_path, lock=_lock(gateway_version="1.4.0")))


def test_a_release_takes_the_gateway_from_pypi_and_a_walk_build_from_the_wheel_it_carries(tmp_path):
    mirror = '{ registry = "https://mirror.example/simple" }'
    with pytest.raises(mcpb.BuildError, match="takes coreforged-mcp from .*mirror.example"):
        mcpb.check_bundle(_bundle(tmp_path / "release", lock=_lock(gateway_source=mirror)))
    with pytest.raises(mcpb.BuildError, match="takes coreforged-mcp from .*pypi.org"):
        mcpb.check_bundle(_bundle(tmp_path / "walk", wheel=True, lock=_lock()))


def test_a_lock_that_installs_a_package_without_its_hash_is_refused(tmp_path):
    with pytest.raises(mcpb.BuildError, match="no sha256 for duckdb"):
        mcpb.check_bundle(_bundle(tmp_path, lock=_lock(hash_duckdb=False)))


def test_a_lock_that_pins_another_wheel_than_the_one_carried_is_refused(tmp_path):
    lock = _lock((WHEEL, b"some other build of the gateway"))
    with pytest.raises(mcpb.BuildError, match="but the wheel's sha256 is"):
        mcpb.check_bundle(_bundle(tmp_path, wheel=True, lock=lock))


# ── which machines the lock's wheels serve ──

def test_the_report_names_the_packages_each_machine_lacks_a_wheel_for_without_failing(tmp_path):
    gaps = mcpb.check_bundle(_bundle(tmp_path))["gaps"]
    assert gaps == {"win32 x64": [], "win32 arm64": ["duckdb", "pywin32"], "darwin arm64": [], "darwin x64": ["duckdb"]}


def test_a_platform_left_with_no_machine_the_wheels_serve_is_refused_and_named(tmp_path):
    lock = _lock(duckdb_platforms=("win_amd64",))
    with pytest.raises(mcpb.BuildError, match="darwin has no machine they serve.*darwin arm64 has none for duckdb"):
        mcpb.check_bundle(_bundle(tmp_path, lock=lock))


def test_an_extra_is_followed_so_the_packages_it_adds_need_wheels_too(tmp_path):
    with pytest.raises(mcpb.BuildError, match="win32 has no machine they serve; darwin has no machine they serve.*typer"):
        mcpb.check_bundle(_bundle(tmp_path, lock=_lock(typer_wheel=False)))


def test_a_machine_listed_as_required_must_be_served(tmp_path, monkeypatch):
    monkeypatch.setattr(mcpb, "REQUIRED_MACHINES", ("darwin x64",))
    with pytest.raises(mcpb.BuildError, match="darwin x64 isn't served, though REQUIRED_MACHINES lists it"):
        mcpb.check_bundle(_bundle(tmp_path))


@pytest.mark.parametrize("wheel, fits", [
    ("cryptography-50.0.2-cp311-abi3-macosx_11_0_arm64.whl", {"darwin arm64"}),
    ("cryptography-50.0.2-cp311-abi3-win_amd64.whl", {"win32 x64"}),
    ("pywin32-312-cp312-cp312-win_arm64.whl", {"win32 arm64"}),
    ("x-1.0-cp312-cp312-macosx_10_9_universal2.whl", {"darwin arm64", "darwin x64"}),
    ("x-1.0-cp312-cp312-macosx_10_9_x86_64.whl", {"darwin x64"}),
    ("colorama-0.4.6-py2.py3-none-any.whl", set(mcpb.MACHINES)),
    ("x-1.0-cp313-cp313-win_amd64.whl", set()),
    ("x-1.0-cp312-cp312-manylinux_2_17_x86_64.manylinux2014_x86_64.whl", set()),
])
def test_a_wheel_fits_the_machines_its_tags_name_under_cpython_312(wheel, fits):
    assert {machine for machine in mcpb.MACHINES if mcpb._wheel_fits(wheel, machine)} == fits


# ── each release's kept lock ──

def test_each_kept_release_lock_pins_its_own_version_from_pypi_by_hash_and_serves_each_platform():
    kept = sorted(mcpb.LOCKS.glob("*.uv.lock"))
    assert kept, f"at least one release's lock is kept in {mcpb.LOCKS}"
    platforms = mcpb.render_manifest(VERSION, TOOLS)["compatibility"]["platforms"]
    for path in kept:
        text = path.read_text(encoding="utf-8")
        mcpb.check_lock(text, path.name.removesuffix(".uv.lock"))
        mcpb.check_wheels(text, platforms)
        assert mcpb.lock_cutoff(text), f"{path.name} records when it was resolved"


def test_a_bundle_whose_lock_doesnt_record_when_it_was_resolved_is_refused(tmp_path):
    with pytest.raises(mcpb.BuildError, match="records no exclude-newer"):
        mcpb.check_bundle(_bundle(tmp_path, lock=_lock(cutoff=None)))


def test_the_previous_release_is_the_latest_kept_lock_before_it_in_version_order(tmp_path, monkeypatch):
    monkeypatch.setattr(mcpb, "LOCKS", tmp_path)
    for version in ("1.4.1", "1.5.0", "1.10.0"):
        (tmp_path / f"{version}.uv.lock").write_text("", encoding="utf-8")
    assert mcpb.previous_release_lock("1.4.1") is None
    assert mcpb.previous_release_lock("1.10.0").name == "1.5.0.uv.lock"
    assert mcpb.previous_release_lock("2.0.0").name == "1.10.0.uv.lock"


def test_the_changes_between_two_locks_name_each_package_added_removed_or_changed():
    old = _lock(duckdb_platforms=("win_amd64", "macosx_11_0_arm64"))
    new = (_lock(duckdb_platforms=("win_amd64", "macosx_11_0_arm64", "win_arm64"), gateway_version="1.5.0")
           .replace('name = "typer"', 'name = "click"').replace('"1.30.0"', '"1.31.0"'))
    assert mcpb.lock_changes(old, new) == [
        "+ click 0.20.0",
        "~ coreforged-mcp 1.4.1 -> 1.5.0",
        "~ duckdb 1.5.6: the files or hashes it pins changed",
        "~ mcp 1.30.0 -> 1.31.0",
        "- typer 0.20.0",
    ]
    assert mcpb.lock_changes(old, old) == []


KEPT = "2026-10-01T00:00:00Z"  # when the release lock that `keep` puts in place was resolved, before CUTOFF


@pytest.fixture
def release_build(tmp_path, monkeypatch):
    """build() for a release of VERSION, with LOCKS in a folder of this test's own and uv and the start stubbed.
    The stub `uv lock` records its arguments. Without --check, it writes a stub lock as of the staged pyproject's
    exclude-newer, or with none when `records_cutoff` is False. The stub start lists coreforged_status.
    `keep(cutoff)` puts a lock in LOCKS as an earlier build of VERSION would have kept it. That lock pins a third duckdb
    wheel, which the stub `uv lock` never writes, so a bundle that holds it was built from the kept lock."""
    staged = SimpleNamespace(locks=tmp_path / "locks", calls=[], records_cutoff=True)

    def lock(folder, uv, *check):
        staged.calls.append(check)
        if not check:
            cutoff = tomllib.loads((folder / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["uv"]["exclude-newer"]
            (folder / "uv.lock").write_text(_lock(cutoff=cutoff if staged.records_cutoff else None), encoding="utf-8",
                                            newline="\n")  # as uv writes it

    async def start(folder, uv, env, timeout=600):
        return 0.0, [SimpleNamespace(name="coreforged_status", description="Gateway status.")], ""

    def keep(cutoff):
        staged.locks.mkdir()
        kept = staged.locks / f"{VERSION}.uv.lock"
        text = _lock(duckdb_platforms=("win_amd64", "macosx_11_0_arm64", "win_arm64"), cutoff=cutoff)
        kept.write_text(text, encoding="utf-8", newline="\n")
        return kept

    staged.keep = keep
    monkeypatch.setattr(mcpb, "LOCKS", staged.locks)
    monkeypatch.setattr(mcpb, "lock", lock)
    monkeypatch.setattr(mcpb, "uv_dir", lambda uv, which: str(tmp_path / which))
    monkeypatch.setattr(mcpb, "start_like_desktop", start)
    staged.run = lambda exclude_newer=None: mcpb.build(VERSION, None, tmp_path / "dist", exclude_newer, mcpb.SCHEMA,
                                                       "uv")
    return staged


def test_a_release_build_that_fails_the_packed_bundles_check_keeps_no_lock(release_build):
    """Only check_bundle reads a lock's exclude-newer, so a lock that records none passes every check before packing."""
    release_build.records_cutoff = False
    with pytest.raises(mcpb.BuildError, match="records no exclude-newer"):
        release_build.run(CUTOFF)
    assert release_build.calls == [()]
    assert not (release_build.locks / f"{VERSION}.uv.lock").exists()


def test_a_releases_first_build_locks_and_keeps_the_lock_its_bundle_ships(release_build):
    out, report, kept = release_build.run(CUTOFF)
    assert release_build.calls == [()], "with no kept lock, the build locks"
    assert kept == release_build.locks / f"{VERSION}.uv.lock"
    assert kept.read_bytes() == zipfile.ZipFile(out).read("uv.lock")
    assert mcpb.lock_cutoff(kept.read_text(encoding="utf-8")) == report["exclude_newer"] == CUTOFF


@pytest.mark.parametrize("exclude_newer", [None, KEPT], ids=["no-exclude-newer", "the-kept-locks-own"])
def test_a_later_build_of_the_release_ships_its_kept_lock_after_uv_lock_check(release_build, exclude_newer):
    kept = release_build.keep(KEPT)
    before = kept.read_bytes()
    out, report, newly_kept = release_build.run(exclude_newer)
    assert release_build.calls == [("--check",)], "it checks the kept lock, and never locks again"
    assert newly_kept is None and kept.read_bytes() == before
    with zipfile.ZipFile(out) as archive:
        assert archive.read("uv.lock") == before
        pyproject = tomllib.loads(archive.read("pyproject.toml").decode("utf-8"))
    assert pyproject["tool"]["uv"]["exclude-newer"] == report["exclude_newer"] == KEPT


def test_a_later_build_given_another_exclude_newer_is_refused_and_the_kept_lock_left_as_it_was(release_build):
    kept = release_build.keep(KEPT)
    before = kept.read_bytes()
    with pytest.raises(mcpb.BuildError, match=f"was locked as of {re.escape(KEPT)}"):
        release_build.run(CUTOFF)
    assert release_build.calls == [] and kept.read_bytes() == before


def test_the_pyproject_pins_the_gateway_exactly_under_the_manifests_python():
    walk_wheel = "coreforged_mcp-1.4.1+s08.c4da606-py3-none-any.whl"
    release = tomllib.loads(mcpb.render_pyproject(VERSION, CUTOFF))
    walk = tomllib.loads(mcpb.render_pyproject("1.4.1+s08.c4da606", CUTOFF, walk_wheel))
    python = mcpb.render_manifest(VERSION, TOOLS)["compatibility"]["runtimes"]["python"]
    assert release["project"]["dependencies"] == ["coreforged-mcp==1.4.1"]
    assert release["project"]["requires-python"] == python == ">=3.12,<3.13"
    assert release["tool"]["uv"] == {"package": False, "exclude-newer": CUTOFF} and "build-system" not in release
    assert walk["project"]["dependencies"] == ["coreforged-mcp==1.4.1+s08.c4da606"]
    assert walk["tool"]["uv"]["sources"] == {"coreforged-mcp": {"path": f"wheels/{walk_wheel}"}}


def test_no_file_that_ships_in_the_bundle_carries_the_citys_internal_language(tmp_path):
    with zipfile.ZipFile(_bundle(tmp_path)) as archive:
        texts = {name: archive.read(name).decode("utf-8") for name in archive.namelist()
                 if name not in ("icon.png", "uv.lock")}  # the lock here is this test's stub, not the build's
    hits = [hit for name, text in texts.items() for hit in scan(name, text)]
    hits += [f"{name}: {found.group(0)}" for name, text in texts.items() for found in INTERNAL.finditer(text)]
    assert hits == []


# ── the launcher ──

def _desktop_file(content) -> None:
    folder = Path.home() / ".coreforged"  # the test's own home folder (conftest.py)
    folder.mkdir(parents=True, exist_ok=True)
    text = content if isinstance(content, str) else json.dumps(content)
    (folder / "desktop.json").write_text(text, encoding="utf-8")


@pytest.mark.parametrize("content, said", [
    (None, ""),
    ("{not json", "Couldn't read"),
    (["analytics"], "names no loadout"),
    ({"loadout": ""}, "names no loadout"),
    ({"loadout": 7}, "names no loadout"),
    ({"product": "analytics"}, "names no loadout"),
    ({"loadout": "nope"}, "No loadout named 'nope'."),
    pytest.param("[" * 100_000, "(RecursionError)", id="nested-past-pythons-recursion-limit"),
])
def test_the_launcher_starts_the_defaults_when_desktop_json_names_no_loadout_it_can_run(content, said, capsys):
    if content is not None:
        _desktop_file(content)
    assert launcher.chosen_loadout() is None
    out, err = capsys.readouterr()
    assert out == "", "stdout is the MCP channel"
    if said:
        assert said in err and "the defaults start." in err
    else:
        assert err == "", "a missing file is the usual case before a claim, and needs no line in the log"


@pytest.mark.parametrize("name", ["default", "analytics", "paid-media", "full"])
def test_the_launcher_runs_the_bundled_loadout_desktop_json_names(name, capsys):
    _desktop_file({"loadout": name})
    assert launcher.chosen_loadout() == name
    assert capsys.readouterr() == ("", "")


def test_the_launcher_runs_a_loadout_of_the_buyers_own():
    _desktop_file({"loadout": "mine"})
    loadouts = {"loadouts": {"mine": {"description": "Mine", "plugins": ["keyring"]}}}
    (Path.home() / ".coreforged" / "loadouts.json").write_text(json.dumps(loadouts), encoding="utf-8")
    assert launcher.chosen_loadout() == "mine"


@pytest.mark.parametrize("content, argv", [
    (None, ["coreforged-mcp", "run"]),
    ({"loadout": "analytics"}, ["coreforged-mcp", "run", "--loadout=analytics"]),
    ({"loadout": "nope"}, ["coreforged-mcp", "run"]),
])
def test_the_launcher_hands_the_cli_run_alone_or_run_with_the_loadout(content, argv, monkeypatch, capsys):
    import coreforged_mcp.cfmcp_cli as cli
    if content is not None:
        _desktop_file(content)
    seen = []
    monkeypatch.setattr(cli, "main", lambda: seen.append(list(sys.argv)))
    monkeypatch.setattr(sys, "argv", ["coreforged_launch.py"])
    launcher.main()
    assert seen == [argv]
    out, err = capsys.readouterr()
    assert out == "" and "[coreforged-launch] Python started at" in err


def test_a_loadout_whose_name_starts_with_a_dash_reaches_run_as_its_value(monkeypatch):
    """A buyer's loadouts.json may name a loadout "-x". As two words, `--loadout -x`, argparse would read "-x" as a flag
    and `run` would exit 2, so the extension wouldn't start."""
    import coreforged_mcp.cfmcp_cli as cli
    _desktop_file({"loadout": "-x"})
    loadouts = {"loadouts": {"-x": {"description": "Dashed", "plugins": ["keyring"]}}}
    (Path.home() / ".coreforged" / "loadouts.json").write_text(json.dumps(loadouts), encoding="utf-8")
    ran = []
    monkeypatch.setattr(cli, "cmd_run", lambda args: ran.append(args.loadout))
    monkeypatch.setattr(sys, "argv", ["coreforged_launch.py"])
    launcher.main()
    assert ran == ["-x"]


# ── the real thing, started the way Desktop starts it ──

def _checkout_wheel(tmp_path: Path) -> Path:
    """A wheel of this checkout, built offline from a scratch copy, as test_s31_h3_wheel_scrub.py builds its own."""
    if importlib.util.find_spec("setuptools") is None:
        pytest.skip("setuptools is needed to build the wheel offline")
    project, out = tmp_path / "project", tmp_path / "wheel"
    project.mkdir()
    out.mkdir()
    for name in ("pyproject.toml", "MANIFEST.in", "README.md", "LICENSE"):
        shutil.copy2(CHECKOUT / name, project / name)
    shutil.copytree(CHECKOUT / "src", project / "src", ignore=shutil.ignore_patterns("__pycache__", "*.egg-info"))
    build = "import sys, setuptools.build_meta as backend; backend.build_wheel(sys.argv[1])"
    result = subprocess.run([sys.executable, "-c", build, str(out)], cwd=str(project), env=child_env(checkout=False),
                            capture_output=True, timeout=600)
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")[-2000:]
    return next(out.glob("coreforged_mcp-*.whl"))


SLOW = pytest.mark.skipif(os.environ.get("CF_MCPB_SLOW") != "1",
                          reason="set CF_MCPB_SLOW=1 to build the extension and start it (each start downloads about 90 MB)")


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """The uv on PATH, and a bundle built from this checkout's wheel as a walk build is, with its report."""
    uv = shutil.which("uv")
    assert uv, "uv is on PATH"
    tmp = tmp_path_factory.mktemp("built")
    wheel = _checkout_wheel(tmp)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    out, report, kept = mcpb.build(mcpb.wheel_version(wheel.name), wheel, tmp / "dist", now, mcpb.SCHEMA, uv)
    assert kept is None, "a walk build keeps no lock"
    return uv, out, report  # build() ran check_bundle on the packed file


def _unpacked(bundle: Path, folder: Path) -> Path:
    """The bundle unpacked into a folder of its own, as Desktop unpacks an extension before it starts it there."""
    with zipfile.ZipFile(bundle) as archive:
        archive.extractall(folder)
    return folder


@pytest.mark.mcpb_slow
@SLOW
def test_the_built_extension_starts_cold_then_warm_the_way_desktop_starts_it(built, tmp_path):
    import anyio
    uv, out, report = built
    ext = _unpacked(out, tmp_path / "ext")
    buyer = tmp_path / "buyer"
    buyer.mkdir()
    # A clean machine: an empty uv cache, and no Python but the one uv fetches.
    env = mcpb.desktop_env(buyer, UV_CACHE_DIR=str(tmp_path / "uv-cache"),
                           UV_PYTHON_INSTALL_DIR=str(tmp_path / "uv-python"), UV_PYTHON_PREFERENCE="only-managed")
    cold, tools, log = anyio.run(mcpb.start_like_desktop, ext, uv, env)
    warm, again, _ = anyio.run(mcpb.start_like_desktop, ext, uv, env)
    names = {tool.name for tool in tools}
    print(f"\nThe extension, launch to the end of initialize: cold {cold:.1f} s, warm {warm:.1f} s; {len(names)} tools")
    assert names == {tool.name for tool in again} and {"coreforged_status", "keyring_list_available"} <= names
    assert len(names) == report["tools"], "the manifest lists what a real start lists"
    assert "[coreforged-launch] Python started at" in log
    assert (ext / ".venv").is_dir(), "uv built the environment inside the extension's own folder"
    assert cold < 300 and warm < 30


@pytest.mark.mcpb_slow
@SLOW
def test_a_lock_with_one_hash_changed_stops_the_start_before_anything_is_installed(built, tmp_path):
    """uv checks each file it installs against the lock's sha256, under --frozen too, so a bundle whose lock was
    altered doesn't start. One hash is changed here: mcp's, whose only wheel every machine installs."""
    uv, out, _ = built
    ext = _unpacked(out, tmp_path / "ext")
    lock = (ext / "uv.lock").read_text(encoding="utf-8")
    mcp = next(package for package in tomllib.loads(lock)["package"] if package["name"] == "mcp")
    pinned = mcp["wheels"][0]["hash"]
    assert len(mcp["wheels"]) == 1 and mcp["wheels"][0]["url"].endswith("-py3-none-any.whl") and lock.count(pinned) == 1
    (ext / "uv.lock").write_text(lock.replace(pinned, pinned[:-1] + ("1" if pinned[-1] == "0" else "0")),
                                 encoding="utf-8", newline="\n")
    args = json.loads((ext / "manifest.json").read_text(encoding="utf-8"))["server"]["mcp_config"]["args"]
    args = [arg.replace("${__dirname}", str(ext)).replace("${/}", os.sep) for arg in args]
    # An empty uv cache, so every file is downloaded and checked; the developer's Pythons, so none is.
    env = child_env(tmp_path / "buyer", checkout=False, UV_CACHE_DIR=str(tmp_path / "uv-cache"),
                    UV_PYTHON_INSTALL_DIR=mcpb.uv_dir(uv, "python"), PYTHONIOENCODING="utf-8")
    started = subprocess.run([uv, *args], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=600)
    assert started.returncode != 0, "uv started the gateway from a lock with a hash no download could match"
    assert "hash mismatch" in started.stderr.lower() and "mcp" in started.stderr, started.stderr[-2000:]
    installed = list(ext.glob(".venv/**/site-packages/*.dist-info"))
    assert installed == [], f"uv refused, but only after installing {[path.name for path in installed]}"
