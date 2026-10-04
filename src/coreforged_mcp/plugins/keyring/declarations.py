"""Secret names whose destination is declared, and names retired from the ring (S-67, S-72).

A declared name (adapters/google_ads.py) travels only where its declaration says: a header,
a path, a token endpoint's form body, on one host. A CLI adapter is none of those, so no
adapter, built in or yours, may receive a declared or a retired name. The registry refuses
such an adapter when it loads, and keyring_run_cli refuses the secret again before it is read.
keyring_authenticated_request's generic path is none of those either: a declared name goes
only by the google-ads route, which builds the request itself (S-72).
"""
from __future__ import annotations

import importlib.util
import os
import sys

_KEYRING_DIR = os.path.dirname(os.path.abspath(__file__))
# Shared with intake.py: one copy of the declarations per process, loaded by path, so another
# 'adapters' package on sys.path can never stand in for it.
_MODULE = "_coreforged_keyring_adapters_google_ads"


def google_ads():
    """adapters/google_ads.py, loaded by its path under a name of its own."""
    mod = sys.modules.get(_MODULE)
    if mod is None:
        spec = importlib.util.spec_from_file_location(
            _MODULE, os.path.join(_KEYRING_DIR, "adapters", "google_ads.py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[_MODULE] = mod
        try:
            spec.loader.exec_module(mod)
        except BaseException:
            sys.modules.pop(_MODULE, None)
            raise
    return mod


def _match(name):
    """(the declared or retired name ``name`` is, in any case; its declaration or None; its
    retirement reason or None). All three are None for any other name."""
    if not isinstance(name, str):
        return None, None, None
    gads = google_ads()
    lowered = name.lower()
    for declared_name, decl in gads.DECLARED.items():
        if declared_name.lower() == lowered:
            return declared_name, decl, None
    for retired_name, why in getattr(gads, "RETIRED", {}).items():
        if retired_name.lower() == lowered:
            return retired_name, None, why
    return None, None, None


def protected(name) -> str | None:
    """Why no CLI adapter may receive ``name`` (a declared or retired name, in any case);
    None for any other name."""
    found, decl, why = _match(name)
    if decl is not None:
        return (f"'{found}' is declared for {decl.destination} on {decl.host}, "
                "so no CLI adapter may receive it")
    if why is not None:
        return f"'{found}' is retired from the ring: {why}"
    return None


def off_route(name) -> str | None:
    """Why keyring_authenticated_request's generic path may not send ``name`` (a declared or
    retired name, in any case); None for any other name. Whatever a manifest says, a declared
    name goes only by the google-ads route (S-72)."""
    found, decl, why = _match(name)
    if decl is not None:
        gads = google_ads()
        return (f"'{found}' is declared for {decl.destination} on {decl.host}, so it goes only "
                f"by a request with service '{gads.SERVICE_ADS}' and secret_name "
                f"'{gads.REFRESH_TOKEN}', which the KeyRing builds itself")
    if why is not None:
        return f"'{found}' is retired from the ring: {why}"
    return None
