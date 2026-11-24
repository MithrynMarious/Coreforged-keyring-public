"""Whom a docked tool's call runs as, for the KeyRing: one context variable the gateway sets and the KeyRing reads.

The gateway wraps each tool it docks (cfmcp_gateway._as_principal), and the wrapper runs the tool inside running_as.
The KeyRing reads `principal` on each call. Both reach this module by this one name, coreforged_mcp.cfmcp_principal,
so there is one variable: a second copy of the module would hold a variable of its own, which the other side would
never see.

`principal` holds one of:

- UNSET, outside every wrapped call: code a product runs as it is imported, a thread it starts (but see the two read
  helpers below), a callback with no context. The KeyRing serves no principal there.
- NO_PRINCIPAL, in a wrapped call that runs as no principal: the KeyRing's own tools when no loadout was named at
  launch, and the tools of a plugin that isn't a product.
- LAUNCH_CALLER, in one of the KeyRing's own tools under a loadout named at launch, which run as the caller the launch
  names.
- a product's principal, in a call to one of that product's tools.

running_as sets `principal` and `tool` only where `principal` is UNSET, so the outermost wrapped call decides: a tool
reached from inside another tool's call runs as that call does. An asyncio task started inside a call keeps the call's
principal, since a task copies its context. A thread doesn't, unless the interpreter makes threads inherit it or the code starts the thread in a copy of
the call's context, as the gateway's two read helpers do on purpose: cfmcp_site_scan._within and cfmcp_gate._read_within. A read
they run reaches the KeyRing as the call does, and one that outlives its call keeps that principal until the product is undocked.

The docked principals are those of the products docked now. The gateway adds a product's when it docks and removes it
when it undocks, and the KeyRing serves a product's principal only while it is here, so undocking revokes it at once,
for anything the product left running too.
"""
import contextlib
import contextvars
import threading


class _Mark:
    """A value of `principal` that isn't a principal's name."""

    def __init__(self, name: str):
        self._name = name

    def __repr__(self) -> str:
        return self._name


UNSET = _Mark("UNSET")
NO_PRINCIPAL = _Mark("NO_PRINCIPAL")
LAUNCH_CALLER = _Mark("LAUNCH_CALLER")

principal: contextvars.ContextVar = contextvars.ContextVar("coreforged_principal", default=UNSET)
tool: contextvars.ContextVar = contextvars.ContextVar("coreforged_tool", default=None)

_docked: set[str] = set()
_lock = threading.Lock()  # a product docks on the event loop while a thread it started may be asking


@contextlib.contextmanager
def running_as(who, tool_name: str):
    """Run the block as ``who`` (a principal, NO_PRINCIPAL or LAUNCH_CALLER) in tool ``tool_name``, unless a wrapped
    call already decided whom it runs as, and put both variables back after."""
    if principal.get() is not UNSET:
        yield
        return
    set_principal, set_tool = principal.set(who), tool.set(tool_name)
    try:
        yield
    finally:
        tool.reset(set_tool)
        principal.reset(set_principal)


def add(name: str) -> None:
    """``name``, a docked product's principal, is served from now on."""
    with _lock:
        _docked.add(name)


def remove(name: str) -> None:
    """``name`` is no longer served, whatever still runs as it."""
    with _lock:
        _docked.discard(name)


def is_docked(name) -> bool:
    with _lock:
        return name in _docked


def docked() -> frozenset[str]:
    with _lock:
        return frozenset(_docked)
