"""One shape for every tool failure: the helper that builds it and the boundary that sends it.

PRODUCTHARDEN-285 S-11, round 1. ``cfmcp_errors.tool_error`` builds a plain dict: the reader's sentence
under ``error``, an ``errorCategory`` and an ``isRetryable`` flag, with ``tried`` and ``partial`` when
they apply. ``cfmcp_errors.flag_failures`` wraps a tool's function where the tool is registered. A
failure reaches the client with MCP's ``isError`` set and the body as structured content. A success
arrives as it does without the wrapper. An exception arrives in the internal shape, which names the
tool and the exception's type and holds nothing else from it.

The boundary tests run over a real in-memory MCP connection, as the plan's probes did. No shipped tool
is wired yet; the tools here live in this file.
"""
from __future__ import annotations

import asyncio
import importlib
import inspect
import json
from typing import Literal

import pytest
from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import create_connected_server_and_client_session

# Fake values, the first shaped like an API key. If either ever reaches an answer, the shape leaked.
LEAK_MARK = "sk-test-9f8e7d6c5b4a39281706aa"  # pragma: allowlist secret
GIVEN_VALUE = "correct-horse-battery-staple-test"
OWN_KEYS = ("error", "errorCategory", "isRetryable")

Mode = Literal["strict", "loose"]  # an annotation only this module can resolve


@pytest.fixture
def errors():
    return importlib.import_module("coreforged_mcp.cfmcp_errors")


# The helper.

def test_the_body_is_a_plain_dict_holding_the_sentence_a_category_and_a_retry_flag(errors):
    body = errors.tool_error("validation", "base_url could not be parsed.")
    assert type(body) is dict
    assert body == {"error": "base_url could not be parsed.", "errorCategory": "validation", "isRetryable": False}
    assert list(body) == list(OWN_KEYS)


def test_the_five_categories_are_the_named_ones(errors):
    assert tuple(errors.CATEGORIES) == ("transient", "validation", "business", "permission", "internal")


@pytest.mark.parametrize("category, retryable", [("transient", True), ("validation", False), ("business", False),
                                                 ("permission", False), ("internal", False)])
def test_retryable_defaults_to_true_for_transient_and_false_for_the_rest(errors, category, retryable):
    assert errors.tool_error(category, "m")["isRetryable"] is retryable


def test_the_retry_flag_may_be_set_either_way_outside_a_business_rule(errors):
    assert errors.tool_error("transient", "The command timed out and may have run.", retryable=False)["isRetryable"] is False
    assert errors.tool_error("permission", "m", retryable=True)["isRetryable"] is True


def test_a_business_rule_failure_is_never_retryable(errors):
    assert errors.tool_error("business", "A signing key never leaves the keyring.")["isRetryable"] is False
    with pytest.raises(ValueError):
        errors.tool_error("business", "A signing key never leaves the keyring.", retryable=True)


@pytest.mark.parametrize("category", ["fatal", "Transient", "error", "", None])
def test_a_category_outside_the_five_is_refused(errors, category):
    with pytest.raises(ValueError):
        errors.tool_error(category, "m")


@pytest.mark.parametrize("message", ["", "   ", None, 42])
def test_the_sentence_must_be_words(errors, message):
    with pytest.raises((TypeError, ValueError)):
        errors.tool_error("validation", message)


def test_tried_and_partial_appear_only_when_there_is_something_to_say(errors):
    plain = errors.tool_error("transient", "m")
    assert "tried" not in plain and "partial" not in plain
    assert "tried" not in errors.tool_error("transient", "m", tried=[])
    body = errors.tool_error("transient", "m", tried=["minted a fresh token and sent once more"], partial={"rows": 3})
    assert body["tried"] == ["minted a fresh token and sent once more"] and body["partial"] == {"rows": 3}
    assert errors.tool_error("transient", "m", tried="sent once more")["tried"] == ["sent once more"]


def test_the_detail_a_tool_already_sends_keeps_its_keys(errors):
    body = errors.tool_error("transient", "m", status="unreachable", service="google_ads", exit_code=2,
                             secret_name="ADS_TOKEN")
    assert body == {"error": "m", "errorCategory": "transient", "isRetryable": True, "status": "unreachable",
                    "service": "google_ads", "exit_code": 2, "secret_name": "ADS_TOKEN"}


@pytest.mark.parametrize("key", ["token", "access_token", "refreshToken", "api_key", "apiKey", "key", "private_key",
                                 "secret", "client_secret", "password", "passwd", "authorization", "Authorization",
                                 "auth_header", "cookie", "credentials", "headers", "params", "parameters",
                                 "arguments", "args", "kwargs", "body", "request_body", "payload", "traceback",
                                 "stack_trace"])
def test_a_detail_key_shaped_like_a_secret_or_a_request_is_refused_and_its_value_is_not_echoed(errors, key):
    with pytest.raises(ValueError) as refused:
        errors.tool_error("validation", "m", **{key: LEAK_MARK})
    assert LEAK_MARK not in str(refused.value)


@pytest.mark.parametrize("key", OWN_KEYS)
def test_detail_cannot_overwrite_the_bodys_own_keys(errors, key):
    with pytest.raises((TypeError, ValueError)):
        errors.tool_error("validation", "m", **{key: "x"})


# The boundary, over a real MCP connection.

def _app(errors):
    """Tools registered through the boundary, and one success registered without it, to compare."""
    app = FastMCP("s11-shape")

    def refuse(base_url: str, mode: Mode = "strict") -> dict:
        """A failure the tool knows about."""
        return errors.tool_error("validation", "base_url could not be parsed.", hint="Pass a full https:// address.")

    async def refuse_later() -> dict:
        """A failure the tool knows about, from an async tool."""
        return errors.tool_error("transient", "The service did not answer in time.", tried=["sent once more"])

    def answer(service: str, mode: Mode = "strict") -> dict:
        """A success."""
        return {"service": service, "mode": mode, "rows": [1, 2]}

    def fault(login: str) -> dict:
        """An exception whose text holds the argument and a key-shaped value."""
        raise ValueError(f"login failed for {login} with {LEAK_MARK}")

    async def fault_later(login: str) -> dict:
        """The same from an async tool, with the key-shaped value as the whole exception text."""
        raise KeyError(LEAK_MARK)

    for fn in (refuse, refuse_later, answer, fault, fault_later):
        app.add_tool(errors.flag_failures(fn), name=fn.__name__)
    app.add_tool(answer, name="answer_without_the_boundary")
    return app


def _over_mcp(app, *calls):
    async def scenario():
        async with create_connected_server_and_client_session(app._mcp_server) as client:
            listed = {tool.name: tool for tool in (await client.list_tools()).tools}
            return listed, [await client.call_tool(name, arguments) for name, arguments in calls]
    return asyncio.run(scenario())


def test_a_failure_arrives_with_is_error_set_and_the_body_as_structured_content(errors):
    _, (refused,) = _over_mcp(_app(errors), ("refuse", {"base_url": "ftp://example.test"}))
    body = {"error": "base_url could not be parsed.", "errorCategory": "validation", "isRetryable": False,
            "hint": "Pass a full https:// address."}
    assert refused.isError is True
    assert refused.structuredContent == body
    assert len(refused.content) == 1 and json.loads(refused.content[0].text) == body


def test_an_async_tools_failure_is_flagged_the_same_way(errors):
    _, (late,) = _over_mcp(_app(errors), ("refuse_later", {}))
    body = {"error": "The service did not answer in time.", "errorCategory": "transient", "isRetryable": True,
            "tried": ["sent once more"]}
    assert late.isError is True
    assert late.structuredContent == body and json.loads(late.content[0].text) == body


def test_a_success_arrives_exactly_as_it_does_without_the_boundary(errors):
    arguments = {"service": "ga4", "mode": "loose"}
    listed, (through, without) = _over_mcp(_app(errors), ("answer", arguments),
                                           ("answer_without_the_boundary", arguments))
    assert through.isError is False
    assert through.content == without.content and through.structuredContent == without.structuredContent
    assert json.loads(through.content[0].text) == {"service": "ga4", "mode": "loose", "rows": [1, 2]}
    assert listed["answer"].inputSchema == listed["answer_without_the_boundary"].inputSchema
    assert listed["answer"].outputSchema == listed["answer_without_the_boundary"].outputSchema


@pytest.mark.parametrize("tool, fault_type", [("fault", "ValueError"), ("fault_later", "KeyError")])
def test_an_exception_arrives_in_the_internal_shape_with_no_exception_text_and_no_arguments(errors, tool, fault_type):
    _, (fault,) = _over_mcp(_app(errors), (tool, {"login": GIVEN_VALUE}))
    assert fault.isError is True
    body = fault.structuredContent
    assert set(body) == set(OWN_KEYS)
    assert body["errorCategory"] == "internal" and body["isRetryable"] is False
    assert tool in body["error"] and fault_type in body["error"]
    assert json.loads(fault.content[0].text) == body
    for seen in [*(part.text for part in fault.content), json.dumps(body)]:
        for leak in (LEAK_MARK, GIVEN_VALUE, "login failed", "Error executing tool", "Traceback"):
            assert leak not in seen


def test_the_traceback_goes_to_stderr_and_never_to_the_client(errors, capsys):
    _, (fault,) = _over_mcp(_app(errors), ("fault", {"login": GIVEN_VALUE}))
    err = capsys.readouterr().err
    assert "Traceback" in err and "ValueError" in err
    assert "Traceback" not in fault.content[0].text


def test_the_boundary_keeps_a_tools_kind_name_and_function(errors):
    async def later() -> dict:
        return {}

    def now() -> dict:
        return {}

    assert inspect.iscoroutinefunction(errors.flag_failures(later))
    assert not inspect.iscoroutinefunction(errors.flag_failures(now))
    assert errors.flag_failures(now).__name__ == "now" and errors.flag_failures(now).__wrapped__ is now


def test_the_internal_shape_names_the_tool_it_was_registered_as(errors):
    def boom() -> dict:
        raise RuntimeError(LEAK_MARK)

    result = errors.flag_failures(boom, "keyring_usage")()
    assert result.isError is True
    assert "keyring_usage" in result.structuredContent["error"] and "RuntimeError" in result.structuredContent["error"]
    assert LEAK_MARK not in result.content[0].text


def test_a_success_passes_through_the_wrapper_as_the_same_object(errors):
    answer = {"rows": [1]}
    assert errors.flag_failures(lambda: answer)() is answer


def test_an_interrupt_is_not_turned_into_an_answer(errors):
    def stop() -> dict:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        errors.flag_failures(stop)()
