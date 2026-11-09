"""PRODUCTHARDEN-285 S-02 round 4: the terminal route adopts on its first run too (the Magistrate, first-hand,
2026-11-01: "Yes, adopt there too").

New file; no existing test is touched. `coreforged-mcp tools` and `call` dock the KeyRing in a child process under
a scratch home (terminal_fixtures), so nothing here touches the developer's home or keystore. The report waits for
the process to end, so the line naming the entry and loadout stays first on stderr.
"""
import json

from terminal_fixtures import first_run_done, home_of, project_of, run_cli

SUMMARY = "Using the coreforged entry in"
REPORT = "KeyRing: first run -- signed"
SIGNED = ("cli_adapters/probe.json", "permissions.json", "secret_manifest.json")


def _world(tmp_path):
    """A project `init` wrote the entry of, and a ring that already has a grant, a binding and an adapter."""
    home, project = home_of(tmp_path), project_of(tmp_path, "proj")
    first_run_done(home)
    ran = run_cli(home, project, "init")
    assert ran.returncode == 0, ran.stderr
    ring = home / ".coreforged" / "keyring"
    (ring / "cli_adapters").mkdir(parents=True, exist_ok=True)
    (ring / "permissions.json").write_text(json.dumps({"default": [], "_default": []}), encoding="utf-8")
    (ring / "secret_manifest.json").write_text(json.dumps({"secrets": {}}), encoding="utf-8")
    (ring / "cli_adapters" / "probe.json").write_text(json.dumps({
        "service": "probe", "secret_name": "probe-token", "env_mapping": {"PROBE_TOKEN": "{secret}"},
        "allowed_commands": ["gh"]}), encoding="utf-8")
    assert not (ring / "control_sigs.json").exists(), "init adopted nothing"
    return home, project, ring


def test_the_first_terminal_run_signs_and_reports_after_the_entry_line(tmp_path):
    home, project, ring = _world(tmp_path)
    ran = run_cli(home, project, "tools")
    assert ran.returncode == 0, ran.stderr
    lines = ran.stderr.strip().splitlines()
    assert lines[0].startswith(SUMMARY), ran.stderr  # the s08 first line holds
    report = [line for line in lines[1:] if line.startswith(REPORT)]
    assert len(report) == 1 and all(identity in report[0] for identity in SIGNED), ran.stderr
    assert (ring / "control_sigs.json").exists()

    again = run_cli(home, project, "tools")  # the next run signs nothing and says nothing more
    assert again.returncode == 0, again.stderr
    assert again.stderr.strip().splitlines() == [lines[0]], again.stderr


def test_an_edit_on_disk_after_the_first_terminal_run_is_refused(tmp_path):
    home, project, ring = _world(tmp_path)
    assert run_cli(home, project, "tools").returncode == 0
    (ring / "permissions.json").write_text(json.dumps({"default": ["*"], "_default": ["*"]}), encoding="utf-8")
    ran = run_cli(home, project, "call", "keyring_list_available")
    assert "'permissions.json' has changed since it was signed" in ran.stdout + ran.stderr, (ran.stdout, ran.stderr)
    assert ran.stderr.startswith(SUMMARY), ran.stderr


def test_the_first_call_on_the_terminal_route_also_adopts(tmp_path):
    home, project, ring = _world(tmp_path)
    ran = run_cli(home, project, "call", "keyring_list_available")
    assert ran.returncode == 0, ran.stderr
    lines = ran.stderr.strip().splitlines()
    assert lines[0].startswith(SUMMARY) and any(line.startswith(REPORT) for line in lines[1:]), ran.stderr
    assert json.loads(ran.stdout) is not None  # the answer is still alone on stdout
    assert (ring / "control_sigs.json").exists()
