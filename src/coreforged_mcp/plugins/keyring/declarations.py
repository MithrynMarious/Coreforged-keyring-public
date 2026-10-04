"""Secret names whose destination is declared, and names retired from the ring (S-67).

A declared name (adapters/google_ads.py) travels only where its declaration says: a header,
a path, a token endpoint's form body, on one host. A CLI adapter is none of those, so no
adapter, built in or yours, may receive a declared or a retired name. The registry refuses
such an adapter when it loads, and keyring_run_cli refuses the secret again before it is read.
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


def protected(name) -> str | None:
    """Why no CLI adapter may receive ``name`` (a declared or retired name, in any case);
    None for any other name."""
    if not isinstance(name, str):
        return None
    gads = google_ads()
    lowered = name.lower()
    for declared_name, decl in gads.DECLARED.items():
        if declared_name.lower() == lowered:
            return (f"'{declared_name}' is declared for {decl.destination} on {decl.host}, "
                    "so no CLI adapter may receive it")
    for retired_name, why in getattr(gads, "RETIRED", {}).items():
        if retired_name.lower() == lowered:
            return f"'{retired_name}' is retired from the ring: {why}"
    return None
