"""Build CoreForged's Claude Desktop extension, coreforged-<version>.mcpb (UNBOXING-228 S-17).

    python packaging/mcpb/build.py --version 1.4.2    a release: the bundle pins coreforged-mcp==1.4.2 from PyPI
    python packaging/mcpb/build.py --wheel PATH       a walk build: the bundle carries this coreforged-mcp wheel

    --out DIR              where the .mcpb goes (default: packaging/mcpb/dist)
    --exclude-newer TIME   lock as of this UTC time (default: now). The same inputs and TIME give the same bytes.
                           A release with a kept lock uses that lock's own time.
    --schema PATH          the MCPB v0.4 schema to check manifest.json against (default: schema/ beside this file)
    --uv PATH              the uv to lock and test-start with (default: the one on PATH)

The bundle is a launcher. It holds manifest.json, src/coreforged_launch.py, icon.png, a pyproject.toml whose one
dependency is coreforged-mcp==<version>, and the uv.lock that pins it and every package under it by hash. Desktop starts
it with `uv run --frozen --no-build`, so a buyer's machine installs exactly what the lock says, from wheels, and never
resolves or compiles anything (the ToolUniverse failure in the S-17 test results). The build:

1. stages the files in a temporary folder and locks them there: a release with a kept lock (locks/<version>.uv.lock)
   uses it, after `uv lock --check`; a release without one locks, and keeps the lock once the packed bundle passes
   check_bundle;
2. checks that the lock pins the gateway at this version, from PyPI or from the carried wheel, every package by hash,
   and that its wheels serve a machine of each platform the manifest lists (check_wheels);
3. starts the staged bundle the way Desktop does, in an empty home, and puts the tools it lists in the manifest;
4. checks manifest.json against the schema and check_manifest's rules, packs the bundle and checks the packed file.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import string
import subprocess
import sys
import tempfile
import time
import tomllib
import zipfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCHEMA = HERE / "schema" / "mcpb-manifest-v0.4.schema.json"
LAUNCHER = "src/coreforged_launch.py"
ICON = "icon.png"
# Every file a bundle holds, apart from the one wheel a walk build carries in wheels/.
BUNDLE_FILES = ("icon.png", "manifest.json", "pyproject.toml", "src/coreforged_launch.py", "uv.lock")
PYPI = "https://pypi.org/simple"
# Every zip entry carries this date and these attributes, so the same files pack to the same bytes on any machine.
ZIP_DATE = (1980, 1, 1, 0, 0, 0)
# The machines each platform in the manifest stands for, since MCPB's `platforms` names only the OS: for each, the
# platform_machine its markers see, and the wheel platform tags that fit it under CPython 3.12.
MACHINES = {
    "win32 x64": ("win32", "AMD64", ("win_amd64",)),
    "win32 arm64": ("win32", "ARM64", ("win_arm64",)),
    "darwin arm64": ("darwin", "arm64", ("arm64", "universal2")),
    "darwin x64": ("darwin", "x86_64", ("x86_64", "universal2", "intel")),
}
# Each release's uv.lock, kept as <version>.uv.lock. A release's build uses its kept lock when there is one; the first
# build of a release keeps the lock it made here and prints what it changes from the previous release's, so a
# dependency change is reviewed before the release is signed and shipped. Walk builds keep nothing.
LOCKS = HERE / "locks"
# The machines a release must serve, beyond one machine for each platform the manifest lists. Settled on 2026-10-20:
# the extension supports Windows x64 and Apple Silicon Macs, and not Intel Macs or Windows on ARM, where a buyer sets
# CoreForged up with pipx and `coreforged-mcp init --client claude-desktop` instead. So this stays empty: the build
# requires one machine for each platform and reports Intel Macs and Windows on ARM.
REQUIRED_MACHINES: tuple[str, ...] = ()


class BuildError(Exception):
    """A bundle that breaks one of the build's rules. The message says which."""


def wheel_version(wheel_name: str) -> str:
    """The version in a coreforged-mcp wheel's file name (name-version-python-abi-platform.whl)."""
    parts = wheel_name.split("-")
    if not wheel_name.endswith(".whl") or len(parts) < 5 or parts[0] != "coreforged_mcp":
        raise BuildError(f"{wheel_name} isn't a coreforged-mcp wheel")
    return parts[1]


def render_pyproject(version: str, exclude_newer: str, wheel_name: str | None = None) -> str:
    """The bundle's pyproject.toml. A walk build's names the carried wheel as the gateway's source."""
    sources = "" if wheel_name is None else (
        f'\n[tool.uv.sources]\ncoreforged-mcp = {{ path = "wheels/{wheel_name}" }}\n')
    template = string.Template((HERE / "pyproject.template.toml").read_text(encoding="utf-8"))
    return template.substitute(version=version, exclude_newer=exclude_newer, sources=sources)


def render_manifest(version: str, tools: list[dict]) -> dict:
    """manifest.json: the template, with the gateway's version and the tools a real start listed."""
    manifest = json.loads((HERE / "manifest.template.json").read_text(encoding="utf-8"))
    manifest["version"] = version
    manifest["tools"] = tools
    return manifest


def check_manifest(manifest: dict, version: str, schema: Path = SCHEMA) -> str:
    """Raise BuildError for a manifest that breaks the schema or a build rule. Returns what it was checked against."""
    if schema.is_file():
        import jsonschema  # mcp depends on it, so the gateway's environment has it
        try:
            jsonschema.validate(manifest, json.loads(schema.read_text(encoding="utf-8")))
        except jsonschema.ValidationError as e:
            raise BuildError(f"manifest.json breaks the MCPB v0.4 schema at {list(e.absolute_path)}: {e.message}")
        checked = f"the MCPB v0.4 schema ({schema.name})"
    else:
        # The schema's own required fields, at the top and in "server", as of 2026-10-13.
        missing = [key for key in ("name", "version", "description", "author", "server") if key not in manifest]
        missing += [f"server.{key}" for key in ("type", "entry_point", "mcp_config")
                    if key not in manifest.get("server", {})]
        if missing:
            raise BuildError(f"manifest.json lacks {', '.join(missing)}")
        checked = f"the schema's required fields only, as there is no schema at {schema}"
    server = manifest["server"]
    args = server["mcp_config"].get("args", [])
    rules = [
        (manifest["name"] == "coreforged", "the extension's name is coreforged: it is the extension's identity"),
        (manifest["version"] == version, f"the version is the gateway's, {version}"),
        (server["type"] == "uv", "the server is a uv server"),
        (server["entry_point"] == LAUNCHER, f"the entry point is {LAUNCHER}"),
        (args[:1] == ["run"] and "--frozen" in args, "Desktop starts it with `uv run --frozen`, which never resolves"),
        ("--no-build" in args, "it starts with --no-build, so a buyer's machine never compiles anything"),
        (not any(arg.startswith("--with") for arg in args), "it never starts with --with, which resolves again"),
        (manifest.get("tools_generated") is True, "tools_generated is true, because products add tools"),
        (any(tool.get("name") == "coreforged_status" for tool in manifest.get("tools", [])),
         "the tools come from a real start, which lists coreforged_status"),
    ]
    broken = [rule for ok, rule in rules if not ok]
    if broken:
        raise BuildError("manifest.json breaks the rule that " + "; and that ".join(broken))
    return checked


def _hashed(package: dict) -> bool:
    files = [*package.get("wheels", []), *([package["sdist"]] if "sdist" in package else [])]
    return bool(files) and all(str(f.get("hash", "")).startswith("sha256:") for f in files)


def check_lock(lock_text: str, version: str, wheel_name: str | None = None, wheel_sha256: str | None = None) -> int:
    """Raise BuildError unless uv.lock pins coreforged-mcp at exactly this version, from PyPI for a release or from the
    carried wheel for a walk build (by that wheel's sha256, when given), and pins every package it installs by hash.
    Returns the package count."""
    packages = tomllib.loads(lock_text).get("package", [])
    gateway = [package for package in packages if package.get("name") == "coreforged-mcp"]
    if len(gateway) != 1:
        raise BuildError(f"uv.lock holds {len(gateway)} coreforged-mcp entries, not one")
    found, source = gateway[0].get("version"), gateway[0].get("source")
    if found != version:
        raise BuildError(f"uv.lock pins coreforged-mcp {found}, not {version}")
    wanted = {"path": f"wheels/{wheel_name}"} if wheel_name else {"registry": PYPI}
    if source != wanted:
        raise BuildError(f"uv.lock takes coreforged-mcp from {source}, not {wanted}")
    unhashed = [package["name"] for package in packages
                if {"registry", "path"} & set(package.get("source", {})) and not _hashed(package)]
    if unhashed:
        raise BuildError(f"uv.lock has no sha256 for {', '.join(unhashed)}")
    pinned = [entry.get("hash") for entry in gateway[0].get("wheels", [])]
    if wheel_sha256 is not None and pinned != [f"sha256:{wheel_sha256}"]:
        raise BuildError(f"uv.lock pins the carried wheel as {pinned}, but the wheel's sha256 is {wheel_sha256}")
    return len(packages)


def _wheel_fits(filename: str, machine: str) -> bool:
    """Does the wheel with this file name (name-version[-build]-python-abi-platform.whl) install on this machine under
    CPython 3.12?"""
    os_name, _, arches = MACHINES[machine]
    pythons, abis, platforms = (tags.split(".") for tags in filename.removesuffix(".whl").split("-")[-3:])
    python_fits = any((tag in ("py3", "py312") and "none" in abis)
                      or (tag == "cp312" and bool({"cp312", "abi3", "none"} & set(abis)))
                      or (re.fullmatch(r"cp3\d+", tag) is not None and int(tag[3:]) <= 12 and "abi3" in abis)
                      for tag in pythons)
    if os_name == "win32":
        platform_fits = any(tag == "any" or tag in arches for tag in platforms)
    else:  # macosx_<major>_<minor>_<arch>
        platform_fits = any(tag == "any" or (tag.startswith("macosx_") and tag.split("_", 3)[-1] in arches)
                            for tag in platforms)
    return python_fits and platform_fits


def _needed(packages: dict, machine: str) -> set[str]:
    """The locked packages this machine installs: the project's dependencies and theirs, with the extras each edge
    asks for, wherever the edge's marker holds for the machine."""
    from packaging.markers import Marker  # pytest and pip both depend on packaging
    os_name, arch, _ = MACHINES[machine]
    windows = os_name == "win32"
    env = {"sys_platform": os_name, "platform_system": "Windows" if windows else "Darwin",
           "os_name": "nt" if windows else "posix", "platform_machine": arch, "implementation_name": "cpython",
           "platform_python_implementation": "CPython", "python_version": "3.12", "python_full_version": "3.12.11",
           "implementation_version": "3.12.11", "platform_release": "", "platform_version": "", "extra": ""}
    seen, queue = set(), [("coreforged-desktop", ())]
    while queue:
        name, extras = queue.pop()
        if (name, extras) in seen:
            continue
        if name not in packages:
            raise BuildError(f"uv.lock names {name} as a dependency but doesn't lock it")
        seen.add((name, extras))
        package = packages[name]
        edges = [*package.get("dependencies", []),
                 *(edge for extra in extras for edge in package.get("optional-dependencies", {}).get(extra, []))]
        queue += [(edge["name"], tuple(edge.get("extra", ()))) for edge in edges
                  if "marker" not in edge or Marker(edge["marker"]).evaluate(env)]
    return {name for name, _ in seen}


def wheel_gaps(lock_text: str, platforms: list[str]) -> dict[str, list[str]]:
    """For each machine of each platform the manifest lists, the locked packages it installs that have no wheel for it.
    `uv run --no-build` refuses to start there; an empty list means the machine is served."""
    locked = tomllib.loads(lock_text).get("package", [])
    packages = {package["name"]: package for package in locked}
    if len(packages) != len(locked):
        raise BuildError("uv.lock locks a package at more than one version, and the wheel check reads one per package")
    unknown = [platform for platform in platforms if all(os_name != platform for os_name, _, _ in MACHINES.values())]
    if unknown:
        raise BuildError(f"the wheel check knows no machines for {', '.join(unknown)}")
    gaps = {}
    for machine, (os_name, _, _) in MACHINES.items():
        if os_name in platforms:
            gaps[machine] = sorted(
                name for name in _needed(packages, machine) if "virtual" not in packages[name].get("source", {})
                and not any(_wheel_fits(wheel.get("filename") or wheel["url"].rsplit("/", 1)[-1], machine)
                            for wheel in packages[name].get("wheels", [])))
    return gaps


def check_wheels(lock_text: str, platforms: list[str]) -> dict[str, list[str]]:
    """Raise BuildError unless each platform the manifest lists has a machine that installs every package it needs from
    wheels, and every machine in REQUIRED_MACHINES does. Returns wheel_gaps for the build's report."""
    gaps = wheel_gaps(lock_text, platforms)
    unserved = [platform for platform in platforms
                if not any(not missing for machine, missing in gaps.items() if MACHINES[machine][0] == platform)]
    short = [machine for machine in REQUIRED_MACHINES if gaps.get(machine)]
    if unserved or short:
        problems = [f"{platform} has no machine they serve" for platform in unserved]
        problems += [f"{machine} isn't served, though REQUIRED_MACHINES lists it" for machine in short]
        missing = "; ".join(f"{machine} has none for {', '.join(names)}" for machine, names in gaps.items() if names)
        raise BuildError(f"uv.lock's wheels leave a gap: {'; '.join(problems)}. Missing wheels: {missing}")
    return gaps


def stage(folder: Path, version: str, exclude_newer: str, wheel: Path | None = None) -> None:
    """Put the bundle's files, apart from uv.lock and manifest.json, in an empty folder. Text goes in with LF endings,
    so a Windows checkout and a Mac one stage the same bytes."""
    (folder / "src").mkdir(parents=True)
    launcher = (HERE / LAUNCHER).read_text(encoding="utf-8")
    (folder / LAUNCHER).write_text(launcher, encoding="utf-8", newline="\n")
    shutil.copyfile(HERE / ICON, folder / ICON)
    if wheel is not None:
        (folder / "wheels").mkdir()
        shutil.copyfile(wheel, folder / "wheels" / wheel.name)
    pyproject = render_pyproject(version, exclude_newer, wheel.name if wheel else None)
    (folder / "pyproject.toml").write_text(pyproject, encoding="utf-8", newline="\n")


def lock(folder: Path, uv: str, *check: str) -> None:
    """`uv lock` in the staged folder, or with "--check", confirm that the lock already there still answers its
    pyproject.toml, changing nothing."""
    done = subprocess.run([uv, "lock", *check], cwd=folder, capture_output=True, text=True, encoding="utf-8")
    if done.returncode:
        raise BuildError(f"uv lock {' '.join(check)} failed:\n{done.stderr.strip()}")


def release_lock(version: str) -> Path:
    return LOCKS / f"{version}.uv.lock"


def previous_release_lock(version: str) -> Path | None:
    """The kept lock of the latest release before this version, by version order, or None."""
    from packaging.version import InvalidVersion, Version
    earlier = []
    for path in LOCKS.glob("*.uv.lock"):
        try:
            kept = Version(path.name.removesuffix(".uv.lock"))
        except InvalidVersion:
            raise BuildError(f"{path.name} in {LOCKS} isn't named <version>.uv.lock") from None
        if kept < Version(version):
            earlier.append((kept, path))
    return max(earlier)[1] if earlier else None


def lock_cutoff(lock_text: str) -> str:
    """The time a lock was resolved as of (its exclude-newer)."""
    cutoff = tomllib.loads(lock_text).get("options", {}).get("exclude-newer")
    if not cutoff:
        raise BuildError("the lock records no exclude-newer, so a rebuild couldn't resolve as it did")
    return cutoff


def lock_changes(old_text: str, new_text: str) -> list[str]:
    """What a new lock changes from an old one, a line per package: added (+), removed (-), or changed (~), whether its
    version changed or only the files it pins."""
    def index(text: str) -> dict:
        return {package["name"]: (package.get("version"), sorted(
                    (str(entry.get("url") or entry.get("filename")), str(entry.get("hash")))
                    for entry in [*package.get("wheels", []), *([package["sdist"]] if "sdist" in package else [])]))
                for package in tomllib.loads(text).get("package", [])}
    old, new = index(old_text), index(new_text)
    lines = []
    for name in sorted(old.keys() | new.keys()):
        if name not in old:
            lines.append(f"+ {name} {new[name][0]}")
        elif name not in new:
            lines.append(f"- {name} {old[name][0]}")
        elif old[name][0] != new[name][0]:
            lines.append(f"~ {name} {old[name][0]} -> {new[name][0]}")
        elif old[name][1] != new[name][1]:
            lines.append(f"~ {name} {new[name][0]}: the files or hashes it pins changed")
    return lines


def uv_dir(uv: str, which: str) -> str:
    """The folder `uv cache dir` or `uv python dir` names for this machine."""
    done = subprocess.run([uv, which, "dir"], capture_output=True, text=True, encoding="utf-8")
    if done.returncode:
        raise BuildError(f"uv {which} dir failed:\n{done.stderr.strip()}")
    return done.stdout.strip()


def desktop_env(home: Path, **extra: str) -> dict:
    """The environment Desktop gives the server: a plain one, the manifest's env, and here an empty home folder of the
    build's own, so the buyer's or the developer's plugins and loadouts can't change what it lists."""
    from mcp.client.stdio import get_default_environment
    env = json.loads((HERE / "manifest.template.json").read_text(encoding="utf-8"))["server"]["mcp_config"]["env"]
    return {**get_default_environment(), **env, "HOME": str(home), "USERPROFILE": str(home), **extra}


async def start_like_desktop(folder: Path, uv: str, env: dict, timeout: float = 600) -> tuple[float, list, str]:
    """Start the bundle in ``folder`` with the manifest's command, as Desktop does, and list its tools over stdio.
    Returns the seconds from launch to the end of initialize, the tools, and what the server wrote to stderr."""
    import anyio
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    config = json.loads((HERE / "manifest.template.json").read_text(encoding="utf-8"))["server"]["mcp_config"]
    args = [arg.replace("${__dirname}", str(folder)).replace("${/}", os.sep) for arg in config["args"]]
    started = time.monotonic()
    with tempfile.TemporaryFile("w+", encoding="utf-8") as errlog:
        with anyio.fail_after(timeout):
            async with stdio_client(StdioServerParameters(command=uv, args=args, env=env), errlog=errlog) as streams:
                async with ClientSession(*streams) as session:
                    await session.initialize()
                    ready = time.monotonic() - started
                    tools = (await session.list_tools()).tools
        errlog.seek(0)
        return ready, tools, errlog.read()


def manifest_tools(tools: list) -> list[dict]:
    """The manifest's tools: each tool's name and the first line of its description, in name order."""
    entries = []
    for tool in sorted(tools, key=lambda tool: tool.name):
        summary = (tool.description or "").strip().splitlines()
        entries.append({"name": tool.name, "description": summary[0].strip()} if summary else {"name": tool.name})
    return entries


def pack(folder: Path, out: Path) -> None:
    """Zip the bundle's files, and only those: never .venv, which a test start leaves in the folder."""
    names = sorted([*BUNDLE_FILES, *(f"wheels/{wheel.name}" for wheel in (folder / "wheels").glob("*.whl"))])
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w") as archive:
        for name in names:
            info = zipfile.ZipInfo(name, date_time=ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o644 << 16
            archive.writestr(info, (folder / name).read_bytes())


def check_bundle(mcpb: Path, schema: Path = SCHEMA) -> dict:
    """Check a packed .mcpb as Desktop will receive it: exactly the bundle's files, the manifest (check_manifest), the
    lock (check_lock, check_wheels), and a pyproject that pins the same version under the same Python. Raises
    BuildError."""
    with zipfile.ZipFile(mcpb) as archive:
        names = set(archive.namelist())
        wheels = sorted(name for name in names if name.startswith("wheels/"))
        if names != {*BUNDLE_FILES, *wheels} or len(wheels) > 1 or any(name.count("/") != 1 for name in wheels):
            raise BuildError(f"{mcpb.name} holds {sorted(names)}, not the bundle's files and at most one wheel")
        manifest = json.loads(archive.read("manifest.json"))
        version = manifest.get("version", "")
        wheel_name = wheels[0].split("/", 1)[1] if wheels else None
        if wheel_name is not None and wheel_version(wheel_name) != version:
            raise BuildError(f"the carried wheel is {wheel_name}, but the manifest says {version}")
        wheel_sha256 = hashlib.sha256(archive.read(wheels[0])).hexdigest() if wheels else None
        checked = check_manifest(manifest, version, schema)
        lock_text = archive.read("uv.lock").decode("utf-8")
        packages = check_lock(lock_text, version, wheel_name, wheel_sha256)
        gaps = check_wheels(lock_text, manifest["compatibility"]["platforms"])
        project = tomllib.loads(archive.read("pyproject.toml").decode("utf-8"))["project"]
    if project.get("dependencies") != [f"coreforged-mcp=={version}"]:
        raise BuildError(f"pyproject.toml depends on {project.get('dependencies')}, not coreforged-mcp=={version}")
    if project.get("requires-python") != manifest["compatibility"]["runtimes"]["python"]:
        raise BuildError("pyproject.toml and manifest.json name different Pythons")
    return {"version": version, "wheel": wheel_name, "packages": packages, "tools": len(manifest["tools"]),
            "checked": checked, "gaps": gaps, "exclude_newer": lock_cutoff(lock_text)}


def build(version: str, wheel: Path | None, out_dir: Path, exclude_newer: str | None, schema: Path,
          uv: str) -> tuple[Path, dict, Path | None]:
    """Build the .mcpb and check the packed file (check_bundle). A release with a kept lock uses that lock and its
    exclude-newer; any other build locks as of ``exclude_newer``, or now. A release's first build keeps its lock only
    once the packed bundle passes check_bundle. Returns the .mcpb, check_bundle's report, and the lock it kept, if any."""
    import anyio

    kept = release_lock(version) if wheel is None else None
    reuse = kept is not None and kept.is_file()
    if reuse:
        cutoff = lock_cutoff(kept.read_text(encoding="utf-8"))
        if exclude_newer not in (None, cutoff):
            raise BuildError(f"{kept.name} was locked as of {cutoff}: build without --exclude-newer, or delete the "
                             "kept lock to lock this release again")
        exclude_newer = cutoff
    exclude_newer = exclude_newer or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    folder = Path(tempfile.mkdtemp(prefix="cf-mcpb-"))
    home = Path(tempfile.mkdtemp(prefix="cf-mcpb-home-"))
    try:
        stage(folder, version, exclude_newer, wheel)
        if reuse:
            (folder / "uv.lock").write_text(kept.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
            lock(folder, uv, "--check")
        else:
            lock(folder, uv)
        digest = hashlib.sha256(wheel.read_bytes()).hexdigest() if wheel else None
        lock_text = (folder / "uv.lock").read_text(encoding="utf-8")
        check_lock(lock_text, version, wheel.name if wheel else None, digest)
        check_wheels(lock_text, render_manifest(version, [])["compatibility"]["platforms"])
        # The empty home keeps the developer's plugins out of the tool list. uv's cache and Pythons stay the
        # developer's, which an empty home would hide on a Mac (~/.cache/uv), so the test start downloads nothing.
        env = desktop_env(home, UV_CACHE_DIR=uv_dir(uv, "cache"), UV_PYTHON_INSTALL_DIR=uv_dir(uv, "python"))
        _, tools, _ = anyio.run(start_like_desktop, folder, uv, env)
        manifest = render_manifest(version, manifest_tools(tools))
        check_manifest(manifest, version, schema)
        text = json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
        (folder / "manifest.json").write_text(text, encoding="utf-8", newline="\n")
        out = out_dir / f"coreforged-{version}.mcpb"
        pack(folder, out)
        report = check_bundle(out, schema)
        if kept is None or reuse:
            return out, report, None
        LOCKS.mkdir(exist_ok=True)
        kept.write_text(lock_text, encoding="utf-8", newline="\n")
        return out, report, kept
    finally:
        shutil.rmtree(folder, ignore_errors=True)
        shutil.rmtree(home, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="build.py", description="Build CoreForged's Claude Desktop extension.")
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--version", help="a release: pin coreforged-mcp==VERSION from PyPI")
    what.add_argument("--wheel", type=Path, help="a walk build: carry this coreforged-mcp wheel in the bundle")
    parser.add_argument("--out", type=Path, default=HERE / "dist", help="where the .mcpb goes")
    parser.add_argument("--exclude-newer", help="lock as of this UTC time, such as 2026-10-13T20:00:00Z (default: now;"
                        " a release with a kept lock uses that lock's)")
    parser.add_argument("--schema", type=Path, default=SCHEMA, help="the MCPB v0.4 schema to check against")
    parser.add_argument("--uv", default=shutil.which("uv") or "uv", help="the uv to lock and test-start with")
    args = parser.parse_args(argv)
    try:
        if args.wheel is not None and not args.wheel.is_file():
            raise BuildError(f"{args.wheel} isn't a file")
        version = wheel_version(args.wheel.name) if args.wheel is not None else args.version
        out, report, kept = build(version, args.wheel, args.out, args.exclude_newer, args.schema, args.uv)
    except BuildError as e:
        print(f"build.py: {e}", file=sys.stderr)
        return 1
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    print(f"Built {out}")
    source = f"carried as {report['wheel']}" if report["wheel"] else "from PyPI"
    print(f"  coreforged-mcp {report['version']}, {source}"
          + f"; {report['packages']} packages locked as of {report['exclude_newer']}; {report['tools']} tools")
    if args.wheel is None and kept is None:
        print(f"  used the kept lock, {release_lock(version).name}, which `uv lock --check` found up to date")
    if kept is not None:
        previous = previous_release_lock(version)
        print(f"  kept its lock as {kept}: commit it with the release, and review what it changes"
              + (f" from {previous.name}:" if previous else " (there's no earlier release lock to compare with)"))
        if previous is not None:
            changes = lock_changes(previous.read_text(encoding="utf-8"), kept.read_text(encoding="utf-8"))
            for line in changes or ["(no change)"]:
                print(f"    {line}")
    print(f"  checked against {report['checked']}")
    served = [machine for machine, missing in report["gaps"].items() if not missing]
    print(f"  every package it installs has a wheel on: {', '.join(served)}")
    for machine, missing in report["gaps"].items():
        if missing:
            print(f"  no wheel on {machine} for {', '.join(missing)}, so with --no-build it can't start there")
    print(f"  {out.stat().st_size:,} bytes, sha256 {digest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
