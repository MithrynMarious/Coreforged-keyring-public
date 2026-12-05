# INTENT: code does draw the which card with the question's words alone, and the which test pins that text; check expects the card's text to be that product's name and "asks: " before the question in that one test, and nothing else of the file changes; spec says his word at 18:39:32 ("Yes, these words") and CipherWard's S19-R2c finding 1: the card reads "{product} asks: " before the question
# The header it landed with: code does draw no card for the which question, and this test pins that the page has nothing for it; check expects no card for which in that one test, and nothing else of the file changes; spec says CipherWard's S19-R2b finding 1 on his word at 17:30:54 ("On the page too"): a which question is a card on the page with one choice for each business, answered there with no settle call
"""S19-R2b: the business folder on Claude's menu (DEC-015: everything can be done through the menu, in every product).

INTENT: code does show no business folder on the menu page and answer no folder question there (the questions go through chat only); check expects (the merged business folder
tests stand as they are: settle's reply, the notes, the place rules); spec says (his request DEC-015 and the S19 design, 2.7, AC-11, AC-14): the owner's own page shows "Your business
folder" with each recorded folder, a card for each open folder question (first, adopt, another, moved, mark, renew) offering the question's own choices, a typed path through the
module's place rules, and an answer on the page runs the same settle call as chat, counted as the owner's own yes from their own screen; mistake changes nothing; no path goes in a log
or a URL. Every folder is made up.
"""
import json
import os
import shutil

import pytest

from coreforged_mcp import cfmcp_business_folder as bf
from coreforged_mcp import cfmcp_gate as g
from test_release154_menu_guard import PAGE_PATH, send
from test_wp04_c2a_owner_screen import _no_browser_and_no_page_left_running, ai_session, owner_session  # noqa: F401  (fixtures)

REAL_EXPANDUSER = os.path.expanduser  # before any fixture changes it
KIT = "financial-foundation"


def world(tmp_path, monkeypatch, name):
    """A made-up HOME and a made-up place for businesses, and the module reading them."""
    root = tmp_path / name
    home, biz = root / "home", root / "biz"
    home.mkdir(parents=True)
    biz.mkdir(parents=True)
    monkeypatch.setattr(os.path, "expanduser", lambda p: str(home) + p[1:] if p == "~" or p.startswith(("~/", "~\\")) else REAL_EXPANDUSER(p))
    return home, biz


def status(url, cookie):
    reply = send(url, "GET", PAGE_PATH + "/status", cookie=cookie)
    assert reply.status == 200
    return json.loads(reply.body)


def press(url, cookie, card, answer, typed=None):
    body = {"gate": bf.FOLDER_GATE, "answer": answer, "name": card["id"]}
    if typed is not None:
        body["folder"] = typed
    reply = send(url, "POST", PAGE_PATH + "/gate", cookie=cookie, body=body)
    return reply.status, json.loads(reply.body)


def cards(url, cookie):
    return [card for card in status(url, cookie).get("asks", []) if card["gate"] == bf.FOLDER_GATE]


def card_of(url, cookie, kind):
    found = [card for card in cards(url, cookie) if card["kind"] == kind]
    assert len(found) == 1, (kind, cards(url, cookie))
    return found[0]


def owner_page():
    url, live, ai = ai_session()
    return url, owner_session(live), ai


def record_one(biz, name="one"):
    place = biz / name
    assert bf.business_folder(KIT, str(place))["kind"] == "first"
    done = bf.settle(KIT, "first", "yes", str(place))
    assert "error" not in done and done["source"] == "made", done
    return place, done["id"]


# One scenario per question: it makes the question as the module asks it, and says the answer chat gives and the answer the page's card takes.
def scn_first(biz):
    place = biz / "alpha"
    assert bf.business_folder(KIT, str(place))["kind"] == "first"
    return {"kind": "first", "choice": "first", "typed": None, "chat": lambda: bf.settle(KIT, "first", "yes", str(place))}


def scn_adopt(biz):
    place = biz / "beta"
    (place / "coreforged").mkdir(parents=True)
    assert bf.business_folder("eom", str(place))["kind"] == "adopt"
    return {"kind": "adopt", "choice": "adopt", "typed": None, "chat": lambda: bf.settle("eom", "adopt", "yes", str(place))}


def scn_another(biz):
    record_one(biz)
    two = biz / "two"
    assert bf.business_folder("business-plan", str(two))["kind"] == "another"
    return {"kind": "another", "choice": "another", "typed": None, "chat": lambda: bf.settle("business-plan", "another", "yes", str(two))}


def scn_moved(biz):
    one, _ = record_one(biz)
    new = biz / "moved_here"
    one.rename(new)
    assert bf.business_folder(KIT)["kind"] == "moved"
    return {"kind": "moved", "choice": "moved", "typed": str(new), "chat": lambda: bf.settle(KIT, "moved", "yes", str(new))}


def scn_renew(biz):
    one, _ = record_one(biz)
    shutil.rmtree(one)
    assert bf.business_folder(KIT)["kind"] == "moved"
    return {"kind": "moved", "choice": "renew", "typed": None, "chat": lambda: bf.settle(KIT, "renew", "yes")}


def scn_mark(biz):
    one, _ = record_one(biz)
    os.remove(one / "coreforged" / bf.MARK)
    assert bf.business_folder(KIT)["kind"] == "mark"
    return {"kind": "mark", "choice": "mark", "typed": None, "chat": lambda: bf.settle(KIT, "mark", "yes")}


SCENARIOS = {"first": scn_first, "adopt": scn_adopt, "another": scn_another, "moved": scn_moved, "renew": scn_renew, "mark": scn_mark}


def snapshot(home, biz):
    """The record and every file under the business places, with ids, times, the caller's name and the made-up root left out, so two worlds compare."""
    record_file = home / ".coreforged" / "business" / "folders.json"
    record = json.loads(record_file.read_text(encoding="utf-8")) if record_file.exists() else None
    ids = [one["id"] for one in (record or {"businesses": []})["businesses"]]
    root = os.path.realpath(biz)

    def clean(text):
        if isinstance(text, list):
            return [clean(item) for item in text]
        if isinstance(text, dict):
            return {key: clean(item) for key, item in text.items()}
        if not isinstance(text, str):
            return text
        for number, one in enumerate(ids):
            text = text.replace(one, f"ID{number}")
        return text.replace(root, "<biz>").replace(root.replace("\\", "/"), "<biz>").replace(str(biz), "<biz>")

    if record:
        for one in record["businesses"]:
            one.pop("made_by", None)
            one["at"] = "T"
            one["renewed_at"] = None if one.get("renewed_at") is None else "T"
            one["moved"] = [{"from": move["from"], "at": "T"} for move in one.get("moved", [])]
    files = {}
    for folder, _dirs, names in os.walk(biz):
        for name in names:
            path = os.path.join(folder, name)
            text = open(path, encoding="utf-8").read()
            if name == bf.MARK:
                mark = json.loads(text)
                mark["at"] = "T"
                text = json.dumps(mark, sort_keys=True)
            files[clean(os.path.relpath(path, biz).replace("\\", "/"))] = clean(text)
    dirs = sorted(clean(os.path.relpath(os.path.join(folder, name), biz).replace("\\", "/")) for folder, names, _ in os.walk(biz) for name in names)
    return json.dumps(clean(record), sort_keys=True), files, dirs


# --- 1. The row -------------------------------------------------------------------------------------------------------------------------


def test_the_row_shows_each_recorded_folder_on_the_owners_page_only(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch, "row")
    one, first_id = record_one(biz, "one")
    assert bf.business_folder("eom", str(biz / "two"))["kind"] == "another"
    two = biz / "two"
    bf.settle("eom", "another", "yes", str(two))
    url, owner, ai = owner_page()
    row = status(url, owner)["folder"]
    shown = {one["id"]: (one["folder"], one["state"]) for one in row["businesses"]}
    assert len(shown) == 2 and shown[first_id] == (os.path.realpath(one), "ok") and {state for _, state in shown.values()} == {"ok"}
    assert "where" not in row  # a business is on record: nothing asks where
    reply = send(url, "GET", PAGE_PATH + "/status", cookie=ai)
    body = reply.body.decode("utf-8") if isinstance(reply.body, bytes) else reply.body
    assert "folder" not in json.loads(body) and str(biz).replace("\\", "/") not in body.replace("\\\\", "/").replace("\\", "/")  # no row, and no path, on a page that isn't the owner's


def test_the_row_holds_only_what_is_on_record_never_a_folder_only_asked_about(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch, "row2")
    url, owner, _ai = owner_page()
    assert status(url, owner)["folder"]["businesses"] == [] and status(url, owner)["folder"]["where"]["id"]  # none on record: the row asks where
    assert bf.business_folder(KIT, str(biz / "alpha"))["kind"] == "first"  # asked, not recorded
    row = status(url, owner)["folder"]
    assert row["businesses"] == []
    record_one(biz, "kept")
    assert bf.business_folder("eom", str(biz / "asked_only"))["kind"] == "another"
    assert [os.path.basename(one["folder"]) for one in status(url, owner)["folder"]["businesses"]] == ["kept"]


def test_the_row_says_what_is_wrong_with_a_recorded_folder(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch, "row3")
    one, _ = record_one(biz, "one")
    url, owner, _ai = owner_page()
    os.remove(one / "coreforged" / bf.MARK)
    assert [item["state"] for item in status(url, owner)["folder"]["businesses"]] == ["unmarked"]
    shutil.rmtree(one)
    assert [item["state"] for item in status(url, owner)["folder"]["businesses"]] == ["gone"]


# --- 2. The cards -----------------------------------------------------------------------------------------------------------------------


def test_each_open_question_is_a_card_in_its_own_words_with_its_own_choices(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch, "cards")
    url, owner, _ai = owner_page()
    asked = {}
    place = biz / "alpha"
    asked["first"] = bf.business_folder(KIT, str(place))
    assert [card["text"] for card in cards(url, owner)] == [asked["first"]["ask"]] and cards(url, owner)[0]["kind"] == "first"
    assert cards(url, owner)[0]["choices"] == ["first", "mistake"] and cards(url, owner)[0]["gate"] == bf.FOLDER_GATE
    adopt = biz / "beta"
    (adopt / "coreforged").mkdir(parents=True)
    ask = bf.business_folder("eom", str(adopt))
    assert card_of(url, owner, "adopt")["text"] == ask["ask"] and card_of(url, owner, "adopt")["choices"] == ["adopt", "mistake"]
    assert "alpha" not in json.dumps(card_of(url, owner, "adopt")["id"]) and len({card["id"] for card in cards(url, owner)}) == 2  # ids, never a path


def test_a_card_for_each_kind_after_a_record_is_made(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch, "cards2")
    one, _ = record_one(biz)
    url, owner, _ai = owner_page()
    other = biz / "two"
    ask = bf.business_folder("eom", str(other))
    card = card_of(url, owner, "another")
    assert card["text"] == ask["ask"] and card["choices"] == ["another", "mistake"] and card["labels"]["another"]
    os.remove(one / "coreforged" / bf.MARK)
    ask = bf.business_folder(KIT)
    assert card_of(url, owner, "mark")["text"] == ask["ask"] and card_of(url, owner, "mark")["choices"] == ["mark", "moved", "mistake"] and card_of(url, owner, "mark")["typed"] is True
    shutil.rmtree(one)
    ask = bf.business_folder(KIT)
    assert ask["kind"] == "moved" and card_of(url, owner, "moved")["text"] == ask["ask"]
    assert card_of(url, owner, "moved")["choices"] == ["moved", "renew", "mistake"] and card_of(url, owner, "moved")["typed"] is True


def test_an_another_question_that_holds_the_mark_offers_moved_as_well(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch, "cards3")
    one, _ = record_one(biz)
    marked = biz / "three"
    (marked / "coreforged").mkdir(parents=True)
    shutil.copy(one / "coreforged" / bf.MARK, marked / "coreforged" / bf.MARK)  # this folder holds the first business's mark: the same folder, moved
    url, owner, _ai = owner_page()
    ask = bf.business_folder("eom", str(marked))
    card = card_of(url, owner, "another")
    assert ask["holds_mark"] is True and card["text"] == ask["ask"] and card["choices"] == ["moved", "another", "mistake"]


def test_a_lapsed_question_is_no_card(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch, "lapse")
    url, owner, _ai = owner_page()
    bf.business_folder(KIT, str(biz / "alpha"))
    assert len(cards(url, owner)) == 1
    now = bf._now()
    monkeypatch.setattr(bf, "_now", lambda: now + 25 * 3600 * 10 ** 9)  # more than 24 hours on (the clock is in nanoseconds)
    assert cards(url, owner) == []


def test_which_is_a_card_with_a_choice_for_each_business_and_the_row_lists_every_business(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch, "which")
    record_one(biz, "one")
    two, _ = record_one_more(biz)
    url, owner, _ai = owner_page()
    asked = bf.business_folder(KIT)
    assert asked["kind"] == "which"  # chat asks which, and the page asks it too: a card with one choice for each business (S19-R2c)
    card = card_of(url, owner, "which")
    assert card["text"] == bf.WHICH_CARD_LEAD.format(product=bf.product_name(KIT)) + asked["ask"] and card["choices"] == [one["id"] for one in bf.businesses()]
    assert len(status(url, owner)["folder"]["businesses"]) == 2


def record_one_more(biz):
    place = biz / "second"
    assert bf.business_folder(KIT, str(place))["kind"] == "another"
    done = bf.settle(KIT, "another", "yes", str(place))
    assert "error" not in done, done
    return place, done["id"]


# --- 3. The test through the page's route (AC-11) ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_an_answer_on_the_page_has_the_same_effect_on_the_record_and_the_folders_as_the_same_answer_in_chat(name, tmp_path, monkeypatch):
    chat_home, chat_biz = world(tmp_path, monkeypatch, "chat")
    chat = SCENARIOS[name](chat_biz)
    assert "error" not in chat["chat"]()
    wanted = snapshot(chat_home, chat_biz)
    assert wanted[0] != "null"  # something was recorded
    page_home, page_biz = world(tmp_path, monkeypatch, "page")
    scene = SCENARIOS[name](page_biz)
    url, owner, _ai = owner_page()
    card = card_of(url, owner, scene["kind"])
    assert scene["choice"] in card["choices"]
    code, said = press(url, owner, card, scene["choice"], scene["typed"])
    assert (code, said["verdict"], said["source"]) == (200, "pass", "page"), said
    assert snapshot(page_home, page_biz) == wanted
    assert [one["id"] for one in cards(url, owner) if one["id"] == card["id"]] == []  # answered: the card goes
    code, again = press(url, owner, card, scene["choice"], scene["typed"])
    assert (code, again["verdict"], again["assumption"]) == (200, "already", g.ALREADY_GIVEN_DRAFT)  # a second press takes nothing
    assert snapshot(page_home, page_biz) == wanted


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_mistake_changes_nothing_and_leaves_the_question_open(name, tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch, "mistake")
    scene = SCENARIOS[name](biz)
    url, owner, _ai = owner_page()
    card = card_of(url, owner, scene["kind"])
    before = snapshot(home, biz)
    code, said = press(url, owner, card, "mistake", scene["typed"])
    assert (code, said["verdict"]) == (200, "not_yet") and said["assumption"]
    assert snapshot(home, biz) == before
    assert [item["id"] for item in cards(url, owner)] == [card["id"]]  # still open: nothing was used up


def test_an_answer_the_question_does_not_offer_and_an_unknown_card_change_nothing(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch, "notoffered")
    scene = scn_first(biz)
    url, owner, _ai = owner_page()
    card = card_of(url, owner, "first")
    before = snapshot(home, biz)
    for answer in ("renew", "moved", "another", "yes", "adopt"):
        code, said = press(url, owner, card, answer, str(biz / "elsewhere"))
        assert (code, said["verdict"]) == (200, "unclear"), (answer, said)
    code, said = press(url, owner, {"id": "0" * 32}, "first")
    assert (code, said["verdict"], said["assumption"]) == (200, "not_yet", g.CARD_CLOSED_DRAFT)
    assert snapshot(home, biz) == before and len(cards(url, owner)) == 1


def test_a_page_that_is_not_the_owners_takes_no_answer_and_changes_nothing(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch, "elsewhere")
    scene = scn_first(biz)
    url, owner, ai = owner_page()
    card = card_of(url, owner, "first")
    before = snapshot(home, biz)
    code, said = press(url, ai, card, "first")  # the route turns a page whose address went to the AI away, or says the answer is for the owner's own page
    assert code == 403 or (code, said.get("verdict"), said.get("elsewhere")) == (200, "not_yet", True), (code, said)
    from coreforged_mcp import cfmcp_welcome_page as page
    code, said = page._gate_answer({"gate": bf.FOLDER_GATE, "answer": "first", "name": card["id"]}, owner_screen=False)  # the route's own check, on a page that isn't the owner's
    assert (code, said["verdict"], said.get("elsewhere")) == (200, "not_yet", True), said
    assert page._page_asks(False) == [] and snapshot(home, biz) == before


def test_the_page_answer_runs_the_same_settle_call_as_chat_counted_as_the_owners_own_yes(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch, "spy")
    scene = scn_first(biz)
    calls = []
    real = bf.settle

    def spy(*args, **kwargs):
        calls.append((args, kwargs))
        return real(*args, **kwargs)

    monkeypatch.setattr(bf, "settle", spy)
    url, owner, _ai = owner_page()
    press(url, owner, card_of(url, owner, "first"), "first")
    assert len(calls) == 1
    args, kwargs = calls[0]
    assert args[0] == bf.MENU and args[1] == "first" and bf._is_yes(args[2]) and os.path.samefile(kwargs.get("folder") or args[3], biz / "alpha")


# --- 4. A typed path goes through the module's place rules ------------------------------------------------------------------------------


def test_a_typed_new_place_goes_through_the_place_rules_whichever_card_takes_it(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch, "places")
    one, _ = record_one(biz)
    one.rename(biz / "moved_here")
    assert bf.business_folder(KIT)["kind"] == "moved"
    url, owner, _ai = owner_page()
    card = card_of(url, owner, "moved")
    before = snapshot(home, biz)
    refused = [str(home), os.path.splitdrive(str(biz))[0] + os.sep, "relative/place", str(biz / "coreforged"), str(biz / "nowhere" / "deeper")]
    for typed in refused:
        code, said = press(url, owner, card, "moved", typed)
        assert (code, said["verdict"]) == (200, "unclear") and said["assumption"], (typed, said)
        assert said["assumption"] == bf.settle(KIT, "moved", "yes", typed)["error"]  # the module's own words, word for word
        assert snapshot(home, biz) == before
    code, said = press(url, owner, card, "moved", "")
    assert (code, said["verdict"]) == (200, "unclear") and snapshot(home, biz) == before  # no place typed: nothing moves
    assert len(cards(url, owner)) == 1


def test_where_takes_a_typed_path_through_the_place_rules_and_the_answer_is_the_next_question(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch, "where")
    url, owner, _ai = owner_page()
    where = status(url, owner)["folder"]["where"]
    before = snapshot(home, biz)
    for typed in (str(home), "relative/place", str(biz / "coreforged")):
        code, said = press(url, owner, where, "where", typed)
        assert (code, said["verdict"]) == (200, "unclear") and said["assumption"] == bf.business_folder(KIT, typed)["error"]
        assert snapshot(home, biz) == before and cards(url, owner) == []
    place = biz / "alpha"
    code, said = press(url, owner, where, "where", str(place))
    assert (code, said["verdict"]) == (200, "not_yet") and said["assumption"] == bf.business_folder(KIT, str(place))["ask"]
    assert snapshot(home, biz)[1] == {} and not place.exists()  # a question, not a folder: nothing is made before the owner's yes
    assert [card["kind"] for card in cards(url, owner)] == ["first"]
    code, said = press(url, owner, card_of(url, owner, "first"), "first")
    assert (code, said["verdict"]) == (200, "pass") and (place / "coreforged" / bf.MARK).is_file()
    assert "where" not in status(url, owner)["folder"]


def test_where_for_an_existing_coreforged_folder_asks_to_adopt(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch, "where2")
    (biz / "has" / "coreforged").mkdir(parents=True)
    url, owner, _ai = owner_page()
    where = status(url, owner)["folder"]["where"]
    code, said = press(url, owner, where, "where", str(biz / "has"))
    assert (code, said["verdict"]) == (200, "not_yet") and [card["kind"] for card in cards(url, owner)] == ["adopt"]


# --- 5. Kept local (AC-14) --------------------------------------------------------------------------------------------------------------


def test_no_path_goes_in_the_owners_log_or_any_file_but_the_record_and_its_notes(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch, "local")
    scene = scn_first(biz)
    url, owner, _ai = owner_page()
    where = status(url, owner)["folder"]["where"]
    press(url, owner, where, "where", str(biz / "wrongplace" / "coreforged"))
    press(url, owner, card_of(url, owner, "first"), "mistake")
    press(url, owner, card_of(url, owner, "first"), "first")
    seen = {}
    for folder, _dirs, names in os.walk(home):
        for name in names:
            path = os.path.join(folder, name)
            text = open(path, encoding="utf-8", errors="replace").read()
            if "alpha" in text or "wrongplace" in text:
                seen[os.path.relpath(path, home).replace("\\", "/")] = text
    assert all(path.startswith(".coreforged/business/") for path in seen), sorted(seen)
    assert os.path.isfile(g.owner_log_path()) and "alpha" not in open(g.owner_log_path(), encoding="utf-8").read()
