"""Secret names whose destination is declared, and names retired from the ring (S-67, S-72, S-45).

A declared name (adapters/cfkr_google_ads.py, adapters/cfkr_google_analytics.py, adapters/cfkr_anthropic.py)
travels only where its declaration says: a header, a path, a query parameter, a token endpoint's form body,
on one host. A CLI adapter is none of those, so no adapter, built in or yours, may receive a declared or a
retired name. The registry refuses such an adapter when it loads, and keyring_run_cli refuses the
secret again before it is read. keyring_authenticated_request's generic path is none of those
either: a declared name goes only by its own route, the google-ads route (S-72) or the DAM route
(BIAB-261 S-45), each of which builds the request itself. Each route is one product's, and the names
that go by it are that product's keys (route_principal).

The Anthropic API key is the one declared name whose route is no product's: it goes only by the
KeyRing's Anthropic proxy, which builds the request itself, and it is the key of the principal the
proxy runs as.
"""
from __future__ import annotations

import importlib.util
import os
import sys

_KEYRING_DIR = os.path.dirname(os.path.abspath(__file__))
# Shared with cfkr_intake.py: one copy of each adapter's declarations per process, loaded by path under
# a name of its own, so another 'adapters' package on sys.path can never stand in for it.
_MODULE = "_coreforged_keyring_adapters_google_ads"
_ANALYTICS_MODULE = "_coreforged_keyring_adapters_google_analytics"
_ANTHROPIC_MODULE = "_coreforged_keyring_adapters_anthropic"
# Whose route each adapter's names go by, as that product's KeyRing principal: Paid Media Manager's Google Ads names and
# Digital Analytics Manager's GA4, Search Console and PageSpeed names. Each is that product's key, which a "*" grant
# reaches only for the product itself (cfkr_server._may_use). The gateway's product table gives each product the same.
# The Anthropic API key goes by the KeyRing's Anthropic proxy, which is no product: its principal is the one the proxy
# runs as, and no grant but that principal's own reaches the key, in a gateway or not (cfkr_server._may_use).
_ROUTE_PRINCIPALS = {_MODULE: "pmm", _ANALYTICS_MODULE: "dam", _ANTHROPIC_MODULE: "anthropic-proxy"}


def _load(module_name: str, filename: str):
    mod = sys.modules.get(module_name)
    if mod is None:
        spec = importlib.util.spec_from_file_location(
            module_name, os.path.join(_KEYRING_DIR, "adapters", filename))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = mod
        try:
            spec.loader.exec_module(mod)
        except BaseException:
            sys.modules.pop(module_name, None)
            raise
    return mod


def google_ads():
    """adapters/cfkr_google_ads.py, loaded by its path under a name of its own."""
    return _load(_MODULE, "cfkr_google_ads.py")


def google_analytics():
    """adapters/cfkr_google_analytics.py (DAM's GA4, Search Console and PageSpeed names), loaded by its
    path under a name of its own."""
    return _load(_ANALYTICS_MODULE, "cfkr_google_analytics.py")


def anthropic():
    """adapters/cfkr_anthropic.py (the Anthropic API key), loaded by its path under a name of its own."""
    return _load(_ANTHROPIC_MODULE, "cfkr_anthropic.py")


def _adapters():
    return (google_ads(), google_analytics(), anthropic())


def _match(name):
    """(the declared or retired name ``name`` is, in any case; its declaration or None; its
    retirement reason or None; the adapter that holds it or None). All four are None for any
    other name."""
    if not isinstance(name, str):
        return None, None, None, None
    lowered = name.lower()
    for adapter in _adapters():
        for declared_name, decl in adapter.DECLARED.items():
            if declared_name.lower() == lowered:
                return declared_name, decl, None, adapter
        for retired_name, why in getattr(adapter, "RETIRED", {}).items():
            if retired_name.lower() == lowered:
                return retired_name, None, why, adapter
    return None, None, None, None


def lookup(name):
    """(the declared or retired name ``name`` is, in any case; its declaration or None; its
    retirement reason or None). Intake refuses a retired name, and a near miss in case, with it."""
    found, decl, why, _adapter = _match(name)
    return found, decl, why


def route_principal(name) -> str | None:
    """The principal of the product whose route a declared or retired name, ``name`` in any case, goes by; None for any
    other name."""
    _found, _decl, _why, adapter = _match(name)
    return None if adapter is None else _ROUTE_PRINCIPALS[adapter.__name__]


def is_analytics_name(name) -> bool:
    """True for one of DAM's declared names (adapters/cfkr_google_analytics.py), in any case."""
    _found, decl, _why, adapter = _match(name)
    return decl is not None and adapter is google_analytics()


def is_anthropic_name(name) -> bool:
    """True for the Anthropic API key's name (adapters/cfkr_anthropic.py), in any case."""
    _found, decl, _why, adapter = _match(name)
    return decl is not None and adapter is anthropic()


def protected(name) -> str | None:
    """Why no CLI adapter may receive ``name`` (a declared or retired name, in any case);
    None for any other name."""
    found, decl, why, _adapter = _match(name)
    if decl is not None:
        return (f"'{found}' is declared for {decl.destination} on {decl.host}, "
                "so no CLI adapter may receive it")
    if why is not None:
        return f"'{found}' is retired from the ring: {why}"
    return None


def off_route(name) -> str | None:
    """Why keyring_authenticated_request's generic path may not send ``name`` (a declared or
    retired name, in any case); None for any other name. Whatever a manifest says, a declared
    name goes only by its own route (S-72, S-45)."""
    found, decl, why, adapter = _match(name)
    if decl is not None:
        if adapter is google_analytics():
            services = " or ".join(f"'{s}'" for s in adapter.services_for(found))
            return (f"'{found}' is declared for {decl.destination} on {decl.host}, so it goes only "
                    f"by a request with service {services} and secret_name '{found}', which the "
                    "KeyRing builds itself")
        if adapter is anthropic():
            return (f"'{found}' is declared for {decl.destination} on {decl.host}, so it goes only "
                    "by the KeyRing's Anthropic proxy, which builds the request itself")
        gads = google_ads()
        return (f"'{found}' is declared for {decl.destination} on {decl.host}, so it goes only "
                f"by a request with service '{gads.SERVICE_ADS}' and secret_name "
                f"'{gads.REFRESH_TOKEN}', which the KeyRing builds itself")
    if why is not None:
        return f"'{found}' is retired from the ring: {why}"
    return None
