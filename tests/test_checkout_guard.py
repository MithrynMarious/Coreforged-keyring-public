"""The tests run this checkout's code, and an installed copy can't answer one silently
(EPIC-UPGRADEPATH-265, bullet 3c). See checkout_fixtures.py for the whole mechanism.

Each guard is shown against a seeded failure: a scratch package put first on a path of its own stands in
for the installed copy, so the guards are proven on a machine that has no installed copy at all.
"""
import ast
import importlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import checkout_fixtures as checkout
from checkout_fixtures import child_env

TESTS = Path(__file__).resolve().parent
GUARD = "tests/test_checkout_guard.py::test_the_package_the_tests_import_is_this_checkouts"


def _stand_in_for_the_installed_copy(tmp_path) -> Path:
    """A scratch package named coreforged_mcp. Returns the folder that holds it, the way a site-packages
    folder holds the installed one."""
    folder = tmp_path / "installed"
    (folder / "coreforged_mcp").mkdir(parents=True)
    (folder / "coreforged_mcp" / "__init__.py").write_text("", encoding="utf-8")
    return folder


# --- the package the tests import --------------------------------------------------------------------------

def test_the_package_the_tests_import_is_this_checkouts():
    spec = importlib.util.find_spec("coreforged_mcp")
    assert spec is not None and spec.origin and checkout.inside_checkout(spec.origin), (
        f"coreforged_mcp resolves to {spec and spec.origin}, outside this checkout's src/ ({checkout.SRC}): "
        "an installed copy is answering the tests")
    package = importlib.import_module("coreforged_mcp")
    assert checkout.inside_checkout(package.__file__), package.__file__


def test_no_module_of_the_package_came_from_anywhere_else():
    assert checkout.LOADED_AT_START == [], (
        "the package was already loaded from outside this checkout's src/ when the tests started (a plugin or "
        f"a -p option imported it first): {checkout.LOADED_AT_START}")
    assert checkout.foreign_modules() == [], f"loaded from outside this checkout's src/: {checkout.foreign_modules()}"


def test_a_copy_first_on_the_path_is_named_by_the_helpers(tmp_path):
    """A child interpreter that imports the stand-in before checkout_fixtures loads, as a -p plugin could."""
    folder = _stand_in_for_the_installed_copy(tmp_path)
    code = ("import json, sys; sys.path.insert(0, sys.argv[1]); import coreforged_mcp; sys.path.insert(0, sys.argv[2]); "
            "import checkout_fixtures as c; "
            "print(json.dumps({'foreign': c.foreign_modules(), 'at_start': c.LOADED_AT_START, "
            "'copy_inside': c.inside_checkout(coreforged_mcp.__file__), "
            "'ours_inside': c.inside_checkout(str(c.SRC / 'coreforged_mcp' / '__init__.py'))}))")
    ran = subprocess.run([sys.executable, "-c", code, str(folder), str(TESTS)], capture_output=True, text=True,
                         env=child_env(checkout=False), timeout=120)
    assert ran.returncode == 0, ran.stderr
    seen = json.loads(ran.stdout)
    copy = [["coreforged_mcp", str(folder / "coreforged_mcp" / "__init__.py")]]
    assert seen == {"foreign": copy, "at_start": copy, "copy_inside": False, "ours_inside": True}


def test_the_guard_test_fails_when_an_installed_copy_answers(tmp_path):
    """The real guard test, run by a real pytest whose process imported the stand-in before pytest started."""
    folder = _stand_in_for_the_installed_copy(tmp_path)
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import coreforged_mcp; import pytest; "
            "sys.exit(pytest.main(sys.argv[2:]))")
    ran = subprocess.run([sys.executable, "-c", code, str(folder), GUARD, "-p", "no:cacheprovider", "-q", "-rf"],
                         cwd=str(checkout.CHECKOUT), capture_output=True, text=True, timeout=300,
                         env=child_env(checkout=False, PYTHONDONTWRITEBYTECODE="1"))
    out = ran.stdout + ran.stderr
    assert ran.returncode == 1, out
    assert f"FAILED {GUARD}" in out, out
    assert str(folder / "coreforged_mcp") in out, "the failure names the copy that answered"


def test_the_test_that_leaves_a_copy_from_elsewhere_behind_is_the_one_that_errors(tmp_path):
    """conftest.py's check, run by a real pytest over a test of its own that plants a module of the package from
    outside this checkout: that test errors at teardown and names the module, and the next test is not failed for it."""
    planted = tmp_path / "elsewhere" / "coreforged_mcp" / "planted.py"
    (tmp_path / "test_plants_a_module.py").write_text(
        "import sys, types\n\n\n"
        "def test_plants_one():\n"
        "    module = types.ModuleType('coreforged_mcp.planted')\n"
        f"    module.__file__ = {str(planted)!r}\n"
        "    sys.modules['coreforged_mcp.planted'] = module\n\n\n"
        "def test_is_not_failed_for_it():\n"
        "    pass\n", encoding="utf-8")
    code = "import sys; sys.path.insert(0, sys.argv[1]); import pytest; sys.exit(pytest.main(sys.argv[2:]))"
    ran = subprocess.run([sys.executable, "-c", code, str(TESTS), "-p", "conftest", "-p", "no:cacheprovider", "-q",
                          "-rfE", str(tmp_path / "test_plants_a_module.py")],
                         cwd=str(tmp_path), capture_output=True, text=True, timeout=300,
                         env=child_env(checkout=False, PYTHONDONTWRITEBYTECODE="1"))
    out = ran.stdout + ran.stderr
    assert ran.returncode == 1, out
    assert "ERROR test_plants_a_module.py::test_plants_one" in out and str(planted) in out, out
    assert "test_is_not_failed_for_it" not in out.split("short test summary info")[-1], out
    assert "2 passed, 1 error" in out, out  # the planting test's call passed and its teardown errored; the next test passed


# --- the Python a test starts ---------------------------------------------------------------------------------

def test_child_env_names_the_checkout_and_nothing_else_of_the_developers(monkeypatch, tmp_path):
    monkeypatch.setenv("PYTHONPATH", "somewhere-else")
    monkeypatch.setenv("UP265_KEEP", "1")
    monkeypatch.setenv("UP265_DROP", "1")
    env = child_env(tmp_path, drop=("UP265_DROP",), USERNAME="")
    assert env["PYTHONPATH"] == str(checkout.SRC), "the checkout's src/ and no other path"
    assert env["HOME"] == env["USERPROFILE"] == str(tmp_path) and env["USERNAME"] == ""
    assert env["UP265_KEEP"] == "1" and "UP265_DROP" not in env
    assert "PYTHONPATH" not in child_env(checkout=False), "a bare-layout child gets no path to fall through to"
    assert os.environ["PYTHONPATH"] == "somewhere-else", "this process's own environment is untouched"


_PROCESS_STARTS = {
    ("subprocess", name) for name in ("run", "Popen", "call", "check_call", "check_output", "getoutput", "getstatusoutput")}
_OTHER_STARTS = {
    ("os", name) for name in ("system", "popen", "startfile", "execv", "execve", "execl", "execle", "execlp", "execlpe",
                              "execvp", "execvpe", "spawnl", "spawnle", "spawnlp", "spawnlpe", "spawnv", "spawnve",
                              "spawnvp", "spawnvpe")} | {
    ("multiprocessing", "Process"), ("multiprocessing", "Pool"), ("pty", "spawn"),
    ("asyncio", "create_subprocess_exec"), ("asyncio", "create_subprocess_shell")}


def _has_a_child_env_call(node) -> bool:
    return any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id.endswith("child_env")
               for n in ast.walk(node))


def process_starts_without_the_checkout(source: str) -> list[str]:
    """What is wrong, line by line, with the Pythons ``source`` starts: a start with no environment from
    child_env, a start this scan can't read, or a wrapper named *child_env that doesn't call child_env."""
    tree = ast.parse(source)
    built_by_child_env = {target.id for node in ast.walk(tree) if isinstance(node, ast.Assign)
                          and _has_a_child_env_call(node.value) for target in node.targets if isinstance(target, ast.Name)}
    problems = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "subprocess" or (
                isinstance(node, ast.Import) and any(a.name == "subprocess" and a.asname for a in node.names)):
            problems.append(f"line {node.lineno}: import subprocess plainly, so its calls can be read")
        if isinstance(node, ast.FunctionDef) and node.name.endswith("child_env") and not _has_a_child_env_call(node):
            problems.append(f"line {node.lineno}: {node.name} doesn't call child_env")
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)):
            continue
        start = (node.func.value.id, node.func.attr)
        if start in _OTHER_STARTS:
            problems.append(f"line {node.lineno}: {start[0]}.{start[1]} starts a process this scan can't give an environment")
        elif start in _PROCESS_STARTS:
            env = next((k.value for k in node.keywords if k.arg == "env"), None)
            if env is None:
                problems.append(f"line {node.lineno}: {start[0]}.{start[1]} has no env=, so the child gets whatever this one has")
            elif not (_has_a_child_env_call(env) or (isinstance(env, ast.Name) and env.id in built_by_child_env)):
                problems.append(f"line {node.lineno}: {start[0]}.{start[1]}'s env= isn't made by child_env")
    return problems


SEEDED = {
    "no env=": "import subprocess\nsubprocess.run(['x'])\n",
    "this process's environment": "import os, subprocess\nsubprocess.run(['x'], env=os.environ)\n",
    "an environment made by hand": "import os, subprocess\nsubprocess.run(['x'], env={**os.environ})\n",
    "a name made by hand": "import os, subprocess\nenv = dict(os.environ)\nsubprocess.Popen(['x'], env=env)\n",
    "os.system": "import os\nos.system('x')\n",
    "from subprocess import": "from subprocess import run\nrun(['x'], env=None)\n",
    "a wrapper that doesn't call child_env": "def _child_env(home):\n    return {}\n",
}
FINE = {
    "child_env inline": "import subprocess\nsubprocess.run(['x'], env=child_env())\n",
    "child_env through a name": "def f():\n    env = child_env(None)\n    subprocess.Popen(['x'], env=env)\n",
    "a wrapper that calls it": "def _child_env(home):\n    return child_env(home)\nsubprocess.run(['x'], env=_child_env(1))\n",
    "no process at all": "import os\nos.path.join('a', 'b')\n",
}


@pytest.mark.parametrize("what", list(SEEDED))
def test_the_scan_names_each_way_a_test_could_start_a_python_without_the_checkout(what):
    assert process_starts_without_the_checkout(SEEDED[what]), what


@pytest.mark.parametrize("what", list(FINE))
def test_the_scan_leaves_alone_a_python_that_is_given_the_checkout(what):
    assert process_starts_without_the_checkout(FINE[what]) == [], what


# Files that start a process and need no checkout in it, with why.
EXEMPT = {
    "test_pmm_wheel.py": "pip builds a wheel from a scratch copy of the project; nothing in that process imports the package",
}


def test_every_test_that_starts_a_python_gives_it_the_checkout():
    problems = {}
    for path in sorted(TESTS.glob("*.py")):
        if path.name in EXEMPT or path.name == "checkout_fixtures.py":
            continue
        found = process_starts_without_the_checkout(path.read_text(encoding="utf-8"))
        if found:
            problems[path.name] = found
    assert problems == {}, problems
