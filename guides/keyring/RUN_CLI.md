# Running a CLI with a KeyRing credential (`keyring_run_cli`)

Some tools take their credential from an environment variable or from stdin rather than an
HTTP header: a service-account script, `twine`, `gh`, the Supabase CLI. The agent cannot
read the secret, and `keyring_authenticated_request` cannot run a program. `keyring_run_cli`
closes that gap. The KeyRing starts the command with the secret in the command's
environment, returns the output with the secret scrubbed out, and records the call in the
checkout ledger. The value never appears in the tool result.

```
keyring_run_cli(
  service="cloudsql",
  command=["python", "tools/forgemind-mcp/sync.py", "status"],
  working_dir="C:/work/claudecode",
  timeout=300,
  purpose="nightly sync status",
)
→ {"exit_code": 0, "success": true, "stdout": "...", "stderr": "", "command": ["python", "<path>", "status"]}
```

`keyring_list_available` shows the CLI services the launch caller may use under
`cli_services`. Adapters that failed to load, and the reason, appear under `cli_adapter_problems`.

## What is enforced

A call must pass each of these checks. Every call, whether it runs or is refused, is
written to `~/.coreforged/keyring/checkout_ledger.jsonl`.

- **The launch caller.** The caller is `COREFORGED_CALLER` from the gateway's launch
  configuration, never a tool argument. An `agent_id` argument may only agree with it. The
  caller must be granted the adapter's secret in `permissions.json`. A launch with no caller
  runs as `default`, which has no grants. The admin principal is never served here, because
  this tool takes no proof of identity.
- **An adapter.** The service names an adapter. The adapter fixes the secret, the variables
  that carry it, and the programs that may receive it.
- **Pinned code.** An interpreter (`python`, `node`, `npx`, `sh`, ...) runs only a script
  its adapter pins in `argv_prefixes`. Inline code (`-c`, `-m`, `-e`, stdin) is refused, and
  so are flags that change what runs (`-O`, `-i`, `-X` other than `utf8`). A script path may
  not contain `..`. It must match the pin both as written and with symlinks resolved, and
  it launches by the pin's absolute path. A relative pin resolves against the adapter's
  **pin root**, a directory the operator names in the launch environment. It never resolves
  against the caller's `working_dir`, so a copy of the script elsewhere is refused.
- **Programs by name.** Other programs run by bare name, never by path and never as a
  `.cmd`/`.bat` shim, because a shim runs through `cmd.exe` and re-parses the arguments. No
  command runs through a shell. On Windows, `npm` and `npx` launch as a pinned Node
  install's `node.exe` (set `KEYRING_NODE_DIR` for an install outside `%ProgramFiles%\nodejs`).
- **A sanitized environment.** The command gets a copy of the gateway's environment with
  credential-looking variables (`*TOKEN*`, `*SECRET*`, `*PASSWORD*`, `*API_KEY*`, ...)
  and the KeyRing's own configuration (`KEYRING_*`, `COREFORGED_*`) removed. The adapter's
  variables are set after that.
- **Scrubbed output.** stdout and stderr are returned with the secret replaced by
  `***REDACTED***`. That covers the whole value, its JSON-escaped form, and for a
  service-account key its private-key lines. stdout is capped at the last 4,000 characters
  and stderr at the last 2,000.
- **A bounded run.** `timeout` is 1 to 3600 seconds, 120 by default. When it expires, the
  command and every process it started are killed.
- **Key material.** Private-key material, such as a service-account JSON or a PEM block,
  goes only to a pinned script. A secret the manifest lists as `git-signing`, or any OpenSSH
  private key, is refused outright.

## Adapters

### Built in: `cloudsql`

This adapter serves ForgeMind's Cloud SQL scripts. It injects the machine's
service-account key as `FORGEMIND_CLOUDSQL_SA_JSON`.

| Setting | Value |
|---|---|
| Secret | `forgemind-<FORGEMIND_MACHINE>-sa-key`, where `FORGEMIND_MACHINE` comes from the gateway's launch environment (`claudecode` when unset) |
| Programs | `python`, `python3` |
| Pinned scripts | `tools/forgemind-mcp/cloud.py`, `sync.py`, `sync_live_check.py`, `migrations/migrate.py`, `tools/perpendicular_lens/cross_grid.py` |
| Pin root | `KEYRING_FORGEMIND_ROOT`: the absolute path of the checkout that holds those scripts. Until it is set, every `cloudsql` command is refused. |

### Your own adapters

Put a JSON file in `~/.coreforged/keyring/cli_adapters/`. It is read on every call, so
adding a service needs no code change and no restart.

```json
{
  "service": "mytool",
  "description": "Deploy with mytool",
  "secret_name": "mytool-token",
  "env_mapping": {"MYTOOL_TOKEN": "{secret}"},
  "allowed_commands": ["python"],
  "argv_prefixes": [["python", "scripts/deploy.py"]],
  "pin_root_env": "MYTOOL_REPO"
}
```

| Key | Meaning |
|---|---|
| `service` | The name callers use: lower-case letters, digits, `-` and `_`. |
| `secret_name` | The KeyRing secret to inject. |
| `env_mapping` | Variable → `"{secret}"` for the value, or literal text (`"__token__"`). |
| `allowed_commands` | Programs by bare name. |
| `argv_prefixes` | `[interpreter, script]` pins, required for any interpreter. Absolute paths, or relative to `pin_root_env`. |
| `pin_root_env` | The launch-environment variable naming the directory that relative pins resolve against. |
| `stdin_inject` | `true` to also send the secret on stdin, for tools like `docker login --password-stdin`. |
| `executable_pins` | Pin a program to one binary: `{"supabase": {"env": "KEYRING_SUPABASE_EXE", "windows_default": ["Supabase", "supabase.exe"]}}`. |

The registry applies these rules to every adapter:

- Adapter files are data only. A `.py` file in the folder is ignored, because loading it
  would run code inside the KeyRing.
- A file cannot reuse a built-in adapter's name. If two files claim the same name, neither
  is used.
- An adapter may not set a variable that decides which code runs, where configuration is
  read from, or where a connection goes. Examples are `PATH`, `PYTHON*`, `NODE_*`, `HOME`,
  `*_PROXY`, `GIT_*` and `LD_*`.

Binary adapters such as `gh`, `twine` or `npm` work the same way. Their subcommands and
flags are not checked yet, though. `gh api --hostname …` or `twine --repository-url …`
would send the token wherever the caller says. Grant such secrets only to callers you
would trust with the token itself.

## A second machine: putting its own key on its own ring

This section uses Sparta running ForgeMind's Cloud SQL sync as the example. No City code is
needed beyond the checkout that holds the pinned scripts.

1. Install the product: `pip install "coreforged-mcp>=1.1.0"`.
2. Put the machine's key on the ring and grant it to the caller the gateway runs as:

   ```bash
   python -m coreforged_mcp.plugins.keyring.intake add forgemind-sparta-sa-key \
       --from-file /path/to/sparta-sa-key.json --grant sparta --service cloudsql
   ```

   The key is encrypted into `~/.coreforged/keyring/.secrets.json`, recorded in the
   manifest, and granted to `sparta` in `permissions.json`. The output names only the
   secret, the store and the grant. Use `--replace` to rotate. A grant to `default`,
   `_default` or the admin principal is refused.
3. Launch the gateway with the caller, the machine and the pin root in its environment
   (`.mcp.json`):

   ```json
   "coreforged": {
     "command": "coreforged-mcp",
     "args": ["run"],
     "env": {
       "COREFORGED_PLUGINS": "keyring",
       "COREFORGED_CALLER": "sparta",
       "FORGEMIND_MACHINE": "sparta",
       "KEYRING_FORGEMIND_ROOT": "C:\\work\\claudecode"
     }
   }
   ```

4. Restart the gateway, since it reads the store location when it starts. Check that
   `keyring_list_available` lists `cloudsql` under `cli_services`.
5. Run: `keyring_run_cli(service="cloudsql", command=["python", "tools/forgemind-mcp/sync.py", "status"], working_dir="C:/work/claudecode")`.
6. Delete the key file you took in.

On Windows, a bare `python` resolves to the directory of the interpreter process running
the gateway, and Windows searches that directory before PATH. For a gateway installed in a
venv, that is the venv's *base* Python, which does not have the venv's packages. You have
two options:

- Install the pinned scripts' dependencies into that interpreter.
- Give the gateway's own interpreter as the first element of the command, for example
  `C:\work\venv\Scripts\python.exe`. That is the only interpreter accepted by path.

## Honest limits

- **Process-level trust.** Any process running as the same user can read the master key
  and the store directly, and can write an adapter file. The KeyRing keeps the value out of
  the agent's context and tool results. It does not defend against a hostile program
  running as the same user.
- **A best-effort scrubber.** The output filter catches the value and its common
  fragments. A pinned script that transforms and prints the secret would get it past the
  filter. That is why only pinned, reviewed code may receive a secret.
- **The pinned script's arguments are the caller's.** The pin decides which code runs, not
  what the caller tells it to do.
- **Windows timeouts.** On Windows, the timeout kills the process tree through `taskkill /T`.
  A process that detaches from the tree before the timeout can survive it.
