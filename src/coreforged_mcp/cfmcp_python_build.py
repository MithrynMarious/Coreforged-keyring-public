"""The Python build a buyer's gateway runs on, and the note for one the KeyRing's encryption library can't install on.

cryptography, which the KeyRing encrypts with, has published no Windows ARM64 build after 46.0.3, and the gateway asks
for 50.0.2 or newer (pyproject.toml). So on Windows every buyer uses the standard 64-bit (x64) Python, which Windows 11
on ARM runs through its own emulation, and pip gets cryptography's x64 build. pip picks a build by the interpreter's
platform, which sysconfig.get_platform() names, so the note checks that, not the machine underneath."""
import sysconfig

# Buyer text, word for word as he approved it.
_X64_NOTE = ("This Python is the ARM64 build, and the gateway's encryption library has no current release for it, so "
             "the gateway is likely running an old version with known security problems. Install the standard 64-bit "
             "(x64) Python, which Windows runs through its built-in emulation: {command}")
_X64_COMMAND = "winget install --id Python.Python.3.12 --architecture x64"


# debt: nothing shows x64_note yet; the command line and the gateway's start call it next | revisit: before 1.5.1 ships
def x64_command() -> str:
    """The command that installs the standard 64-bit (x64) Python."""
    return _X64_COMMAND


def x64_note() -> str | None:
    """The note for an ARM64 Python on Windows, or None for any other Python. A warning: the gateway still runs."""
    if sysconfig.get_platform() != "win-arm64":
        return None
    return _X64_NOTE.format(command=x64_command())
