"""The Python build a buyer's gateway runs on, and the note for one the KeyRing's encryption library can't install on.

cryptography, which the KeyRing encrypts with, has published no Windows ARM64 build after 46.0.3, and the gateway asks
for 50.0.2 or newer (pyproject.toml). So on Windows every buyer uses the standard 64-bit (x64) Python, which Windows 11
on ARM runs through its own emulation, and pip gets cryptography's x64 build. pip picks a build by the interpreter's
platform, which sysconfig.get_platform() names, so the note checks that, not the machine underneath."""
import sys
import sysconfig

# Buyer text, drafted for his marks on the 1.5.1 sentences sheet: it doesn't ship before them.
_X64_NOTE = ("This is the ARM64 build of Python for Windows, and the KeyRing's encryption library has no ARM64 build "
             "of the version CoreforgedMCP needs. Install the 64-bit (x64) Python {version} from python.org, which "
             "Windows runs on ARM, then install CoreforgedMCP with it: {command}")


# debt: nothing shows x64_note yet; the command line and the gateway's start call it next | revisit: before 1.5.1 ships
def x64_command() -> str:
    """The command that installs CoreforgedMCP with the x64 Python of this Python's version, through the launcher."""
    return f"py -V:{sys.version_info.major}.{sys.version_info.minor} -m pip install --upgrade coreforged-mcp"


def x64_note() -> str | None:
    """The note for an ARM64 Python on Windows, or None for any other Python."""
    if sysconfig.get_platform() != "win-arm64":
        return None
    return _X64_NOTE.format(version=f"{sys.version_info.major}.{sys.version_info.minor}", command=x64_command())
