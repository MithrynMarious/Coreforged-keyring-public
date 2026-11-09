"""KeyRing Notes — living documentation for API keys.

Manages ~/.coreforged/KEYRING_NOTES.md: a file agents fill in as they
discover how to use each service's keys. Consolidate creates blank sections;
agents append; humans review.

The file ships as a template in the package (guides/keyring/KEYRING_NOTES.md)
and gets copied to ~/.coreforged/ on first use.
"""

import os
import re
import shutil

_COREFORGED_DIR = os.path.join(os.path.expanduser("~"), ".coreforged")
NOTES_PATH = os.path.join(_COREFORGED_DIR, "KEYRING_NOTES.md")

_TEMPLATE_PATH = os.path.normpath(os.path.join(
    os.path.dirname(__file__), "..", "..", "guides", "keyring", "KEYRING_NOTES.md"
))

_SECTION_PATTERN = re.compile(r"^## (.+?)(?:\s+\{#([\w-]+)\})?\s*$", re.MULTILINE)

_SECTION_TEMPLATE = """\

## {display}: {key_name} {{#{anchor}}}
**Keys on ring:** {keys_csv}

### What Works
(Record successful API call patterns, curl commands, SDK usage here)

### Gotchas
(Record surprises, misconfigurations, error patterns, key-type confusion here)

### What Doesn't Work
(Record failed approaches so future agents don't repeat them)

---
"""


def _ensure_notes_file():
    """Copy template to ~/.coreforged/ if the notes file doesn't exist yet."""
    if os.path.exists(NOTES_PATH):
        return
    os.makedirs(_COREFORGED_DIR, exist_ok=True)
    if os.path.exists(_TEMPLATE_PATH):
        shutil.copy2(_TEMPLATE_PATH, NOTES_PATH)
    else:
        with open(NOTES_PATH, "w", encoding="utf-8") as f:
            f.write("# KeyRing Notes by CoreForged\n\n"
                    "> Living documentation for your API keys.\n\n---\n")


def existing_anchors():
    """Return the set of section anchors already in the notes file."""
    _ensure_notes_file()
    with open(NOTES_PATH, encoding="utf-8") as f:
        content = f.read()
    return {m.group(2) for m in _SECTION_PATTERN.finditer(content) if m.group(2)}


def add_section(service, key_names, display_name=None):
    """Append a blank section for a service if it doesn't already exist.

    Returns True if a section was added, False if it already existed.
    """
    anchor = service.lower().replace(" ", "-")
    if anchor in existing_anchors():
        return False

    _ensure_notes_file()
    display = display_name or service.title()
    keys_csv = ", ".join(sorted(key_names)) if key_names else "(none yet)"
    block = _SECTION_TEMPLATE.format(
        display=display, key_name=key_names[0] if key_names else service,
        anchor=anchor, keys_csv=keys_csv,
    )
    with open(NOTES_PATH, "a", encoding="utf-8") as f:
        f.write(block)
    return True


def read_section(service):
    """Read the notes section for a service. Returns the section text or None."""
    anchor = service.lower().replace(" ", "-")
    _ensure_notes_file()
    with open(NOTES_PATH, encoding="utf-8") as f:
        content = f.read()

    matches = list(_SECTION_PATTERN.finditer(content))
    for i, m in enumerate(matches):
        if m.group(2) == anchor:
            start = m.start()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(content)
            return content[start:end].rstrip()
    return None


# A note is one line. A line break could start a "## ... {#anchor}" heading, which later agents would be served as
# another service's notes; these are the breaks str.splitlines() honours.
_LINE_BREAKS = frozenset("\n\r\x0b\x0c\x1c\x1d\x1e\x85  ")
MAX_NOTE_CHARS = 2000


def note_refusal(text) -> str | None:
    """Why ``text`` can't be appended as a note, or None."""
    if not isinstance(text, str):
        return "text must be a string"
    if any(c in _LINE_BREAKS for c in text):
        return "text must be one line: a note can't hold a line break"
    if len(text) > MAX_NOTE_CHARS:
        return f"text is {len(text)} characters, and a note is at most {MAX_NOTE_CHARS}"
    return None


def append_to_section(service, subsection, text):
    """Append text to a subsection (What Works / Gotchas / What Doesn't Work).

    Returns True if appended, False if section not found. Raises ValueError for text note_refusal refuses.
    """
    refusal = note_refusal(text)
    if refusal:
        raise ValueError(refusal)
    section = read_section(service)
    if section is None:
        return False

    _ensure_notes_file()
    with open(NOTES_PATH, encoding="utf-8") as f:
        content = f.read()

    heading = f"### {subsection}"
    anchor = service.lower().replace(" ", "-")
    section_match = None
    for m in _SECTION_PATTERN.finditer(content):
        if m.group(2) == anchor:
            section_match = m
            break
    if not section_match:
        return False

    section_start = section_match.start()
    next_section = len(content)
    for m in _SECTION_PATTERN.finditer(content[section_start + 1:]):
        next_section = section_start + 1 + m.start()
        break

    region = content[section_start:next_section]
    heading_pos = region.find(heading)
    if heading_pos < 0:
        return False

    after_heading = heading_pos + len(heading)
    next_heading = region.find("\n### ", after_heading)
    if next_heading < 0:
        next_heading = region.find("\n---", after_heading)
    if next_heading < 0:
        next_heading = len(region)

    insert_point = section_start + next_heading
    insertion = f"\n- {text}\n"

    new_content = content[:insert_point] + insertion + content[insert_point:]
    with open(NOTES_PATH, "w", encoding="utf-8") as f:
        f.write(new_content)
    return True


def read_all():
    """Read the entire notes file. Returns the content string."""
    _ensure_notes_file()
    with open(NOTES_PATH, encoding="utf-8") as f:
        return f.read()
