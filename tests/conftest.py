"""Every test runs against this checkout's code, never an installed copy of the package.

See checkout_fixtures.py for why. The path is set here, before any test module is collected, because a
module-level `import coreforged_mcp` in a test file runs at collection, and a package imported once
stays imported.
"""
import sys

import pytest

import checkout_fixtures as checkout

# src/ first: an installed coreforged-mcp can't answer `import coreforged_mcp` while this checkout's is ahead of it.
while str(checkout.SRC) in sys.path:
    sys.path.remove(str(checkout.SRC))
sys.path.insert(0, str(checkout.SRC))


@pytest.fixture(autouse=True)
def _a_test_never_leaves_a_copy_of_the_package_from_elsewhere_behind():
    yield
    fresh = checkout.new_foreign_modules()
    assert not fresh, (
        "this test brought in module(s) of the package from outside this checkout's src/ (" + str(checkout.SRC)
        + "), so an installed copy could be answering later tests: "
        + ", ".join(f"{name} from {file}" for name, file in fresh))
