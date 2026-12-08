# Reviewing this repo

A short guide for anyone reading this code, a person or an agent: what it is, where to look, and how to check it.

## What it is
- **A gateway** (`src/coreforged_mcp/cfmcp_gateway.py`) docks MCP plugins behind one server. Native plugins load in its process, and proxy plugins run as their own processes.
- **The KeyRing** (`src/coreforged_mcp/plugins/keyring/`) keeps an AI agent's API keys in an encrypted store. Its master key sits in the OS keystore (`cfkr_keystore.py`):
  - DPAPI on Windows;
  - the Keychain on macOS;
  - the Secret Service on Linux.
- **An agent never sees a key.** It calls tools that use the key for it:
  - `keyring_authenticated_request` makes an HTTP call that the server builds;
  - `keyring_run_cli` runs a pinned command with the key in its environment.

  Either way, the reply comes back with the key scrubbed out.

## Where to start reading
| What | Where |
|---|---|
| Where a key may go: each secret is bound to exact hosts, over https only | `_host_binding` and `keyring_authenticated_request`, in `cfkr_server.py` |
| No redirects on a credentialed call, so a 3xx can't carry a key to another host | `cfkr_safe_http.py` |
| Writing the store: it's re-read under a lock, and only the keys a caller names change | `update_store`, in `cfkr_crypto.py` |
| Kit signing: an Ed25519 release key is pinned in the wheel, and unchecked-hash `.pyc` files are refused | `cfmcp_kit_signature.py` |
| Tests that can't touch the machine they run on: each runs in a scratch home, against this checkout's code | `tests/conftest.py` |

## What it doesn't protect against
Any process running as the same user can read the master key. The KeyRing keeps keys out of an agent's conversation and out of its tool results. It doesn't stop code that already runs as the owner (`guides/keyring/RUN_CLI.md`, "Process-level trust").

## Running the tests
```bash
pip install -e ".[test]"
pytest -q
```

In a sandboxed run on a Mac, 6,105 tests pass and 172 skip, in about four and a half minutes. Sixteen fail:
- **Thirteen, in six files that use the real OS keystore:**
  - `test_harden_s01_legacy_backup_sweep.py` and `test_harden_s01_rotation_backup.py`;
  - `test_harden_s02_r2_strict_env_and_dock.py` and `test_harden_s02_r4_terminal_route.py`;
  - `test_s116_intake.py` and `test_s14_keyring_secrets.py`.

  The sandbox withheld the Keychain, and they weren't run against a real one.
- **Three, in `test_f129_remove_drops_empty_caller.py`:** they expect the removal tool to remove a key at once. In 1.5.5 the tool waits for the owner to confirm, and these tests haven't caught up.

## Secret scanning
gitleaks finds no leaks in this repo's history or in its files. Its matches, all in `tests/`, are synthetic fixtures. This product scrubs and detects secrets, so its tests feed it secret-shaped strings: private-key header prefixes, made-up crypto vectors, `curl -u` strings and placeholder keys. Each one is listed by its fingerprint in `.gitleaksignore`, so any new finding, even in `tests/`, still fails the scan.

## What this copy leaves out
The paid products that dock into the gateway, with their tests and their guides, ship separately from [coreforged.com](https://coreforged.com).

## How it was built
It was built with AI agents working under Kenneth Lines's direction. Nearly every commit message (1,164 of 1,169) names the agent and the model behind the change.
