"""The opt-in that makes a missing real console a failure, as DAM_REQUIRE_BROWSER does for a missing browser.

A test that needs a console of its own (a hidden one on Windows, a pty pair elsewhere) skips where none can be made, and a skip reads
as a pass. On the City host's run, and on any runner that is meant to have one, set COREFORGED_REQUIRE_CONSOLE=1 and the same test
fails instead:

    set COREFORGED_REQUIRE_CONSOLE=1 & py -3 -m pytest tests/test_wb1f_console_notes.py tests/test_wb1g_other_prompts.py

A test calls `missing(why)` where it would have skipped.
"""
import os

import pytest

REQUIRE = "COREFORGED_REQUIRE_CONSOLE"


def required() -> bool:
    return os.environ.get(REQUIRE) == "1"


def missing(why: str):
    """The test needed a real console and could not get one: a failure when COREFORGED_REQUIRE_CONSOLE=1, else a skip."""
    if required():
        pytest.fail(f"{REQUIRE}=1 and no console could be had: {why}", pytrace=False)
    pytest.skip(why)
