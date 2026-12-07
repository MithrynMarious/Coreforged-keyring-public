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
folder from another folder at the same path, and it tells a moved folder where it turns up. A recorded folder is gone when it is not a
folder any more, and unmarked when it is a folder whose mark is gone or holds another id: two questions, not one.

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

from coreforged_mcp.cfmcp_gate import _replace, journey_lock, read_yes_strict

VERSION = 1
# The products that work on the business's files. The KeyRing holds none, and is not one of them.
PRODUCTS = ("business-plan", "financial-foundation", "eom", "digital-analytics", "paid-media")
KIT_FOLDERS = ("business-plan", "financial-foundation", "eom", "digital-analytics", "paid-media")
KINDS = ("first", "adopt", "moved", "renew", "another", "mark")
MARK = ".business.json"
CARD = "brand_card.md"

# The blank Brand Card, EOM's template word for word. A string and not a data file, so the wheel carries nothing new.
BRAND_CARD_TEMPLATE = """# Brand Card

Your business's approved answers, in your own words. EOM's guide reads this card. Fill in what you know and leave the rest blank. Your AI assistant asks about a blank answer when a step needs it.

## One-sentence statement
What you do, for whom, and why it matters, in a single sentence.

## Who it's for
The customers you serve best.

## Not for
Who you don't serve, and what you don't sell.

## Offers and prices
Each offer, with its price or price range.

## Proof
The receipts behind your claims: reviews, results, years in business, licenses, awards. Say where each can be checked.

## Customer words
How your customers describe the problem you solve, in their words as they might explain it, not yours.

## Service area
Where you serve: towns, regions, or online.

## Voice
How you sound: three words, one sentence you would say, and one you never would.

## Absent pitch
What you want people to say about your business when you're not in the room.

## Competitor map
The businesses customers compare you with, each with one line on how you differ.
"""
# The blank card as earlier releases wrote it: the same but for its first section's heading and the line under it, and the line under
# Customer words. A card already made from it still holds them, and is as blank as one made from this release's, so is_blank_card reads
# both.
OLD_BRAND_CARD_TEMPLATE = BRAND_CARD_TEMPLATE.replace(
    "## One-sentence statement\nWhat you do, for whom, and why it matters, in a single sentence.\n",
    "## One-breath statement\nWhat you do, for whom, and why it matters, said in one breath.\n").replace(
    "in their words as they might explain it, not yours.\n", "in their words, not yours.\n")

# --- What the owner is told. His yes on the 2026-12-05 sheet covers each. ----------------------------------------------------------
# the first yes: there is no business folder yet
FIRST_ASK = ("You have no business folder yet. It is where your products keep your business's files, and every product will use it from "
             "then on. May I make it at {folder}, with a blank Brand Card in it?")
# the same, when the project folder itself is not there yet: one yes makes both
FIRST_ASK_NEW = ("You have no business folder yet. It is where your products keep your business's files, and every product will use it "
                 "from then on. May I make {folder}, and the coreforged folder in it with a blank Brand Card (which keeps track of your business's brand and the answers you give)?")
# a coreforged folder that is already there and is not on record
ADOPT_ASK = ("{folder} already has a coreforged folder in it. Is that your business folder? If you say yes, your products will use it "
             "from now on, and I will change nothing in it but add a small mark file that lets me recognize it.")
# the recorded folder is not there: Gauge's words, verbatim
MOVED_ASK = ("Your business folder isn't at {folder} any more. If you moved it, tell me where it is now. If it's gone, I can make a new "
             "one.")
# a folder that is not the recorded one was given, and one business is on record
ANOTHER_ASK = ("Your business folder is {recorded}, and you gave me {folder}. Is {folder} where your business moved to, another "
               "business, or a mistake? If it is another business, I will add it to your record: I will make a coreforged folder in it "
               "with a small mark file and a blank Brand Card, or, if it already has a coreforged folder, change nothing in it but add "
               "the mark file. If it is a mistake, I will keep {recorded} and change nothing.")
# the same, when more than one business is on record
ANOTHER_ASK_MANY = ("Your business folders are {recorded}, and you gave me {folder}. Is {folder} where one of your businesses moved to, "
                    "another business, or a mistake? If it is another business, I will add it to your record: I will make a coreforged "
                    "folder in it with a small mark file and a blank Brand Card, or, if it already has a coreforged folder, change "
                    "nothing in it but add the mark file. If it is a mistake, I will keep your business folders as they are and change "
                    "nothing.")
# a recorded folder that is there, but does not hold its business's mark
UNMARKED_ASK = ("{folder} is there, but it does not hold the small mark file that tells me it is your business folder (the mark is "
                "missing, or it is another business's). May I put your business's mark in it? I will change nothing else in it. If "
                "your business folder moved, tell me where it is now.")
# the same, when the folder given holds the mark of the recorded business
ANOTHER_HOLDS = " It holds the mark of your business folder, so it looks like the same folder, moved."
# more than one business is on record
WHICH_ASK = "You have more than one business folder: {folders}. Which one is this for?"
# no folder was given and none is on record
WHERE_ASK = ("Where should your business's files live? Choose a folder of the business's own, not your home folder or a drive root, "
             "and tell me its full path.")
# the folder above the old one is gone too
RENEW_WHERE_ASK = "The folder above {folder} is gone too. Where should I make your new business folder? Tell me its full path."
# what the owner is told once each yes has done its work
FIRST_DONE = "I made your business folder at {folder}, with a blank Brand Card at {card}."
ADOPT_DONE = "Your business folder is now {folder}. I changed nothing in it except to add a small mark file that lets me recognize it."
MOVED_DONE = "Your business folder is now {folder}. I kept {old} in your record as where it used to be."
# Gauge's words, verbatim
RENEW_DONE = ("I made a new business folder at {folder}. What your products had saved in the old one is gone, so some of their sections "
              "may need doing again.")
ANOTHER_DONE = ("I added {folder} as another business folder: I made its coreforged folder, a small mark file and a blank Brand Card "
                "at {card}. The business folders you had are still on your record.")
# the same, when the folder already had a coreforged folder: nothing in it was changed but the mark file
ANOTHER_ADOPT_DONE = ("I added {folder} as another business folder. It already had a coreforged folder, and I changed nothing in it "
                      "except to add a small mark file that lets me recognize it. The business folders you had are still on your record.")
# a recorded folder that was there without its mark has its mark again
MARK_DONE = "I put your business's mark in {folder}, in its coreforged folder, and changed nothing else there."
# a reply that is not a yes: it names the question still open and asks the owner for a plain yes or no (S19-R2f)
NOT_A_YES = ("That reply was not taken as a yes, so nothing was changed. The question about {folder} is still open: ask the owner "
             "again for a plain yes or no, and call again with owner_yes set to what they say.")
# a reply that comes when no question is open: it begins "That reply came when" (S19-R2f)
NO_QUESTION = ("That reply came when no question about {folder} was open (it may have been more than 24 hours ago), so nothing was "
               "changed. The question is open now: ask the owner, and call again with owner_yes set to what they say.")
# the folder given is not a place for a business folder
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

# a place for a renew that is another business's folder, or that holds a coreforged folder that is not this business's
TAKEN = ("{folder} is already the business folder of another business on your record, so nothing was made there. Ask the owner where "
         "this business's new folder should go.")
HAS_COREFORGED = ("{folder} already has a coreforged folder in it that is not this business's, so nothing was made there. If it is your "
                  "business folder, tell me that it moved there. If not, ask the owner for a folder with no coreforged folder in it.")
# a business id that is not on record
NO_SUCH_BUSINESS = "{business} is not one of the businesses on your record, so nothing was changed."

# a moved answer to a place that holds no mark of the business: one question that names both places (CipherWard's words)
MOVED_UNMARKED_ASK = ("{folder} doesn't hold the small mark file that lets me recognize your business folder, so I can't tell by myself "
                      "that it is the one that was at {old}. Is {folder} where your business folder moved to? If you say yes, your "
                      "products will use {folder} from now on, and I will change nothing in it but add the mark file, in a coreforged folder that I make "
                      "if there is none.")
# the yes to it: the same business, moved, with its mark put in (CipherWard's words)
MOVED_MARKED_DONE = ("Your business folder is now {folder}. I kept {old} in your record as where it used to be, and I added a small mark "
                     "file to {folder}, with a coreforged folder to hold it if there was none, so I can recognize it.")
# a folder that is not there yet was given, and one business is on record: the yes makes the folder itself
ANOTHER_ASK_NEW = ("Your business folder is {recorded}, and you gave me {folder}. It is not there yet. Is {folder} another business, or a "
                   "mistake? If it is another business, I will add it to your record: I will make {folder}, and the coreforged folder in "
                   "it with a small mark file and a blank Brand Card. If it is a mistake, I will keep {recorded} and change nothing.")
# the same, when more than one business is on record
ANOTHER_ASK_MANY_NEW = ("Your business folders are {recorded}, and you gave me {folder}. It is not there yet. Is {folder} another "
                        "business, or a mistake? If it is another business, I will add it to your record: I will make {folder}, and the "
                        "coreforged folder in it with a small mark file and a blank Brand Card. If it is a mistake, I will keep your "
                        "business folders as they are and change nothing.")
# the another question for a folder that is there but holds no recorded business's mark, one business on record: moved is not an answer there (S19-R2g)
ANOTHER_ASK_UNMARKED = ("Your business folder is {recorded}, and you gave me {folder}. Is {folder} another business, or a mistake? If it is another "
                        "business, I will add it to your record: I will make a coreforged folder in it with a small mark file and a blank Brand Card, or, if "
                        "it already has a coreforged folder, change nothing in it but add the mark file. If it is a mistake, I will keep {recorded} and "
                        "change nothing.")
# the same, when more than one business is on record
ANOTHER_ASK_MANY_UNMARKED = ("Your business folders are {recorded}, and you gave me {folder}. Is {folder} another business, or a mistake? If it is "
                             "another business, I will add it to your record: I will make a coreforged folder in it with a small mark file and a "
                             "blank Brand Card, or, if it already has a coreforged folder, change nothing in it but add the mark file. If it is a "
                             "mistake, I will keep your business folders as they are and change nothing.")
# the yes to either, which made the folder itself
ANOTHER_DONE_NEW = ("I added {folder} as another business folder: I made {folder}, and its coreforged folder, a small mark file and a blank "
                    "Brand Card at {card}. The business folders you had are still on your record.")

# a mark yes that finds the mark of another recorded business whose own folder is not fine: it says which business, names the way out, and changes nothing (CipherWard's words, S19-R1e N2)
MARK_OTHERS = ("The mark in {folder} belongs to the business whose folder on your record is {other}, so I changed nothing in it. Ask the owner about "
               "{other} first, then ask about {folder} again.")

OWNER_WORDS = ("MARK_OTHERS", "MOVED_UNMARKED_ASK", "MOVED_MARKED_DONE", "ANOTHER_ASK_NEW", "ANOTHER_ASK_MANY_NEW", "ANOTHER_DONE_NEW", "UNMARKED_ASK",
               "ANOTHER_ASK_MANY", "ANOTHER_ADOPT_DONE", "MARK_DONE", "TAKEN", "HAS_COREFORGED", "NO_SUCH_BUSINESS",
               "FIRST_ASK", "FIRST_ASK_NEW", "ADOPT_ASK", "MOVED_ASK", "ANOTHER_ASK", "ANOTHER_HOLDS", "WHICH_ASK", "WHERE_ASK",
               "RENEW_WHERE_ASK", "FIRST_DONE", "ADOPT_DONE", "MOVED_DONE", "RENEW_DONE", "ANOTHER_DONE", "NOT_A_YES", "NO_QUESTION",
               "NOT_FULL_PATH", "NOT_A_FOLDER", "IS_A_LINK", "NO_PARENT", "LINK_INSIDE", "NOT_A_PRODUCT", "OTHERS_MARK", "NO_MARK",
               "COULD_NOT", "LABELS_FIRST", "LABELS_ADOPT", "LABELS_ANOTHER", "LABELS_MOVED", "LABELS_MARK", "LABELS_MOVED_UNMARKED", "ROW_GONE", "ROW_UNMARKED",
               "NOT_OFFERED", "MISTAKE_KEPT", "ON_RECORD", "WHICH_PICKED", "WHICH_CARD_LEAD", "ANOTHER_ASK_UNMARKED", "ANOTHER_ASK_MANY_UNMARKED")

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
    text = str(text)
    if text.startswith("\ufeff"):  # a card saved by an editor that adds a byte order mark is the same card
        text = text[1:]
    return "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")).strip()


def is_blank_card(text) -> bool:
    """Whether a card still equals the blank template, this release's or the one an earlier release wrote (OLD_BRAND_CARD_TEMPLATE): every
    reader counts such a card as no card yet."""
    return isinstance(text, str) and _normal(text) in (_normal(BRAND_CARD_TEMPLATE), _normal(OLD_BRAND_CARD_TEMPLATE))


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
        _replace(tmp, path)  # the gate's replace: it tries again on Windows while a reader holds the file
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


_READS = 20  # how many times a record that a reader holds for a moment is tried
_READ_WAIT = 0.05  # seconds between those tries


def _load_record():
    """The record as parsed, or None when there is no file. On Windows a reader that holds the file for a moment makes an open fail with
    PermissionError: that is tried 20 times, 0.05 s apart, and raised when the hold is not let go. A file that won't parse raises
    ValueError. Any other OSError is raised at once."""
    for attempt in range(_READS):
        try:
            with open(record_path(), encoding="utf-8") as handle:
                return json.load(handle)
        except FileNotFoundError:
            return None
        except PermissionError:
            if attempt == _READS - 1:
                raise
            time.sleep(_READ_WAIT)


def read_record() -> dict | None:
    """The record, or None when there is none, the file won't parse or it can't be read. It is never rebuilt from a backup."""
    try:
        data = _load_record()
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


def _state(one: dict) -> str:
    """What a recorded folder is now: "ok"; "gone" (not a folder any more, or a link); or "unmarked" (a folder, but the mark in it is
    gone, damaged or another business's). A gone folder and an unmarked one are two different questions to the owner."""
    folder = one["folder"]
    if _is_link(folder) or not os.path.isdir(folder):
        return "gone"
    mark = _read_mark(folder)
    return "ok" if mark is not None and mark["id"] == one["id"] else "unmarked"


def _missing(one: dict) -> bool:
    """Whether a recorded folder is found missing: gone, or unmarked."""
    return _state(one) != "ok"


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
            time.sleep(0.01)  # a reader lets go in a moment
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


def _ask_unmarked(one: dict) -> dict:
    _ask_put(_business_key(one["id"]), ("mark", "moved"), id=one["id"], folder=one["folder"])
    return {"ask": UNMARKED_ASK.format(folder=one["folder"]), "kind": "mark", "folder": one["folder"], "id": one["id"], "files": {}}


def _ask_for(one: dict) -> dict:
    """The question a recorded folder that is not fine is asking: unmarked when it is there, moved (or deleted) when it is gone."""
    return _ask_unmarked(one) if _state(one) == "unmarked" else _ask_moved(one)


def _listing(folders: list) -> str:
    return folders[0] if len(folders) == 1 else ", ".join(folders[:-1]) + " and " + folders[-1]


def _which(ones: list) -> dict:
    return {"ask": WHICH_ASK.format(folders=", ".join(one["folder"] for one in ones)), "kind": "which",
            "businesses": [{"id": one["id"], "folder": one["folder"]} for one in ones], "files": {}}


def _which_key(product: str) -> str:
    return "which:" + product


def _ask_which(product: str, ones: list) -> dict:
    """The which question a call with no folder gets when more than one business is on record, with a note of it for this product (with the business ids)
    so the menu page can show it as a card. A question already open for the same businesses, with no pick on it, keeps its note as it is, so its card
    keeps its id while the product asks again. Nothing is ever picked: the businesses come back in the order they are recorded."""
    ids = [one["id"] for one in ones]
    note = _ask_get(_which_key(product))
    if note is None or note.get("ids") != ids or "pick" in note:
        _ask_put(_which_key(product), ("which",), ids=ids)
    return _which(ones)


def take_pick(product: str, listed=None):
    """The business the owner picked on the menu page for this product's which question, used up (once): the business's record, or None when there is
    no live pick (none was made, 24 hours have gone, the business is no longer on the record, or another call used it first). A call with no folder asks
    this before it asks which, so nothing is ever chosen by recency."""
    if not isinstance(product, str):
        return None
    note = _ask_get(_which_key(product))
    pick = note.get("pick") if note is not None and tuple(note["kinds"]) == ("which",) else None
    if not isinstance(pick, str) or not pick:
        return None
    one = next((item for item in (businesses() if listed is None else listed) if item["id"] == pick), None)
    return one if one is not None and _ask_use(_which_key(product)) else None


def _ask_new(real: str) -> dict:
    """The first question for a folder when no business is on record: take the coreforged folder that is there, or make one."""
    return _ask_adopt(real) if os.path.isdir(os.path.join(real, "coreforged")) else _ask_first(real)


def _pending_move(key: str, listed: list):
    """The recorded business that a moved question already put for this folder (_settle_moved_unmarked) is about, while that business is not fine, so the
    move can still be taken: its record. None when no such question is pending, its note has lapsed, or the business is fine again or is not on the record."""
    note = _ask_get(key)
    if note is None or "moved" not in note["kinds"] or not isinstance(note.get("id"), str) or not note["id"]:
        return None
    one = next((item for item in listed if item["id"] == note["id"]), None)
    return one if one is not None and _state(one) != "ok" else None


def _ask_another(real: str, listed: list) -> dict:
    if not listed:  # no business is on record, so there is nothing for this to be another to: that is the first question
        return _ask_new(real)
    key = _folder_key(real)
    pending = _pending_move(key, listed)  # a moved question already put for this folder: the kit's own read before its yes must not drop it
    text, ours, takes_moved = _another_text(real, listed, pending)
    if pending is not None:
        _ask_put(key, ("another", "moved"), folder=real, id=pending["id"])  # moved added, the business's id kept
    else:
        _ask_put(key, ("another", "moved") if ours else ("another",), folder=real)
    return {"ask": text, "kind": "another", "folder": real, "recorded": [one["folder"] for one in listed], "holds_mark": ours,
            "takes_moved": takes_moved, "files": {}}


def _another_text(real: str, listed: list, pending=None):
    """The words of the another question for a folder not on record, whether the folder holds a recorded business's mark, and whether settle can take moved
    for it (takes_moved): the folder is there and holds a recorded business's mark, or a move to it is pending for a business that is not fine. Where
    moved can be taken the question offers it; where it can't, the question is another business or a mistake. It writes nothing."""
    holds = _read_mark(real)
    ours = next((one for one in listed if holds and one["id"] == holds["id"]), None)
    there = os.path.isdir(real)
    takes_moved = there and (bool(ours) or pending is not None)
    recorded = _listing([one["folder"] for one in listed])
    many = len(listed) > 1
    if not there:  # the folder given is not there yet: the yes makes the folder itself, and the words say so
        template = ANOTHER_ASK_MANY_NEW if many else ANOTHER_ASK_NEW
    elif takes_moved:
        template = ANOTHER_ASK_MANY if many else ANOTHER_ASK
    else:
        template = ANOTHER_ASK_MANY_UNMARKED if many else ANOTHER_ASK_UNMARKED
    return template.format(recorded=recorded, folder=real) + (ANOTHER_HOLDS if ours else ""), bool(ours), takes_moved


def _answer(one: dict) -> dict:
    state = _state(one)
    if state == "gone":
        return _ask_moved(one)
    if state == "unmarked":
        return _ask_unmarked(one)
    return {"folder": one["folder"], "id": one["id"], "source": "record"}


def business_folder(product: str, project_dir: str | None = None) -> dict:
    """The one read every kit makes. The answer is the business folder ({"folder", "id", "source": "record"}), a question for the owner
    ({"ask", "kind", ...}, for which the owner's answer goes to settle), or {"error"}. With one business on record and no folder given,
    it is that business. A folder given that is on record picks it, by real path. A folder given that is not on record is never
    written to or recorded before the owner's yes, and the question names both folders. With more than one business, it asks which and
    never picks by recency. With no record, it asks where, or, for a folder given, whether to make it (first) or to take the coreforged
    folder that is there (adopt). It writes nothing but a note of the question, and it searches nothing."""
    if product not in PRODUCTS and product != MENU:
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
    picked = take_pick(product, listed)  # the owner's pick on the menu page for this product's question, used once
    if picked is not None:
        return _answer(picked)
    return _ask_which(product, listed)


# --- Settling: the owner's yes ---------------------------------------------------------------------------------------------------------


def _restore(path: str, data: bytes) -> None:
    """Put a file back as it was: its old bytes, from a file of its own, by the gate's replace."""
    tmp = f"{path}.{os.getpid()}.{secrets.token_hex(4)}.tmp"
    with open(tmp, "wb") as handle:
        handle.write(data)
    try:
        _replace(tmp, path)
    except BaseException:
        if os.path.lexists(tmp):
            os.unlink(tmp)
        raise


def _undo(made: list) -> None:
    """Take away what a failed call made, the newest first: its files, then its folders (a folder only when it is empty again), and put
    back a file it wrote over (("restore", (path, its old bytes)))."""
    for kind, path in reversed(made):
        try:
            if kind == "restore":
                _restore(*path)
            elif kind == "file":
                os.remove(path)
            else:
                os.rmdir(path)
        except OSError:
            pass


def _make_folder(real: str, business_id: str, card: bool = True):
    """Make what the business folder needs: the project folder when it is not there, coreforged/, the mark, and a blank Brand Card where
    no card is yet. What this call made is taken away again if the rest can't be made. Returns (what it made, None), or (None, the
    error). What it made is a list of ("dir" or "file", path), so that the caller can take it away again if the record can't be written."""
    made = []
    try:
        if not os.path.isdir(real):
            os.mkdir(real)
            made.append(("dir", real))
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
        _undo(made)
        return None, error
    return made, None


def _mark_made(real: str, business_id: str):
    """Put a business's mark in its folder, over one that is gone, damaged or another business's: the one thing a mark yes writes. It
    makes coreforged/ when that is not there, for the mark to sit in, and changes nothing else. Returns (what it made, None), or (None, the
    error): what it made is a list of ("dir" or "file", path) that _undo takes away again if the record can't be written, and ("restore", (path, old bytes)) for a mark it
    wrote over, which _undo puts back."""
    root = os.path.join(real, "coreforged")
    path = os.path.join(root, MARK)
    tmp = f"{path}.{os.getpid()}.{secrets.token_hex(4)}.tmp"
    made = []
    try:
        if not os.path.isdir(root):
            os.mkdir(root)
            made.append(("dir", root))
        fresh = not os.path.lexists(path)
        before = None
        if not fresh and os.path.isfile(path) and not _is_link(path):  # a mark there that is damaged or another's: its bytes are kept to put back
            with open(path, "rb") as handle:
                before = handle.read()
        _write_new(tmp, json.dumps({"id": business_id, "at": _stamp()}, sort_keys=True) + "\n")
        try:
            _replace(tmp, path)
        except BaseException:
            if os.path.lexists(tmp):
                os.unlink(tmp)
            raise
        if fresh:  # a mark that was not there is the yes's own, and goes with the rest if the record can't be written
            made.append(("file", path))
        elif before is not None:  # one that was there goes back as it was, byte for byte
            made.append(("restore", (path, before)))
    except OSError as error:
        _undo(made)
        return None, error
    return made, None


def _put_mark(real: str, business_id: str):
    """The mark yes: put the mark in. Returns None, or the error."""
    return _mark_made(real, business_id)[1]


def _locked():
    """The gateway's lock on the record, held for a whole check, making and recording, so that two calls at once can't both pass the
    check. A caller that holds it calls _add_business and _change_business, which do not take it again."""
    path = record_path()
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    return journey_lock(path)


def _add_business(product: str, real: str, business_id: str, source: str, seen: list | None = None) -> dict:
    """Add a business to the record. The caller holds the lock (_locked). A record that can't be read for the moment, or one of a version this
    gateway does not change, is never written over: that raises OSError, and the caller undoes what the yes made and says so. seen, when
    given, is the businesses the caller listed before it made anything: a record that holds others by now was changed meanwhile (a hold longer
    than the tries made the first read come back empty), and that raises OSError too."""
    one = {"id": business_id, "folder": real, "made_by": product, "source": source, "at": _stamp(), "moved": [], "renewed_at": None}
    try:
        data = _load_record()
    except ValueError:  # a file that won't parse is no record
        data = None
    if isinstance(data, dict) and isinstance(data.get("version"), int) and data["version"] > VERSION:
        raise OSError(f"the record is version {data['version']}, which this gateway does not change")
    data = data if _shaped(data) else {"version": VERSION, "businesses": []}
    if seen is not None and sorted(item["id"] for item in data["businesses"]) != sorted(item["id"] for item in seen):
        raise OSError("the record changed while this was being answered")
    data["businesses"] = [item for item in data["businesses"] if item["id"] != business_id and not _same_file(item["folder"], real)]
    data["businesses"].append(one)
    _write_json(record_path(), data)
    return one


def _change_business(business_id: str, change, folder: str | None = None) -> dict | None:
    """Change one business in the record. The caller holds the lock (_locked). With folder, the change puts the business there: another business at that
    folder, in the record as it is read here, refuses it (None) before anything is changed, so two are never at one folder even when a hold left the
    caller's own read of the record empty."""
    data = read_record()
    if not data:
        return None
    found = next((item for item in data["businesses"] if item["id"] == business_id), None)
    if found is None:
        return None
    if folder is not None and any(item["id"] != business_id and _same_file(item["folder"], folder) for item in data["businesses"]):
        return None
    change(found)
    _write_json(record_path(), data)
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


def _used_by_another(place: str) -> dict:
    return {"error": f"Another call used the owner's yes for {place} a moment ago, so this one changed nothing.", "files": {}}


def _could_not(what: str, error, made=()) -> dict:
    """The record could not be written: take away what the yes made, and say that the yes did not do its work."""
    _undo(list(made))
    return {"error": COULD_NOT.format(what=what, error=error), "files": {}}


def settle(product: str, kind: str, owner_yes: str, folder: str | None = None, business: str | None = None) -> dict:
    """Take the owner's answer to a question business_folder put. Nothing changes without the owner's yes, in words that read as one
    (every part a yes), to a question that is open (24 hours). A reply that is not a yes changes nothing and leaves the question open. A
    yes with no question open changes nothing and opens the question. The kinds: first (make the folder, with coreforged/, the mark and a
    blank Brand Card, and record it), adopt (record a coreforged folder that is there, and add only its mark), moved (the recorded folder
    is where the owner says: folder is the new place; if it holds the record's mark the record changes, and if it holds no mark one question
    names both places, and its yes moves the same business and puts the mark in, never an adopt), renew (the recorded folder is gone: make it
    again at the same place, or at folder when the folder above is gone, with the same id), another (a second business), and mark (a
    recorded folder that is there but whose mark is gone or is another business's: put the mark in, and change nothing else). With more
    than one business waiting for a renew, a mark or a move to an unmarked place, business is the id of the one the yes is for (the ask gave it); without it the answer
    is which, and nothing is changed. Each call checks, makes and records under the gateway's lock, so two at once record one business,
    and a record that can't be written undoes what the yes made and says so."""
    if product not in PRODUCTS and product != MENU:
        return {"error": NOT_A_PRODUCT.format(product=product)}
    if kind not in KINDS:
        return {"error": f"{kind!r} is not a kind of answer. The kinds are {', '.join(KINDS)}."}
    if kind in ("renew", "mark"):
        with _locked():
            return (_settle_renew if kind == "renew" else _settle_mark)(product, owner_yes, folder, business)
    real, refused = _given(folder)
    if refused:
        return {"error": refused}
    with _locked():
        if kind == "moved":
            return _settle_moved(product, owner_yes, real, business)
        return _settle_new(product, kind, owner_yes, real)


def _settle_new(product: str, kind: str, owner_yes: str, real: str) -> dict:
    """The yes for first, adopt or another, with the lock held: the check, the making and the recording are one step."""
    listed = businesses()
    already = next((one for one in listed if _same_file(one["folder"], real)), None)
    if already is not None:  # it is on record: nothing to make, and if it is not fine, what is wrong with it is its own question
        return dict(_answer(already), files={})
    if kind == "first" and listed:  # a record has come since the question: the folder is another business, and that is its own question
        return _ask_another(real, listed)
    if kind == "another" and not listed:  # the record is gone since the question: this would be the first business, its own question
        return _ask_new(real)
    held, _ = _held(_folder_key(real), kind, real, owner_yes)
    if held:
        if held.get("noted") and not _ask_get(_folder_key(real)):
            (_ask_adopt if kind == "adopt" else _ask_first if kind == "first" else lambda r: _ask_another(r, listed))(real)
        return held
    if not _ask_use(_folder_key(real)):
        return _used_by_another(real)
    has_root = os.path.isdir(os.path.join(real, "coreforged"))
    if kind == "adopt" and not has_root:
        return {"error": f"{real} has no coreforged folder to take as a business folder, so nothing was changed.", "files": {}}
    mark = _read_mark(real)
    if mark is not None and any(one["id"] == mark["id"] for one in listed):
        other = next(one["folder"] for one in listed if one["id"] == mark["id"])
        return {"error": OTHERS_MARK.format(folder=real, other=other), "files": {}}
    business_id = mark["id"] if mark else "b-" + secrets.token_hex(6)
    adopting = kind == "adopt" or has_root  # first and another take a coreforged folder that came since as it is: no card is added
    made, error = _make_folder(real, business_id, card=not adopting)
    if error is not None:
        return {"error": COULD_NOT.format(what=f"The folder {real}", error=error), "files": {}}
    try:
        one = _add_business(product, real, business_id, "adopted" if adopting else ("another" if kind == "another" else "made"), seen=listed)
    except OSError as error:
        return _could_not(f"The record of {real}", error, made)
    card = card_places(real)[0]
    more = kind == "another" or bool(listed)  # another business is on record: this one was added to it, and the words say so
    if adopting:
        words = ANOTHER_ADOPT_DONE if more else ADOPT_DONE
    elif more:
        words = ANOTHER_DONE_NEW if ("dir", real) in made else ANOTHER_DONE  # the yes made the folder itself, or only what goes in it
    else:
        words = FIRST_DONE
    return {"folder": real, "id": one["id"], "made": not adopting, "made_project": ("dir", real) in made, "source": one["source"],
            "card": None if adopting else card, "next": words.format(folder=real, card=card), "files": {}}


def _settle_moved(product: str, owner_yes: str, real: str, business: str | None = None) -> dict:
    """The moved yes, with the lock held. The place the owner names is the answer to the move. When it holds the mark of a recorded business,
    the mark says which and the record changes; when it holds no mark at all, it is one question naming both places
    (_settle_moved_unmarked), never an adopt; when its mark is one this record does not know, it is the adopt question, as before. business,
    when given, has to be the business whose mark is there."""
    mark = _read_mark(real)
    if mark is None:  # no mark of any business there: the same business moves, on the yes to a question that names both places
        return _settle_moved_unmarked(owner_yes, real, business)
    one = next((item for item in businesses() if item["id"] == mark["id"]), None)
    if one is None:
        return _ask_adopt(real, said=NO_MARK.format(folder=real))
    named = next((item for item in businesses() if item["id"] == business), None) if business else None
    if named is not None and _same_file(named["folder"], real):  # the folder is the named business's own recorded folder, holding another's mark: its mark question, never a move to another business
        return dict(_answer(named), files={})
    if business is not None and business != one["id"]:  # the owner named one business and the mark there is another's: nothing is changed
        return {"error": OTHERS_MARK.format(folder=real, other=one["folder"]), "files": {}}
    if any(other["id"] != one["id"] and _same_file(other["folder"], real) for other in businesses()):  # that folder is another business's
        return {"error": TAKEN.format(folder=real), "files": {}}  # whatever mark is in it: two businesses at one folder is never made
    key = _business_key(one["id"])
    if _same_file(one["folder"], real):
        return {"folder": one["folder"], "id": one["id"], "source": "record", "files": {}}
    note = _ask_get(key)
    folder_note = _ask_get(_folder_key(real))
    open_key = key if note is not None and "moved" in note["kinds"] else _folder_key(real) if folder_note and "moved" in folder_note["kinds"] else None
    if not _is_yes(owner_yes):
        return {"ask": NOT_A_YES.format(folder=real), "kind": "moved", "folder": real, "files": {}, "open": open_key is not None}
    if open_key is None:
        _ask_for(one)
        return {"ask": NO_QUESTION.format(folder=real), "kind": "moved", "folder": real, "files": {}, "open": False, "noted": True}
    if not _ask_use(open_key):
        return _used_by_another(real)
    old = one["folder"]

    def move(item):
        item["moved"] = list(item.get("moved", [])) + [{"from": old, "at": _stamp()}]
        item["folder"] = real

    try:
        changed = _change_business(one["id"], move, folder=real)
    except OSError as error:
        return _could_not("The change to your record", error)
    if changed is None:
        return {"error": "The record changed while this was being answered, so nothing was changed. Ask again.", "files": {}}
    return {"folder": real, "id": one["id"], "moved": True, "source": "record", "next": MOVED_DONE.format(folder=real, old=old), "files": {}}


# What each kind of repair is for: a renew answers a folder that is gone, a mark one that is there without its mark, a moved either.
_NEEDS = {"renew": ("gone",), "mark": ("unmarked",), "moved": ("gone", "unmarked")}


def _waiting(kind: str) -> list:
    """The recorded businesses in the state this kind of yes is for whose question is still open and takes this kind."""
    found = []
    for one in businesses():
        if _state(one) not in _NEEDS[kind]:
            continue
        note = _ask_get(_business_key(one["id"]))
        if note is not None and kind in note["kinds"]:
            found.append(one)
    return found


def _no_question(one, owner_yes, folder: str, kind: str) -> dict:
    """A yes with no question open for this business: nothing is changed, and on a yes the question is opened for the next yes. The reply
    names the kind that belongs to what is wrong with the folder now, which is not always the kind that was called."""
    state = _state(one) if one is not None else "ok"
    if state != "ok":
        if kind != "moved":  # a moved answer stays one: the question opened for it takes the same kind
            kind = "mark" if state == "unmarked" else "renew"
        if _is_yes(owner_yes):
            _ask_for(one)
    return {"ask": NO_QUESTION.format(folder=folder), "kind": kind, "folder": folder, "files": {}, "open": False, "noted": True}


def _pick(kind: str, owner_yes, folder, business):
    """The recorded business a renew or a mark yes is for: (it, None), or (None, the reply that says why none is, with nothing changed).
    It is the one the caller names by id (business), or, for a mark, by its folder; or else the one business whose question is open. With
    more than one waiting and none named, the reply is which: the folder given to a renew is where to make the new one, not which."""
    ones = businesses()
    waiting = _waiting(kind)
    if business is not None:
        chosen = next((one for one in ones if one["id"] == business), None)
        if chosen is None:
            return None, {"error": NO_SUCH_BUSINESS.format(business=business), "files": {}}
    elif kind == "mark" and isinstance(folder, str):
        chosen = next((one for one in ones if _same_file(one["folder"], folder)), None)
        if chosen is None:
            return None, {"error": NO_SUCH_BUSINESS.format(business=folder), "files": {}}
    elif len(waiting) == 1:
        return waiting[0], None
    elif len(waiting) > 1:
        return None, dict(_which(waiting), then=kind)
    else:
        broken = [one for one in ones if _state(one) != "ok"]
        if len(broken) > 1:
            return None, dict(_which(broken), then=kind)
        shown = broken[0]["folder"] if broken else "your business folder"
        return None, _no_question(broken[0] if broken else None, owner_yes, shown, kind)
    if any(one["id"] == chosen["id"] for one in waiting):
        return chosen, None
    return None, _no_question(chosen, owner_yes, chosen["folder"], kind)


def _settle_moved_unmarked(owner_yes: str, real: str, business: str | None) -> dict:
    """A moved answer to a place that holds no mark of any business, with the lock held (when the business moved, the owner gives
    the new place). Never an adopt, never a second business. The first yes puts one question that names both places. Its yes moves the same
    business: its id stays, its old place is kept in moved, the mark goes in (with coreforged/ when there is none) and no card is made. The
    business is the one named, or the one whose moved question is open; with two or more and none named, the reply is which."""
    if not os.path.isdir(real):
        return {"error": NOT_A_FOLDER.format(folder=real), "files": {}}
    one, reply = _pick("moved", owner_yes, real, business)
    if one is None:
        return reply
    if any(other["id"] != one["id"] and _same_file(other["folder"], real) for other in businesses()):
        return {"error": TAKEN.format(folder=real), "files": {}}
    if _same_file(one["folder"], real):  # the recorded folder itself, there without its mark: that is the mark question
        return dict(_answer(one), files={})
    old, key = one["folder"], _folder_key(real)
    note = _ask_get(key)
    asked = note is not None and "moved" in note["kinds"] and note.get("id") == one["id"]
    if not _is_yes(owner_yes):
        return {"ask": NOT_A_YES.format(folder=real), "kind": "moved", "folder": real, "id": one["id"], "files": {}, "open": asked}
    if not asked:
        _ask_put(key, ("moved",), id=one["id"], folder=real)
        return {"ask": MOVED_UNMARKED_ASK.format(folder=real, old=old), "kind": "moved", "folder": real, "id": one["id"], "old": old,
                "files": {}}
    if not _ask_use(key):
        return _used_by_another(real)
    made, error = _mark_made(real, one["id"])
    if error is not None:
        return {"error": COULD_NOT.format(what=f"The mark in {real}", error=error), "files": {}}

    def move(item):
        item["moved"] = list(item.get("moved", [])) + [{"from": old, "at": _stamp()}]
        item["folder"] = real

    try:
        changed = _change_business(one["id"], move, folder=real)
    except OSError as error:
        return _could_not("The change to your record", error, made)
    if changed is None:
        _undo(made)
        return {"error": "The record changed while this was being answered, so nothing was changed. Ask again.", "files": {}}
    _drop(_note_file(_business_key(one["id"])))  # the moved question is answered
    return {"folder": real, "id": one["id"], "moved": True, "marked": True, "source": "record",
            "next": MOVED_MARKED_DONE.format(folder=real, old=old), "files": {}}


def _settle_mark(product: str, owner_yes: str, folder, business) -> dict:
    one, reply = _pick("mark", owner_yes, folder, business)
    if one is None:
        return reply
    place = one["folder"]
    if not _is_yes(owner_yes):
        return {"ask": NOT_A_YES.format(folder=place), "kind": "mark", "folder": place, "id": one["id"], "files": {}, "open": True}
    root = os.path.join(place, "coreforged")
    if _is_link(root) or (os.path.lexists(root) and not os.path.isdir(root)):
        return {"error": LINK_INSIDE.format(path=root), "files": {}}
    held = _read_mark(place)
    owner = next((item for item in businesses()
                  if held is not None and item["id"] == held["id"] and item["id"] != one["id"] and _state(item) != "ok"), None)
    if owner is not None:  # the mark is a recorded business's whose own folder is not fine, so it may be that one's, moved here: nothing is replaced
        return {"error": MARK_OTHERS.format(folder=place, other=owner["folder"]), "files": {}}
    if not _ask_use(_business_key(one["id"])):
        return _used_by_another(place)
    error = _put_mark(place, one["id"])
    if error is not None:
        return {"error": COULD_NOT.format(what=f"The mark in {place}", error=error), "files": {}}
    return {"folder": place, "id": one["id"], "made": False, "marked": True, "source": "record",
            "next": MARK_DONE.format(folder=place), "files": {}}


def _settle_renew(product: str, owner_yes: str, folder, business) -> dict:
    one, reply = _pick("renew", owner_yes, folder, business)
    if one is None:
        return reply
    place = one["folder"]
    if folder is None and os.path.lexists(place):  # a link, or a file, is at the recorded place: nothing is made through it, and the question stays open
        return {"error": (IS_A_LINK if _is_link(place) else NOT_A_FOLDER).format(folder=place), "files": {}}
    if folder is not None:
        real, refused = _given(folder)
        if refused:
            return {"error": refused}
        if any(other["id"] != one["id"] and _same_file(other["folder"], real) for other in businesses()):
            return {"error": TAKEN.format(folder=real), "files": {}}
        if os.path.isdir(os.path.join(real, "coreforged")):
            mark = _read_mark(real)
            if mark is not None and mark["id"] == one["id"]:  # this business's own folder, moved there: that is the moved yes, nothing is made
                return _settle_moved(product, owner_yes, real, one["id"])
            return {"error": HAS_COREFORGED.format(folder=real), "files": {}}
        place = real
    if not _is_yes(owner_yes):
        return {"ask": NOT_A_YES.format(folder=place), "kind": "renew", "folder": place, "id": one["id"], "files": {}, "open": True}
    if folder is None and not os.path.isdir(os.path.dirname(place)):  # the folder above is gone too: the owner says where
        return {"ask": RENEW_WHERE_ASK.format(folder=place), "kind": "renew", "folder": place, "id": one["id"], "files": {}}
    if not _ask_use(_business_key(one["id"])):
        return _used_by_another(place)
    made, error = _make_folder(place, one["id"], card=True)
    if error is not None:
        return {"error": COULD_NOT.format(what=f"The folder {place}", error=error), "files": {}}
    mark = _read_mark(place)
    if mark is None or mark["id"] != one["id"]:  # a coreforged folder with a mark of its own came since: nothing of this business's is there
        _undo(made)
        return {"error": HAS_COREFORGED.format(folder=place), "files": {}}
    old = one["folder"]

    def renew(item):
        if not _same_file(old, place):
            item["moved"] = list(item.get("moved", [])) + [{"from": old, "at": _stamp()}]
        item["folder"] = place
        item["renewed_at"] = _stamp()

    try:
        changed = _change_business(one["id"], renew, folder=place)
    except OSError as error:
        return _could_not(f"The record of {place}", error, made)
    if changed is None:
        _undo(made)
        return {"error": "The record changed while this was being answered, so nothing was changed. Ask again.", "files": {}}
    return {"folder": place, "id": one["id"], "made": True, "made_project": ("dir", place) in made, "renewed": True, "source": "record",
            "card": card_places(place)[0], "next": RENEW_DONE.format(folder=place), "files": {}}


# --- On the menu page: the owner's own screen (S19-R2b) ---------------------------------------------------------------------------
#
# The menu page shows "Your business folder" (each recorded folder) and a card for each open question, so what chat does can be done there. A card
# is made from a live note and the record as they are now, and making it writes nothing. The owner's click is their own yes, from their own screen,
# so the page's answer runs the same settle call as chat with "yes" as the owner's words, and a typed path goes through the same place rules as a
# path an AI passes (settle's and business_folder's _given). The id of a card is a digest of its note's key and time: no path is in it.

MENU = "menu"  # the caller the menu page gives business_folder and settle
FOLDER_GATE = "business_folder"  # the gate name a folder card carries on the menu page's card path
WHERE_ID = hashlib.sha256(b"cfmcp-folder-where").hexdigest()[:32]  # the where control's one id

# the buttons on a card for a new business folder (first).
LABELS_FIRST = {"first": "Yes, make it there", "mistake": "No, that was a mistake"}
# the buttons on a card for a folder that already has a coreforged folder (adopt).
LABELS_ADOPT = {"adopt": "Yes, that is my business folder", "mistake": "No, that was a mistake"}
# the buttons on a card for a folder given beside the business already on record (another).
LABELS_ANOTHER = {"moved": "It is my business folder, moved here", "another": "It is another business", "mistake": "No, that was a mistake"}
# the buttons on a card for a recorded folder that is gone (moved): its typed place, a new one, or leave it.
LABELS_MOVED = {"moved": "It moved: use the folder I typed", "renew": "Make a new one (where I typed, or where it was)", "mistake": "Leave it for now"}
# the buttons on a card for a recorded folder that has lost its mark (mark): the mark back, its typed place, or leave it.
LABELS_MARK = {"mark": "Yes, put the mark back", "moved": "It moved: use the folder I typed", "mistake": "Leave it for now"}
# the buttons on the card that names both places when the folder the owner gave holds no mark (moved_unmarked).
LABELS_MOVED_UNMARKED = {"moved": "Yes, my business folder moved there", "mistake": "No, that was a mistake"}
CARD_LABELS = {"first": LABELS_FIRST, "adopt": LABELS_ADOPT, "another": LABELS_ANOTHER, "moved": LABELS_MOVED, "mark": LABELS_MARK,
               "moved_unmarked": LABELS_MOVED_UNMARKED, "which": {}}
# under a recorded folder on the menu page's row when the folder is not there.
ROW_GONE = "This folder is not there any more."
# under a recorded folder on the menu page's row when the folder is there but its small mark file is gone or is another business's.
ROW_UNMARKED = "This folder is there, but the small mark file that lets me recognize it is missing, damaged or another business's."
# the menu page's reply to an answer the question did not offer.
NOT_OFFERED = "That is not one of the answers to this question, so nothing was changed."
# the menu page's reply to "mistake": nothing changes and the question stays open.
MISTAKE_KEPT = "Nothing was changed. You can answer this question here until a day after it was asked."
# the menu page's reply when the answer finds the folder already on the record.
ON_RECORD = "{folder} is already your business folder, so nothing was changed."
# the menu page's which card names the product that asks (S19-R2d): this opens the question's own words.
WHICH_CARD_LEAD = "{product} asks: "
# the menu page's reply when the owner picks the business a product's which question is for (S19-R2d): used once, then the question is asked again.
WHICH_PICKED = "I will use {folder} the next time {product} asks which business this is for. After that I ask again."


def product_name(product: str) -> str:
    """The name the menu shows for a product: the product table's (cfmcp_product_identity), else the name as it was given."""
    from coreforged_mcp import cfmcp_product_identity
    identity = cfmcp_product_identity.identity_for(product)
    return identity.name if identity is not None else str(product)


def _card_id(key: str, asked_at) -> str:
    return hashlib.sha256(f"cfmcp-folder-card:{key}:{asked_at}".encode("utf-8", "surrogatepass")).hexdigest()[:32]


def _live_notes() -> list:
    """Every note of a question still open (24 hours), read and checked as _ask_get checks one. It changes nothing but the notes that have lapsed."""
    folder = asks_folder()
    try:
        names = [name for name in os.listdir(folder) if name.endswith(".json")]
    except OSError:
        return []
    found = []
    for name in names:
        try:
            with open(os.path.join(folder, name), encoding="utf-8") as handle:
                key = json.load(handle).get("key")
        except (OSError, ValueError, AttributeError):
            continue
        note = _ask_get(key) if isinstance(key, str) else None
        if note is not None:
            found.append(note)
    return found


def _card(note: dict, kind: str, text: str, choices: list, typed: bool = False, business=None, labels=None) -> dict:
    return {"id": _card_id(note["key"], note["asked_at"]), "kind": kind, "text": text, "choices": choices,
            "labels": dict(CARD_LABELS[kind]) if labels is None else labels, "typed": typed, "business": business, "folder": note.get("folder"),
            "note": note["key"]}


def _card_for(note: dict, listed: list):
    """The card for one live note, or None when its question no longer stands: the folder came onto the record, a recorded folder is fine again."""
    key, kinds, real = note["key"], tuple(note["kinds"]), note.get("folder")
    if key.startswith("business:"):
        one = next((item for item in listed if item["id"] == note.get("id")), None)
        if one is None:
            return None
        state = _state(one)
        if kinds == ("moved", "renew") and state == "gone":
            return _card(note, "moved", MOVED_ASK.format(folder=one["folder"]), ["moved", "renew", "mistake"], typed=True, business=one["id"])
        if kinds == ("mark", "moved") and state == "unmarked":
            return _card(note, "mark", UNMARKED_ASK.format(folder=one["folder"]), ["mark", "moved", "mistake"], typed=True, business=one["id"])
        return None
    if key.startswith("which:"):  # a call with no folder asked which business it is for: one choice for each, labelled with its folder
        if kinds != ("which",) or "pick" in note or len(listed) < 2 or note.get("ids") != [item["id"] for item in listed]:  # a pick waits to be used, or the record changed since
            return None
        return _card(note, "which", WHICH_CARD_LEAD.format(product=product_name(key[len("which:"):])) + _which(listed)["ask"], [item["id"] for item in listed],
                     labels={item["id"]: item["folder"] for item in listed})
    if not key.startswith("folder:") or not isinstance(real, str) or any(_same_file(item["folder"], real) for item in listed):
        return None
    if kinds == ("first",) and not listed:
        return _card(note, "first", (FIRST_ASK_NEW if not os.path.isdir(real) else FIRST_ASK).format(folder=real), ["first", "mistake"])
    if kinds == ("adopt",) and not listed:
        return _card(note, "adopt", ADOPT_ASK.format(folder=real), ["adopt", "mistake"])
    pending = next((item for item in listed if "moved" in kinds and isinstance(note.get("id"), str) and item["id"] == note["id"] and _state(item) != "ok"), None)  # not once the business is fine again (J1)
    if pending is not None and kinds in (("moved",), ("another", "moved")):  # the move to a place with no mark is asked, and a kit's own read of the folder keeps it open
        return _card(note, "moved_unmarked", MOVED_UNMARKED_ASK.format(folder=real, old=pending["folder"]), ["moved", "mistake"], business=pending["id"])
    if kinds in (("another",), ("another", "moved")) and listed:
        text, ours, _taken = _another_text(real, listed)
        return _card(note, "another", text, (["moved"] if "moved" in kinds and ours else []) + ["another", "mistake"])  # moved only while the folder holds a recorded business's mark
    return None


def open_questions() -> list:
    """The questions the owner can answer now, one card for each live note whose question still stands: {"id", "kind", "text", "choices", "labels",
    "typed", "business", "folder"}. The words are the question's own, as business_folder put it. It writes nothing. A question put to the owner
    that has no note (which, where) is no card here: the row lists every business, and the where control is the row's own."""
    listed = businesses()
    found = []
    for note in sorted(_live_notes(), key=lambda item: (item["asked_at"], item["key"])):
        try:
            card = _card_for(note, listed)
        except (OSError, ValueError, KeyError, TypeError):
            card = None
        if card is not None:
            found.append(card)
    return found


def page_cards() -> list:
    """The cards as the menu page gets them: no folder and no business id beyond the question's own words and its card id."""
    return [{key: value for key, value in card.items() if key not in ("business", "folder", "note")} for card in open_questions()]


def folder_row() -> dict:
    """The row "Your business folder", for the owner's own page only: each recorded folder with what is wrong with it, if anything, and, when no
    business is on record, the where control. Only what is on the record: a folder asked about and not yet recorded is not on it."""
    ones = businesses()
    row = {"businesses": []}
    for one in ones:
        state = _state(one)
        row["businesses"].append({"id": one["id"], "folder": one["folder"], "state": state, "note": ROW_GONE if state == "gone" else ROW_UNMARKED if state == "unmarked" else ""})
    if not ones:
        row["where"] = {"id": WHERE_ID, "text": WHERE_ASK, "choices": ["where"], "typed": True}
    return row


def _page_reply(reply: dict) -> dict:
    """settle's or business_folder's reply as the page says it: a refusal (unclear, the card stays), a question (not_yet, a card of its own comes), or done (pass)."""
    if "error" in reply:
        return {"verdict": "unclear", "words": reply["error"]}
    if "ask" in reply:
        return {"verdict": "not_yet", "words": reply["ask"]}
    return {"verdict": "pass", "words": reply.get("next") or ON_RECORD.format(folder=reply.get("folder", ""))}


def page_answer(card_id, choice, typed=None):
    """The owner's answer to a card, from their own screen (the caller has checked that): None when no open question has this card id (answered, lapsed,
    changed or never asked), else {"verdict", "words"}. The answer has to be one the card offers. mistake changes nothing. Every other answer is the owner's
    yes to the question, and runs the same settle call chat runs, with "yes" as the owner's words: the folder is the note's own, or the place the owner
    typed (a moved or a renew), which settle checks with the place rules."""
    card = next((item for item in open_questions() if item["id"] == card_id), None) if isinstance(card_id, str) else None
    if card is None:
        return None
    if card["kind"] == "which":
        return _pick_which(card, choice)
    if choice not in card["choices"]:
        return {"verdict": "unclear", "words": NOT_OFFERED}
    if choice == "mistake":
        return {"verdict": "not_yet", "words": MISTAKE_KEPT}
    place = typed.strip() if isinstance(typed, str) else ""
    if choice == "moved" and card["typed"]:
        reply = settle(MENU, "moved", "yes", folder=place, business=card["business"])
    elif choice == "moved":
        reply = settle(MENU, "moved", "yes", folder=card["folder"], business=card["business"])
    elif choice == "renew":
        reply = settle(MENU, "renew", "yes", folder=place or None, business=card["business"])
    elif choice == "mark":
        reply = settle(MENU, "mark", "yes", business=card["business"])
    else:
        reply = settle(MENU, choice, "yes", folder=card["folder"])
    return _page_reply(reply)


def _pick_which(card: dict, choice):
    """The owner's pick of the business a which question is for, from their own screen: kept on the question's note with no settle call, for the next
    call with no folder from that product to use once (take_pick)."""
    if choice not in card["choices"]:
        return {"verdict": "unclear", "words": NOT_OFFERED}
    one = next((item for item in businesses() if item["id"] == choice), None)
    note = _ask_get(card["note"])
    if one is None or note is None:
        return None
    _ask_put(card["note"], ("which",), ids=note.get("ids"), pick=choice)
    return {"verdict": "pass", "words": WHICH_PICKED.format(folder=one["folder"], product=product_name(card["note"][len("which:"):]))}


def page_where(typed):
    """The owner's typed place for a first business folder, from their own screen: None when a business is on record (nothing asks where), else the
    reply of business_folder for that place, so the place rules apply: a refusal in its own words, or the next question (first or adopt), noted and
    nothing made before the owner's yes."""
    if businesses():
        return None
    return _page_reply(business_folder(MENU, typed.strip() if isinstance(typed, str) else ""))
