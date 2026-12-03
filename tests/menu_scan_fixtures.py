"""The gateway's own reply texts, read from its source: what the menu-name scan looks at (FF6b)."""
import ast
import re
from pathlib import Path

from coreforged_mcp import cfmcp_gate as gate

GATEWAY = Path(gate.__file__).resolve().parent
COMMAND = "coreforged-mcp menu"
OLD_COMMAND = "coreforged-mcp welcome"
# The menu's own pages, and the words of the command that opens it, need no command: the buyer is already there, or has just typed it.
OUT_OF_SCOPE = {"cfmcp_welcome_page.py", "cfmcp_menu_extras.py", "cfmcp_progress_page.py"}
OWN_WORDS = {"PAGE_OPENED", "PAGE_READY", "PAGE_REFRESHED", "PAGE_NOT_STARTED", "PAGE_CLOSED", "PAGE_CLOSED_OTHER", "WELCOME_HELP", "EMAIL_HELP"}
SENDS_TO_THE_MENU = re.compile(r"(?i)\b(?:open|from|in|on|at|to|use|using|through|via)\s+(?:your|their|the|my|this)\s+(?:coreforged\s+)?menu\b")


def sources():
    """The gateway's own modules. The kits' stamped copies under plugins/ are claudecode's text, not these."""
    return sorted(GATEWAY.glob("*.py"))


def strings(path):
    """(line, text, is_a_docstring) for each string in a module: a constant, or an f-string with its fields as {}; white space made single."""
    tree = ast.parse(path.read_bytes().decode("utf-8"))
    left_out, docs = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in OWN_WORDS for t in node.targets):
            left_out.update(id(n) for n in ast.walk(node))
        if isinstance(node, ast.JoinedStr):
            left_out.update(id(v) for v in node.values)
        if (isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.body
                and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant)):
            docs.add(id(node.body[0].value))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in left_out:
            text = node.value
        elif isinstance(node, ast.JoinedStr) and id(node) not in left_out:
            text = "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in node.values)
        else:
            continue
        yield node.lineno, " ".join(text.split()), id(node) in docs


def menu_senders(with_command=False):
    """{(module, first 70 characters, full text)} of each reply text outside the menu's own pages that sends the owner to the menu and
    gives no command (or gives it, when asked)."""
    found = set()
    for path in sources():
        if path.name in OUT_OF_SCOPE:
            continue
        for _line, text, doc in strings(path):
            if not doc and SENDS_TO_THE_MENU.search(text) and (COMMAND in text) == with_command:
                found.add((path.name, text[:70], text))
    return found


def sends_to_the_menu_without_the_command():
    return {(name, prefix) for name, prefix, _text in menu_senders()}
