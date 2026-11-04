"""One shape for every tool failure, and the boundary that sends it.

A tool reports a failure it knows about by returning ``tool_error(...)``, a plain dict:

    error          the sentence for the reader, worded as the tool already words it
    errorCategory  transient, validation, business, permission or internal
    isRetryable    whether the same call may simply be made again
    tried          what was done here before giving up, only when something was
    partial        the part of the work that finished, only when some of it did

with any other detail the tool sends beside its sentence. Code that calls a tool's function directly
still gets that dict.

``flag_failures(fn)`` wraps a tool's function where the tool is registered. A failure then reaches the
client with MCP's isError set, carrying the body twice: as structured content and as JSON text. A
success passes through untouched. An exception becomes the internal shape, which names the tool and
the exception's type and nothing else. The exception's own text can hold a value the tool was given,
so it goes to the server's stderr with the traceback, never into the answer.

The category tells an agent what to do next: try again (transient), change the call (validation),
explain the rule to the person it works for (business), ask for access (permission), or report the
fault (internal).
"""
from __future__ import annotations

import functools
import inspect
import json
import re
import sys
import traceback
from typing import Any, Callable

from mcp.types import CallToolResult, TextContent

CATEGORIES = ("transient", "validation", "business", "permission", "internal")

# The internal shape's sentence. DRAFT wording, waiting for approval.
INTERNAL_SENTENCE = ("DRAFT: {tool} stopped on an unexpected fault inside CoreForged ({fault}). It may not "
                     "have finished its work. The details went to the server's log, not into this answer.")

_OWN_KEYS = frozenset({"error", "errorCategory", "isRetryable", "tried", "partial"})

# A detail key made of one of these words would hold a credential, a request's contents or a stack
# trace, so the helper refuses it. A key that ends in a label word names a thing without holding it
# ("secret_name"), so it stays.
_REFUSED_WORDS = frozenset({
    "secret", "password", "passwd", "passphrase", "token", "authorization", "auth", "bearer", "cookie",
    "cookies", "credential", "credentials", "apikey", "key", "params", "parameters", "arguments", "args",
    "kwargs", "headers", "header", "body", "payload", "traceback", "stack", "stacktrace",
})
_LABEL_WORDS = frozenset({"name", "names", "id", "ids", "kind", "type", "count"})


def _words(key: str) -> list[str]:
    snake = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", key)
    return [word for word in re.split(r"[^a-z0-9]+", snake.lower()) if word]


def _refused(key: str) -> bool:
    words = _words(key)
    if len(words) > 1 and words[-1] in _LABEL_WORDS:
        return False
    return any(word in _REFUSED_WORDS for word in words)


def tool_error(category: str, message: str, *, retryable: bool | None = None,
               tried: str | list[str] | None = None, partial: Any = None, **detail: Any) -> dict[str, Any]:
    """The body for a failure a tool knows about, as a plain dict.

    ``retryable`` defaults to True for a transient failure and to False for the rest. A business-rule
    failure is never retryable, so asking for one raises. ``tried`` (a sentence, or a list of them) and
    ``partial`` join the body only when there is something to say. Any other keyword joins it as
    detail, unless its name says it would hold a credential, a request's contents or a stack trace.
    Every refusal names keys, never their values.
    """
    if not isinstance(category, str) or category not in CATEGORIES:
        raise ValueError("errorCategory must be one of: " + ", ".join(CATEGORIES))
    if not isinstance(message, str):
        raise TypeError("a failure's sentence must be a string")
    if not message.strip():
        raise ValueError("a failure's sentence can't be empty")
    if retryable is None:
        retryable = category == "transient"
    elif not isinstance(retryable, bool):
        raise TypeError("retryable must be True, False or None")
    if category == "business" and retryable:
        raise ValueError("a business-rule failure is never retryable")
    taken = sorted(set(detail) & _OWN_KEYS)
    if taken:
        raise ValueError("detail can't set the body's own keys: " + ", ".join(taken))
    refused = sorted(key for key in detail if _refused(key))
    if refused:
        raise ValueError("detail keys that would hold a credential, a request or a stack trace: "
                         + ", ".join(refused))
    body: dict[str, Any] = {"error": message, "errorCategory": category, "isRetryable": retryable}
    if tried is not None:
        steps = [tried] if isinstance(tried, str) else list(tried)
        if not all(isinstance(step, str) for step in steps):
            raise TypeError("tried must be a sentence or a list of sentences")
        if steps:
            body["tried"] = steps
    if partial is not None:
        body["partial"] = partial
    body.update(detail)
    return body


def _flag(result: Any) -> Any:
    """A failure's body as MCP's error result; anything else as it came."""
    if isinstance(result, dict) and "errorCategory" in result:
        text = json.dumps(result, indent=2, ensure_ascii=False, default=str)
        return CallToolResult(isError=True, content=[TextContent(type="text", text=text)],
                              structuredContent=json.loads(text))
    return result


def _fault(tool: str, exc: Exception) -> CallToolResult:
    """The internal shape for an exception, with its traceback sent to stderr only."""
    stream = sys.stderr
    if stream is not None:  # with no stderr, print would fall back to stdout, which carries the protocol
        try:
            print(f"{tool} stopped on {type(exc).__name__}; its traceback follows.", file=stream)
            traceback.print_exception(type(exc), exc, exc.__traceback__, file=stream)
        except (OSError, ValueError):  # a broken stderr must not stop the answer
            pass
    return _flag(tool_error("internal", INTERNAL_SENTENCE.format(tool=tool, fault=type(exc).__name__)))


def flag_failures(fn: Callable[..., Any], tool_name: str | None = None) -> Callable[..., Any]:
    """``fn``, a tool's function, wrapped for registration under ``tool_name`` (``fn``'s name by default).

    A returned ``tool_error`` body goes out as MCP's error result, a success goes out untouched, and an
    exception goes out in the internal shape. The wrapper keeps ``fn``'s kind (a coroutine function
    stays one), its name and its signature, so FastMCP reads the same parameters from it. A
    KeyboardInterrupt, a SystemExit or a cancellation passes through.

    A tool whose return annotation gives it an output schema (``-> str`` does) can't send a failure
    this way, because FastMCP checks a returned error result against that schema. Annotate such a
    tool ``-> dict``.
    """
    tool = tool_name or getattr(fn, "__name__", "tool")
    if inspect.iscoroutinefunction(fn):
        @functools.wraps(fn)
        async def flagged(*args: Any, **kwargs: Any) -> Any:
            try:
                result = await fn(*args, **kwargs)
            except Exception as exc:
                return _fault(tool, exc)
            return _flag(result)
    else:
        @functools.wraps(fn)
        def flagged(*args: Any, **kwargs: Any) -> Any:
            try:
                result = fn(*args, **kwargs)
            except Exception as exc:
                return _fault(tool, exc)
            return _flag(result)
    return flagged
