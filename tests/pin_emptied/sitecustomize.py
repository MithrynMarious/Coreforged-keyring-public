"""The tests' own sitecustomize, for a child process that a test starts while the shared fixture (tests/conftest.py) has
the release pin empty. terminal_fixtures.pin_emptied puts this folder first on the child's PYTHONPATH, and nothing else
does. When the child imports the kit check, its pin is emptied, as a development or test build has it, so an unsigned
test kit docks unchecked in the child as it does in the test's own process. Nothing in the package reads this file or
this folder, and the wheel ships only src/coreforged_mcp (pyproject.toml, [tool.setuptools.packages.find])."""
import sys

_KIT_CHECK = "coreforged_mcp.cfmcp_kit_signature"


class _ThePinIsEmpty:
    """Finds the kit check with the finders after it, and empties its pin once the module has run."""

    def find_spec(self, name, path=None, target=None):
        if name != _KIT_CHECK:
            return None
        for finder in sys.meta_path:
            if finder is self or not hasattr(finder, "find_spec"):
                continue
            spec = finder.find_spec(name, path, target)
            if spec is not None:
                break
        else:
            return None
        run = spec.loader.exec_module

        def exec_module(module):
            run(module)
            module.RELEASE_PUBLIC_KEY = ""

        spec.loader.exec_module = exec_module
        return spec


sys.meta_path.insert(0, _ThePinIsEmpty())
