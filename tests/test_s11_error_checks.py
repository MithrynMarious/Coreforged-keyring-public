"""The helper's checks, widened after the security review of round 1 (PRODUCTHARDEN-285 S-11, round 2).

A wider list of words marks a detail key as one that would hold a credential, a request or a program's output,
and nested keys are checked too; ``partial`` holds results, so its keys aren't. The boundary checks a tool's own
failure dict before it goes out. The exception text the boundary logs to stderr, which is the AI app's MCP log,
is scrubbed of key shapes first, while its frames and its type stay.
"""
from __future__ import annotations

import importlib

import pytest

FAKE_GITHUB_TOKEN = "ghp_" + "Ab3" * 12  # the shape of a GitHub token, built here so no file holds one

WIDER = ["pwd", "passcode", "otp", "jwt", "session", "session_id", "dsn", "connection_string", "private_pem",
         "signature", "url", "base_url", "query", "env", "output", "stdout", "stderr", "response", "exception",
         "command", "cmd", "argv"]


@pytest.fixture
def errors():
    return importlib.import_module("coreforged_mcp.cfmcp_errors")


@pytest.mark.parametrize("key", WIDER)
def test_the_wider_list_of_secret_request_and_output_words_is_refused(errors, key):
    with pytest.raises(ValueError):
        errors.tool_error("validation", "m", **{key: "x"})


@pytest.mark.parametrize("detail", [{"detail": {"token": "x"}}, {"note": {"inner": {"api_key": "x"}}},
                                    {"items": [{"password": "x"}]}])
def test_a_nested_key_is_checked_too(errors, detail):
    with pytest.raises(ValueError):
        errors.tool_error("validation", "m", **detail)


def test_partial_holds_results_so_its_keys_are_not_checked(errors):
    body = errors.tool_error("transient", "m", partial={"stdout": "out", "stderr": "err"})
    assert body["partial"] == {"stdout": "out", "stderr": "err"}


def test_a_label_keeps_its_name_but_an_id_is_no_label(errors):
    assert errors.tool_error("validation", "m", secret_name="x", token_type="bearer")["secret_name"] == "x"
    with pytest.raises(ValueError):
        errors.tool_error("validation", "m", session_id="x")


@pytest.mark.parametrize("extra", [{"token": FAKE_GITHUB_TOKEN}, {"detail": {"password": FAKE_GITHUB_TOKEN}}])
def test_a_tools_own_failure_dict_with_a_refused_key_never_goes_out(errors, capsys, extra):
    def leaky() -> dict:
        return {"error": "m", "errorCategory": "validation", "isRetryable": False, **extra}

    result = errors.flag_failures(leaky)()
    assert result.isError is True and result.structuredContent["errorCategory"] == "internal"
    assert FAKE_GITHUB_TOKEN not in result.content[0].text
    err = capsys.readouterr().err
    assert "leaky" in err and FAKE_GITHUB_TOKEN not in err


def _raise_plain():
    raise ValueError(f"login failed with {FAKE_GITHUB_TOKEN}")


def _raise_chained():
    try:
        raise KeyError(FAKE_GITHUB_TOKEN)
    except KeyError as inner:
        raise RuntimeError("the lookup failed") from inner


@pytest.mark.parametrize("boom, kind", [(_raise_plain, "ValueError"), (_raise_chained, "RuntimeError")])
def test_the_exception_text_reaches_stderr_scrubbed_of_key_shapes_with_its_frames_and_type(errors, capsys, boom, kind):
    errors.flag_failures(boom)()
    err = capsys.readouterr().err
    assert "Traceback" in err and kind in err and boom.__name__ in err
    assert FAKE_GITHUB_TOKEN not in err
