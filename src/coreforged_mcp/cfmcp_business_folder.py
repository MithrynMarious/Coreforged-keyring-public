"""The business folder: one record of where the business's files live, read by every kit (bundle story S-19, round R1).

Every kit that touches the business's files used to take the project folder from the AI on each call, and kept its own notes about it.
This module is the one place that knows it. A kit asks ``business_folder(product, project_dir=None)`` and is answered with the folder,
a question for the owner, or an error. The owner's answer goes back through ``settle(product, kind, owner_yes, folder=None)``, which
changes the record and the folders only on the owner's yes, and never before it. Nothing here searches the disk: it looks at the
recorded folder and at the place it was given, and at nothing else.

Where it lives, on the owner's computer only, in ~/.coreforged/business/ (the folder 0o700, its files 0o600 where the platform allows):
- ``folders.json``: {"version": 1, "businesses": [{"id", "folder", "made_by", "source", "at", "moved": [{"from", "at"}], "renewed_at"}]}.
  ``folder`` is the real full path of the project folder that holds coreforged/. A folder's last part is its only label: no business or
  person's name is kept.
- ``asks/``: one small note for each question put to the owner, kept 24 hours, as the kits' folder notes are.
It is read from itself alone: a file that won't parse is no record, and the owner is asked again. It is never rebuilt from a backup.
Each write is atomic, under the gateway's lock. Nothing in it is logged, put in a URL or sent anywhere: this module logs nothing, and
the KeyRing neither reads nor writes it (a product this module does not know is refused).

A mark inside the business folder, ``coreforged/.business.json`` ({"id", "at"}), is made with coreforged/. It tells the recorded
folder from another folder at the same path, and it tells a moved folder where it turns up. A folder is found missing when it is not a
folder any more, or its mark is gone or holds another id.

When the owner's first yes makes the folder, the same step puts in it coreforged/, the mark and a blank Brand Card at
coreforged/brand_card.md (the top of the folder: his choice of 2026-12-03, 23:22:16). The two old places, coreforged/business-plan/ and
coreforged/eom/, are still read, and no card already made is moved. ``is_blank_card`` is the one test every reader uses, so that a card
that still equals the template counts as no card yet.

The place rules are the kits' (BR2): a drive root, the top of a share or of a mounted volume, the user's profile folder, a folder named
coreforged (or the kit's folder inside one) and a link are never a business folder, yes or no.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import secrets
import stat
import time

from coreforged_mcp.cfmcp_gate import journey_lock, read_yes_strict

VERSION = 1
# The products that work on the business's files. The KeyRing holds none, and is not one of them.
PRODUCTS = ("business-plan", "financial-foundation", "eom", "digital-analytics", "paid-media")
KIT_FOLDERS = ("business-plan", "financial-foundation", "eom", "digital-analytics", "paid-media")
KINDS = ("first", "adopt", "moved", "renew", "another")
MARK = ".business.json"
CARD = "brand_card.md"

# The blank Brand Card, EOM's template word for word. A string and not a data file, so the wheel carries nothing new.
BRAND_CARD_TEMPLATE = """# Brand Card

Your business's approved answers, in your own words. EOM's guide reads this card. Fill in what you know and leave the rest blank. Your AI assistant asks about a blank answer when a step needs it.

## One-breath statement
What you do, for whom, and why it matters, said in one breath.

## Who it's for
The customers you serve best.

## Not for
Who you don't serve, and what you don't sell.

## Offers and prices
Each offer, with its price or price range.

## Proof
The receipts behind your claims: reviews, results, years in business, licenses, awards. Say where each can be checked.

## Customer words
How your customers describe the problem you solve, in their words, not yours.

## Service area
Where you serve: towns, regions, or online.

## Voice
How you sound: three words, one sentence you would say, and one you never would.

## Absent pitch
What you want people to say about your business when you're not in the room.

## Competitor map
The businesses customers compare you with, each with one line on how you differ.
"""

# --- What the owner is told. Each is a draft for his sheet until he signs it. ------------------------------------------------------
# [needs his yes] the first yes: there is no business folder yet
FIRST_ASK = ("You have no business folder yet. It is where your products keep your business's files, and every product will use it from "
             "then on. May I make it at {folder}, with a blank Brand Card in it?")
# [needs his yes] the same, when the project folder itself is not there yet: one yes makes both
FIRST_ASK_NEW = ("You have no business folder yet. It is where your products keep your business's files, and every product will use it "
                 "from then on. May I make {folder}, and the coreforged folder in it with a blank Brand Card?")
# [needs his yes] a coreforged folder that is already there and is not on record
ADOPT_ASK = ("{folder} already has a coreforged folder in it. Is that your business folder? If you say yes, your products will use it "
             "from now on, and I will change nothing in it but add a small mark file that lets me recognize it.")
# [needs his yes] the recorded folder is not there: Gauge's words, verbatim
MOVED_ASK = ("Your business folder isn't at {folder} any more. If you moved it, tell me where it is now. If it's gone, I can make a new "
             "one.")
# [needs his yes] a folder that is not the recorded one was given
ANOTHER_ASK = ("Your business folder is {recorded}, and you gave me {folder}. Is {folder} where your business moved to, another "
               "business, or a mistake? If it is a mistake, I will keep {recorded}.")
# [needs his yes] the same, when the folder given holds the mark of the recorded business
ANOTHER_HOLDS = " It holds the mark of your business folder, so it looks like the same folder, moved."
# [needs his yes] more than one business is on record
WHICH_ASK = "You have more than one business folder: {folders}. Which one is this for?"
# [needs his yes] no folder was given and none is on record
WHERE_ASK = ("Where should your business's files live? Choose a folder of the business's own, not your home folder or a drive root, "
             "and tell me its full path.")
# [needs his yes] the folder above the old one is gone too
RENEW_WHERE_ASK = "The folder above {folder} is gone too. Where should I make your new business folder? Tell me its full path."
# [needs his yes] what the owner is told once each yes has done its work
FIRST_DONE = "I made your business folder at {folder}, with a blank Brand Card at {card}."
ADOPT_DONE = "Your business folder is now {folder}. I changed nothing in it except to add a small mark file that lets me recognize it."
MOVED_DONE = "Your business folder is now {folder}. I kept {old} in your record as where it used to be."
# [needs his yes] Gauge's words, verbatim
RENEW_DONE = ("I made a new business folder at {folder}. What your products had saved in the old one is gone, so some of their sections "
              "may need doing again.")
ANOTHER_DONE = "I added {folder} as another business folder."
# [needs his yes] a reply that is not a yes, and a yes with no question open
NOT_A_YES = ("That reply was not taken as a yes, so nothing was changed. The question about {folder} is still open: ask the owner "
             "again, and call again with owner_yes set to what they say.")
NO_QUESTION = ("That yes came when no question about {folder} was open (it may have been more than 24 hours ago), so nothing was "
               "changed. The question is open now: ask the owner, and call again with owner_yes set to what they say.")
# [needs his yes] the folder given is not a place for a business folder
NOT_FULL_PATH = "The business folder has to be given as a full path, such as C:/Users/you/My Business."
NOT_A_FOLDER = "{folder} is not a folder, so nothing was changed. Ask the owner for the business folder they meant."
IS_A_LINK = "{folder} is a link to somewhere else, so nothing was changed there. Ask the owner for the business folder itself."
NO_PARENT = ("{folder} is not there, and neither is the folder it would be made in, so nothing was made. Ask the owner for the business "
             "folder they meant.")
LINK_INSIDE = "{path} leads outside the business folder or is not a folder, so nothing was changed there."
NOT_A_PRODUCT = "{product} is not one of the products that keep their files in the business folder."
OTHERS_MARK = "The mark in {folder} belongs to the business folder at {other}. Tell me that it moved there, or give another folder."
NO_MARK = "{folder} holds no mark of your business folder, so I can't tell that it is the one you moved."
COULD_NOT = "{what} could not be made: {error}. Nothing was left behind, and the owner's yes for it is used up, so the owner has to be asked again."

OWNER_WORDS = ("FIRST_ASK", "FIRST_ASK_NEW", "ADOPT_ASK", "MOVED_ASK", "ANOTHER_ASK", "ANOTHER_HOLDS", "WHICH_ASK", "WHERE_ASK",
               "RENEW_WHERE_ASK", "FIRST_DONE", "ADOPT_DONE", "MOVED_DONE", "RENEW_DONE", "ANOTHER_DONE", "NOT_A_YES", "NO_QUESTION",
               "NOT_FULL_PATH", "NOT_A_FOLDER", "IS_A_LINK", "NO_PARENT", "LINK_INSIDE", "NOT_A_PRODUCT", "OTHERS_MARK", "NO_MARK",
               "COULD_NOT")

_ASK_LIFE = 24 * 60 * 60 * 10 ** 9  # how long a question holds, in nanoseconds
_ASK_SKEW = 60 * 10 ** 9  # how far ahead of this computer's clock a note may be dated
_ASKS_KEPT = 20


# --- Where things are ---------------------------------------------------------------------------------------------------------------


def record_folder() -> str:
    return os.path.join(os.path.expanduser("~"), ".coreforged", "business")


def record_path() -> str:
    return os.path.join(record_folder(), "folders.json")


def asks_folder() -> str:
    return os.path.join(record_folder(), "asks")


def card_places(folder: str) -> tuple[str, str, str]:
    """The three places a Brand Card may be in a business folder, in the order readers look: the top of the folder first, then where
    the Business Plan wrote it before, then EOM's own."""
    root = os.path.join(folder, "coreforged")
    return (os.path.join(root, CARD), os.path.join(root, "business-plan", CARD), os.path.join(root, "eom", CARD))


def _normal(text: str) -> str:
    return "\n".join(line.rstrip() for line in str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n")).strip()


def is_blank_card(text) -> bool:
    """Whether a card still equals the blank template: every reader counts such a card as no card yet."""
    return isinstance(text, str) and _normal(text) == _normal(BRAND_CARD_TEMPLATE)


# --- Small file helpers ---------------------------------------------------------------------------------------------------------------


def _private(path: str, mode: int) -> None:
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _now() -> int:
    """Whole nanoseconds since the epoch by this computer's clock. A test fixes the time by replacing this function."""
    return time.time_ns()


def _stamp() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_json(path: str, data: dict) -> None:
    """Write data atomically: a file of its own in the same folder, then a replace. The folder is 0o700 and the file 0o600 where the
    platform allows."""
    folder = os.path.dirname(path)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    _private(folder, 0o700)
    tmp = f"{path}.{os.getpid()}.{secrets.token_hex(4)}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(data, handle, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(tmp, path)
    except BaseException:
        if os.path.lexists(tmp):
            os.unlink(tmp)
        raise
    _private(path, 0o600)


def _write_new(path: str, text: str) -> None:
    """Make a file that is not there, and never write over one that is."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _folded(name: str) -> str:
    return os.path.normcase(name).casefold()


def _same_file(first: str, second: str) -> bool:
    """Whether two paths are one file or folder: by identity when both exist, and by real path with the case folded when one is not there
    yet."""
    try:
        if os.path.exists(first) and os.path.exists(second) and os.path.samefile(first, second):
            return True
    except OSError:
        pass
    return os.path.normcase(os.path.realpath(first)).casefold() == os.path.normcase(os.path.realpath(second)).casefold()


def _is_link(path: str) -> bool:
    """Whether path is a link of any kind, a dangling one and a Windows junction included."""
    if os.path.islink(path):
        return True
    try:
        status = os.lstat(path)
    except OSError:
        return False
    tags = (getattr(stat, "IO_REPARSE_TAG_SYMLINK", 0xA000000C), getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003))
    return stat.S_ISLNK(status.st_mode) or getattr(status, "st_reparse_tag", 0) in tags


# --- The record ------------------------------------------------------------------------------------------------------------------------


def _shaped(data) -> bool:
    if not isinstance(data, dict) or data.get("version") != VERSION or not isinstance(data.get("businesses"), list):
        return False
    for one in data["businesses"]:
        if not isinstance(one, dict) or not isinstance(one.get("id"), str) or not one["id"]:
            return False
        if not isinstance(one.get("folder"), str) or not os.path.isabs(one["folder"]) or not isinstance(one.get("moved", []), list):
            return False
    return True


def read_record() -> dict | None:
    """The record, or None when there is none or the file won't parse. It is never rebuilt from a backup."""
    try:
        with open(record_path(), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    return data if _shaped(data) else None


def businesses() -> list[dict]:
    record = read_record()
    return list(record["businesses"]) if record else []


def _read_mark(folder: str):
    """The mark inside a business folder as {"id", "at"}, or None when it is not there or is not one."""
    path = os.path.join(folder, "coreforged", MARK)
    try:
        if _is_link(path) or not os.path.isfile(path):
            return None
        with open(path, encoding="utf-8") as handle:
            mark = json.load(handle)
    except (OSError, ValueError):
        return None
    return mark if isinstance(mark, dict) and isinstance(mark.get("id"), str) and mark["id"] else None


def _missing(one: dict) -> bool:
    """Whether a recorded folder is found missing: not a folder any more, or its mark is gone or holds another id."""
    folder = one["folder"]
    if _is_link(folder) or not os.path.isdir(folder):
        return True
    mark = _read_mark(folder)
    return mark is None or mark["id"] != one["id"]


# --- The place rules, from BR2 ---------------------------------------------------------------------------------------------------------


def _no_project_top(path: str) -> bool:
    """Whether a folder is never one to suggest as a business folder: a drive root, the top of a share or of a mounted volume, or the
    user's profile folder."""
    if os.path.dirname(path) == path or os.path.ismount(path):
        return True
    home = os.path.expanduser("~")
    return home != "~" and _same_file(home, path)


def _kit_folder(path: str) -> bool:
    """Whether a folder named coreforged is one a product has used: it holds a product's folder, the mark or a Brand Card."""
    return (any(os.path.isdir(os.path.join(path, name)) for name in KIT_FOLDERS)
            or os.path.lexists(os.path.join(path, MARK)) or os.path.lexists(os.path.join(path, CARD)))


def _pass_instead(clause: str, real: str, top: str) -> str:
    hand = f"If {real} is a business folder of its own, make a coreforged folder in it by hand, and the products will use it."
    if _no_project_top(top):  # the folder above is a drive root, the top of a share or volume, or the home folder: no business folder
        return f"{clause}, so nothing was made there. {WHERE_ASK} {hand}"
    return f"{clause}, so nothing was made there. Pass {top} instead, the business folder that folder belongs to. {hand}"


def wrong_place(real: str):
    """The sentence that refuses a folder as a business folder, or None. It is a drive root, the top of a network share or of a mounted
    volume, or the user's profile folder; or a folder named coreforged, or a product's folder inside one; or it is inside a coreforged
    folder a product has used. The root and the profile folder are found by asking the file system, not by comparing spellings."""
    generic = f"so nothing was made there. {WHERE_ASK}"
    if os.path.dirname(real) == real:
        drive = os.path.splitdrive(real)[0]
        share = (drive.startswith(("\\\\", "//")) and not drive.startswith(("\\\\?\\", "\\\\.\\", "//?/", "//./"))
                 or drive.upper().startswith(("\\\\?\\UNC\\", "\\\\.\\UNC\\")))
        what = "the top of a network share, like a drive root" if share else "a drive root"
        return f"{real} is {what}, not a business folder, {generic}"
    if os.path.ismount(real):
        return f"{real} is the top of a mounted volume, like a drive root, not a business folder, {generic}"
    home = os.path.expanduser("~")
    if home != "~" and _same_file(home, real):
        return f"{real} is the user's profile folder itself, not a business folder, {generic}"
    parent, name = os.path.split(real)
    if _folded(name) == "coreforged":
        return _pass_instead(f"{real} is a folder named coreforged, where a business folder keeps its coreforged files, not a business "
                             "folder", real, parent)
    if _folded(name) in KIT_FOLDERS and _folded(os.path.basename(parent)) == "coreforged":
        return _pass_instead(f"{real} is a product's folder inside a folder named coreforged, not a business folder", real,
                             os.path.dirname(parent))
    above = parent
    while True:
        up, called = os.path.split(above)
        if not called:
            return None
        if _folded(called) == "coreforged" and _kit_folder(above):
            return _pass_instead(f"{real} is inside a folder named coreforged ({above}), not a business folder", real, up)
        above = up


def _given(project_dir):
    """A folder the caller gave, checked: (its real path, None), or (None, the sentence that refuses it). A folder that is not there
    yet is fine when the folder above it is: the owner's yes makes it. The place rules apply either way."""
    if not isinstance(project_dir, str) or not os.path.isabs(project_dir):
        return None, NOT_FULL_PATH
    if _is_link(project_dir):
        return None, IS_A_LINK.format(folder=project_dir)
    if os.path.lexists(project_dir) and not os.path.isdir(project_dir):
        return None, NOT_A_FOLDER.format(folder=project_dir)
    try:
        real = os.path.realpath(project_dir)
    except (OSError, ValueError) as error:
        return None, NOT_A_FOLDER.format(folder=f"{project_dir} ({error})")
    if not os.path.isdir(real) and not os.path.isdir(os.path.dirname(real)):
        return None, NO_PARENT.format(folder=project_dir)
    wrong = wrong_place(real)
    if wrong:
        return None, wrong
    root = os.path.join(real, "coreforged")
    if _is_link(root) or (os.path.lexists(root) and not os.path.isdir(root)):
        return None, LINK_INSIDE.format(path=root)
    return real, None


# --- The questions, kept 24 hours -------------------------------------------------------------------------------------------------------


def _note_file(key: str) -> str:
    return os.path.join(asks_folder(), hashlib.sha256(key.encode("utf-8", "surrogatepass")).hexdigest() + ".json")


def _drop(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def _prune() -> None:
    """Drop the notes that have lapsed or are damaged, and all but the newest twenty of the rest. Best effort."""
    folder = asks_folder()
    try:
        names = [name for name in os.listdir(folder) if name.endswith(".json")]
    except OSError:
        return
    live = []
    for name in names:
        path = os.path.join(folder, name)
        try:
            with open(path, encoding="utf-8") as handle:
                asked = json.load(handle)["asked_at"]
        except (OSError, ValueError, KeyError, TypeError):
            _drop(path)
            continue
        if isinstance(asked, int) and not isinstance(asked, bool) and -_ASK_SKEW <= _now() - asked < _ASK_LIFE:
            live.append((asked, path))
        else:
            _drop(path)
    for _, path in sorted(live)[:-_ASKS_KEPT]:
        _drop(path)


def _ask_put(key: str, kinds: tuple, **fields) -> None:
    """Note a question put to the owner. A note is only a memory that a question was asked: it changes nothing."""
    _write_json(_note_file(key), dict(fields, key=key, kinds=list(kinds), asked_at=_now()))
    _prune()


def _ask_get(key: str):
    """The note for a question that is still open, or None when there is none, it has lapsed (24 hours) or it is damaged."""
    path = _note_file(key)
    try:
        with open(path, encoding="utf-8") as handle:
            note = json.load(handle)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        _drop(path)
        return None
    asked = note.get("asked_at") if isinstance(note, dict) else None
    if not isinstance(asked, int) or isinstance(asked, bool) or note.get("key") != key or not isinstance(note.get("kinds"), list):
        _drop(path)
        return None
    if not -_ASK_SKEW <= _now() - asked < _ASK_LIFE:
        _drop(path)
        return None
    return note


def _ask_use(key: str) -> bool:
    """Use a question up: True when this call removed its note, False when another call did first."""
    path = _note_file(key)
    for attempt in range(100):
        try:
            os.remove(path)
            return True
        except FileNotFoundError:
            return False
        except PermissionError:  # on Windows another call reading the note for a moment stops the remove: try again
            if attempt == 99:
                raise
            time.sleep(0)
    return False


def _folder_key(real: str) -> str:
    return "folder:" + os.path.normcase(real)


def _business_key(business_id: str) -> str:
    return "business:" + business_id


def _is_yes(words) -> bool:
    return bool(str(words or "").strip()) and read_yes_strict(str(words))[0] == "pass"


# --- Asking -------------------------------------------------------------------------------------------------------------------------


def _ask_first(real: str) -> dict:
    new = not os.path.isdir(real)
    _ask_put(_folder_key(real), ("first",), folder=real)
    return {"ask": (FIRST_ASK_NEW if new else FIRST_ASK).format(folder=real), "kind": "first", "folder": real, "files": {}}


def _ask_adopt(real: str, **more) -> dict:
    _ask_put(_folder_key(real), ("adopt",), folder=real)
    return dict({"ask": ADOPT_ASK.format(folder=real), "kind": "adopt", "folder": real, "files": {}}, **more)


def _ask_moved(one: dict) -> dict:
    _ask_put(_business_key(one["id"]), ("moved", "renew"), id=one["id"], folder=one["folder"])
    return {"ask": MOVED_ASK.format(folder=one["folder"]), "kind": "moved", "folder": one["folder"], "id": one["id"], "files": {}}


def _ask_another(real: str, listed: list) -> dict:
    holds = _read_mark(real)
    ours = next((one for one in listed if holds and one["id"] == holds["id"]), None)
    recorded = ", ".join(one["folder"] for one in listed)
    text = ANOTHER_ASK.format(recorded=recorded, folder=real) + (ANOTHER_HOLDS if ours else "")
    _ask_put(_folder_key(real), ("another", "moved") if ours else ("another",), folder=real)
    return {"ask": text, "kind": "another", "folder": real, "recorded": [one["folder"] for one in listed], "holds_mark": bool(ours),
            "files": {}}


def _answer(one: dict) -> dict:
    if _missing(one):
        return _ask_moved(one)
    return {"folder": one["folder"], "id": one["id"], "source": "record"}


def business_folder(product: str, project_dir: str | None = None) -> dict:
    """The one read every kit makes. The answer is the business folder ({"folder", "id", "source": "record"}), a question for the owner
    ({"ask", "kind", ...}, for which the owner's answer goes to settle), or {"error"}. With one business on record and no folder given,
    it is that business. A folder given that is on record picks it, by real path. A folder given that is not on record is never
    written to or recorded before the owner's yes, and the question names both folders. With more than one business, it asks which and
    never picks by recency. With no record, it asks where, or, for a folder given, whether to make it (first) or to take the coreforged
    folder that is there (adopt). It writes nothing but a note of the question, and it searches nothing."""
    if product not in PRODUCTS:
        return {"error": NOT_A_PRODUCT.format(product=product)}
    listed = businesses()
    real = None
    if project_dir is not None:
        real, refused = _given(project_dir)
        if refused:
            return {"error": refused}
    if not listed:
        if real is None:
            return {"ask": WHERE_ASK, "kind": "where", "files": {}}
        return _ask_adopt(real) if os.path.isdir(os.path.join(real, "coreforged")) else _ask_first(real)
    if real is not None:
        for one in listed:
            if _same_file(one["folder"], real):
                return _answer(one)
        return _ask_another(real, listed)
    if len(listed) == 1:
        return _answer(listed[0])
    return {"ask": WHICH_ASK.format(folders=", ".join(one["folder"] for one in listed)), "kind": "which",
            "businesses": [{"id": one["id"], "folder": one["folder"]} for one in listed], "files": {}}


# --- Settling: the owner's yes ---------------------------------------------------------------------------------------------------------


def _make_folder(real: str, business_id: str, card: bool = True):
    """Make what the business folder needs: the project folder when it is not there, coreforged/, the mark, and a blank Brand Card where
    no card is yet. What this call made is taken away again if the rest can't be made. Returns (made_project, None), or (None, the
    error)."""
    made, made_project = [], False
    try:
        if not os.path.isdir(real):
            os.mkdir(real)
            made.append(("dir", real))
            made_project = True
        root = os.path.join(real, "coreforged")
        if not os.path.isdir(root):
            os.mkdir(root)
            made.append(("dir", root))
        mark = os.path.join(root, MARK)
        if not os.path.lexists(mark):
            _write_new(mark, json.dumps({"id": business_id, "at": _stamp()}, sort_keys=True) + "\n")
            made.append(("file", mark))
        if card and not any(os.path.lexists(place) for place in card_places(real)):
            top = card_places(real)[0]
            _write_new(top, BRAND_CARD_TEMPLATE)
            made.append(("file", top))
    except OSError as error:
        for kind, path in reversed(made):
            try:
                os.remove(path) if kind == "file" else os.rmdir(path)
            except OSError:
                pass
        return None, error
    return made_project, None


def _add_business(product: str, real: str, business_id: str, source: str) -> dict:
    one = {"id": business_id, "folder": real, "made_by": product, "source": source, "at": _stamp(), "moved": [], "renewed_at": None}
    path = record_path()
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with journey_lock(path):
        data = read_record() or {"version": VERSION, "businesses": []}
        data["businesses"] = [item for item in data["businesses"] if item["id"] != business_id and not _same_file(item["folder"], real)]
        data["businesses"].append(one)
        _write_json(path, data)
    return one


def _change_business(business_id: str, change) -> dict | None:
    path = record_path()
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with journey_lock(path):
        data = read_record()
        if not data:
            return None
        found = next((item for item in data["businesses"] if item["id"] == business_id), None)
        if found is None:
            return None
        change(found)
        _write_json(path, data)
        return dict(found)


def _held(key: str, kind: str, folder: str, owner_yes):
    """What a yes needs before it counts: (None, the question's note) when a question about this is open and the words are a yes, else
    (the reply that says nothing was changed, None)."""
    note = _ask_get(key)
    if not _is_yes(owner_yes):
        return ({"ask": NOT_A_YES.format(folder=folder), "kind": kind, "folder": folder, "files": {}, "open": note is not None}, None)
    if note is None or kind not in note["kinds"]:
        return ({"ask": NO_QUESTION.format(folder=folder), "kind": kind, "folder": folder, "files": {}, "open": False, "noted": True}, None)
    return None, note


def settle(product: str, kind: str, owner_yes: str, folder: str | None = None) -> dict:
    """Take the owner's answer to a question business_folder put. Nothing changes without the owner's yes, in words that read as one
    (every part a yes), to a question that is open (24 hours). A reply that is not a yes changes nothing and leaves the question open. A
    yes with no question open changes nothing and opens the question. The kinds: first (make the folder, with coreforged/, the mark and a
    blank Brand Card, and record it), adopt (record a coreforged folder that is there, and add only its mark), moved (the recorded folder
    is where the owner says: folder is the new place, and it has to hold the record's mark), renew (the recorded folder is gone: make it
    again at the same place, or at folder when the folder above is gone, with the same id), another (a second business)."""
    if product not in PRODUCTS:
        return {"error": NOT_A_PRODUCT.format(product=product)}
    if kind not in KINDS:
        return {"error": f"{kind!r} is not a kind of answer. The kinds are {', '.join(KINDS)}."}
    if kind == "renew":
        return _settle_renew(product, owner_yes, folder)
    real, refused = _given(folder)
    if refused:
        return {"error": refused}
    if kind == "moved":
        return _settle_moved(product, owner_yes, real)
    listed = businesses()
    if kind == "first" and listed:
        ours = next((one for one in listed if _same_file(one["folder"], real)), None)
        if ours is None:  # a record has come since the question: the folder is another business, and that is its own question
            return _ask_another(real, listed)
    held, _ = _held(_folder_key(real), kind, real, owner_yes)
    if held:
        if held.get("noted") and not _ask_get(_folder_key(real)):
            (_ask_adopt if kind == "adopt" else _ask_first if kind == "first" else lambda r: _ask_another(r, listed))(real)
        return held
    if not _ask_use(_folder_key(real)):
        return {"error": f"Another call used the owner's yes for {real} a moment ago, so this one changed nothing.", "files": {}}
    already = next((one for one in listed if _same_file(one["folder"], real)), None)
    if already is not None:
        return {"folder": already["folder"], "id": already["id"], "source": "record", "files": {}}
    has_root = os.path.isdir(os.path.join(real, "coreforged"))
    if kind == "adopt" and not has_root:
        return {"error": f"{real} has no coreforged folder to take as a business folder, so nothing was changed.", "files": {}}
    mark = _read_mark(real)
    if mark is not None and any(one["id"] == mark["id"] for one in listed):
        other = next(one["folder"] for one in listed if one["id"] == mark["id"])
        return {"error": OTHERS_MARK.format(folder=real, other=other), "files": {}}
    business_id = mark["id"] if mark else "b-" + secrets.token_hex(6)
    adopting = kind == "adopt" or has_root  # first and another take a coreforged folder that came since as it is: no card is added
    made_project, error = _make_folder(real, business_id, card=not adopting)
    if error is not None:
        return {"error": COULD_NOT.format(what=f"The folder {real}", error=error), "files": {}}
    one = _add_business(product, real, business_id, "adopted" if adopting else ("another" if kind == "another" else "made"))
    card = card_places(real)[0]
    words = (ADOPT_DONE if adopting else ANOTHER_DONE if kind == "another" else FIRST_DONE).format(folder=real, card=card)
    return {"folder": real, "id": one["id"], "made": not adopting, "made_project": bool(made_project), "source": one["source"],
            "card": None if adopting else card, "next": words, "files": {}}


def _settle_moved(product: str, owner_yes: str, real: str) -> dict:
    mark = _read_mark(real)
    if mark is None:  # no mark: it is the adopt question, and nothing is changed
        return _ask_adopt(real, said=NO_MARK.format(folder=real))
    one = next((item for item in businesses() if item["id"] == mark["id"]), None)
    if one is None:
        return _ask_adopt(real, said=NO_MARK.format(folder=real))
    key = _business_key(one["id"])
    if _same_file(one["folder"], real):
        return {"folder": one["folder"], "id": one["id"], "source": "record", "files": {}}
    note = _ask_get(key)
    folder_note = _ask_get(_folder_key(real))
    open_key = key if note is not None and "moved" in note["kinds"] else _folder_key(real) if folder_note and "moved" in folder_note["kinds"] else None
    if not _is_yes(owner_yes):
        return {"ask": NOT_A_YES.format(folder=real), "kind": "moved", "folder": real, "files": {}, "open": open_key is not None}
    if open_key is None:
        _ask_put(key, ("moved", "renew"), id=one["id"], folder=one["folder"])
        return {"ask": NO_QUESTION.format(folder=real), "kind": "moved", "folder": real, "files": {}, "open": False, "noted": True}
    if not _ask_use(open_key):
        return {"error": f"Another call used the owner's yes for {real} a moment ago, so this one changed nothing.", "files": {}}
    old = one["folder"]

    def move(item):
        item["moved"] = list(item.get("moved", [])) + [{"from": old, "at": _stamp()}]
        item["folder"] = real

    changed = _change_business(one["id"], move)
    if changed is None:
        return {"error": "The record changed while this was being answered, so nothing was changed. Ask again.", "files": {}}
    return {"folder": real, "id": one["id"], "moved": True, "source": "record", "next": MOVED_DONE.format(folder=real, old=old), "files": {}}


def _settle_renew(product: str, owner_yes: str, folder: str | None) -> dict:
    waiting = [one for one in businesses() if _missing(one) and _ask_get(_business_key(one["id"]))]
    if not waiting:
        shown = folder if isinstance(folder, str) else "your business folder"
        if _is_yes(owner_yes):
            current = next((one for one in businesses() if _missing(one)), None)
            if current is not None:
                _ask_moved(current)
        return {"ask": NO_QUESTION.format(folder=shown), "kind": "renew", "folder": shown, "files": {}, "open": False, "noted": True}
    one = waiting[0]
    if len(waiting) > 1 and folder is None:
        return {"ask": WHICH_ASK.format(folders=", ".join(item["folder"] for item in waiting)), "kind": "which", "files": {}}
    place = one["folder"]
    if folder is not None:
        real, refused = _given(folder)
        if refused:
            return {"error": refused}
        place = real
    if not _is_yes(owner_yes):
        return {"ask": NOT_A_YES.format(folder=place), "kind": "renew", "folder": place, "files": {}, "open": True}
    if folder is None and not os.path.isdir(os.path.dirname(place)):  # the folder above is gone too: the owner says where
        return {"ask": RENEW_WHERE_ASK.format(folder=place), "kind": "renew", "folder": place, "id": one["id"], "files": {}}
    if not _ask_use(_business_key(one["id"])):
        return {"error": f"Another call used the owner's yes for {place} a moment ago, so this one changed nothing.", "files": {}}
    made_project, error = _make_folder(place, one["id"], card=True)
    if error is not None:
        return {"error": COULD_NOT.format(what=f"The folder {place}", error=error), "files": {}}
    old = one["folder"]

    def renew(item):
        if not _same_file(old, place):
            item["moved"] = list(item.get("moved", [])) + [{"from": old, "at": _stamp()}]
        item["folder"] = place
        item["renewed_at"] = _stamp()

    if _change_business(one["id"], renew) is None:
        return {"error": "The record changed while this was being answered, so nothing was changed. Ask again.", "files": {}}
    return {"folder": place, "id": one["id"], "made": True, "made_project": bool(made_project), "renewed": True, "source": "record",
            "card": card_places(place)[0], "next": RENEW_DONE.format(folder=place), "files": {}}
