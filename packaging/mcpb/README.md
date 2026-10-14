# CoreForged for Claude Desktop (`.mcpb`)

This folder builds `coreforged-<version>.mcpb`. It's a Claude Desktop extension: the buyer double-clicks it, Desktop installs it, and CoreForged's tools reach a new conversation with no terminal. It was built for UNBOXING-228 S-17.

## What the bundle is

The bundle is a launcher, not a copy of the gateway. It holds five files:

| File                       | What it does                                                                                                                                                                    |
| -------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `manifest.json`            | Desktop's description of the extension. It's made from `manifest.template.json`, with the version and the tools that a real start listed                                         |
| `pyproject.toml`           | Made from `pyproject.template.toml`. Its one dependency is `coreforged-mcp==<version>`, under Python 3.12                                                                         |
| `uv.lock`                  | Pins the gateway and every package under it by sha256                                                                                                                            |
| `src/coreforged_launch.py` | Starts `coreforged-mcp run`, with the loadout that `~/.coreforged/desktop.json` names, or with the defaults when that file is missing, unreadable or names a loadout that isn't installed |
| `icon.png`                 | **A placeholder** (a gold diamond) until Glasswright's mark replaces it                                                                                                           |

Desktop starts it with `uv run --frozen --no-build --directory <extension folder> <extension folder>/src/coreforged_launch.py`.

- `--frozen` installs exactly what the lock says and never resolves again. An extension started with `uv run --with .` breaks for good once a dependency leaves PyPI.
- `--no-build` installs only wheels, so a buyer's machine never compiles anything. On a machine that a locked package has no wheel for, the start stops with uv's own message.
- The buyer's identity, keys and products stay in `~/.coreforged`. Installing, updating or removing the extension never touches them.

## Building

From the repository root, with uv on PATH:

```
python packaging/mcpb/build.py --version 1.4.2     # a release: pins coreforged-mcp==1.4.2 from PyPI
python packaging/mcpb/build.py --wheel PATH        # a walk build: the bundle carries this wheel
```

The `.mcpb` goes to `packaging/mcpb/dist/`. Pass `--out` to put it somewhere else.

- **What the build does.** It locks in a temporary folder and starts the staged bundle the way Desktop does, in an empty home folder, so the manifest lists the tools a real start lists.
- **What it checks before it reports success.**
  - The lock pins the gateway at the manifest's version, from PyPI or from the carried wheel by its sha256.
  - Every package in the lock is pinned by hash.
  - The manifest meets the MCPB v0.4 schema and the build's rules: `uv run --frozen --no-build`, never `--with`, and the name `coreforged`.
  - The lock's wheels serve at least one machine of each platform the manifest lists (`check_wheels`). The build prints which machines every package has a wheel for, and which packages each other machine lacks.
  - The zip holds the five files above, plus the wheel in a walk build, and nothing else.
- **Reproducing a build.** The build prints the time it locked as of. `--exclude-newer <that time>` with the same inputs gives the same bytes.
- **Each release keeps its lock** in `locks/<version>.uv.lock`.
  - **The first build of a release** locks, keeps the lock there once the packed bundle passes every check, and prints what the lock changes from the previous release's: each package added, removed or changed. Commit the lock with the release, and review those changes before the release is signed.
  - **A later build of the same release** uses the kept lock and its time, after `uv lock --check` confirms the lock still matches. A different `--exclude-newer` is refused. To lock a release again, delete its kept lock.
  - **Walk builds** keep nothing.

## Tests

`tests/test_mcpb_bundle.py`. The fast tests need no network.

The two slow tests share one bundle built from the checkout:

- **The starts.** The first starts the bundle the way Desktop does: cold, with an empty uv cache and no Python, then warm. It prints both times.
- **A tampered hash.** The second changes one hash in an unpacked copy's `uv.lock` and starts it with an empty cache. It expects uv to refuse with a hash mismatch, with no package installed.

To run them:

```
CF_MCPB_SLOW=1 python -m pytest tests/test_mcpb_bundle.py -m mcpb_slow -s
```

Each start with an empty cache downloads about 90 MB.

## Waiting on others

- **The extension's words are DRAFT** until the Magistrate's wording pass. That's `display_name` ("CoreForged") and `description` ("Your CoreForged products and KeyRing, inside Claude.") in `manifest.template.json`.
- **The icon** is a placeholder until Glasswright's mark replaces it.
- **The privacy policy URL** (`privacy_policies`) is added when the Magistrate confirms it.
- **Which machines a release must serve** is the Magistrate's call. MCPB's `platforms` can name only `win32` and `darwin`, and Intel Macs and Windows on ARM have no cryptography wheel today. His answer goes into `REQUIRED_MACHINES` in `build.py`, and the build then fails if any machine listed there lacks a wheel.

## The schema

`schema/` holds the MCPB v0.4 manifest schema, unchanged, with the MCPB project's `LICENSE`. `schema/SOURCE.md` says where both came from. Without the schema file, `build.py` would check only the schema's required fields. `--schema` points it at another copy.
