"""The KeyRing plugin. Importing this package keeps the names its modules had before the cfkr_ prefix
resolving, such as `python -m coreforged_mcp.plugins.keyring.intake` (cfkr_old_names)."""
from . import cfkr_old_names as _cfkr_old_names

_cfkr_old_names.install(__name__)
