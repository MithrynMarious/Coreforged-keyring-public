"""WP04 round C2a: the menu page is the owner's own screen only where the gateway opened it. A way that spends, publishes, sends, deletes or
uses a key (or declares nothing) takes a page answer only while the cookie in force came from a visit by an address the gateway launched in
the buyer's browser and no reply ever held. An address that went to the AI never makes such a page: the answer is refused with one plain
line and recorded nowhere. A way marked pacing is unchanged. A question that lets the AI act for the owner can't be marked pacing."""
from __future__ import annotations

import pytest

from coreforged_mcp import cfmcp_gate as g
from coreforged_mcp import cfmcp_welcome_page as page
from coreforged_mcp.cfmcp_gate import Check, ExactOnly, Gate, GateError, validate_gates
from test_release154_menu_guard import PAGE_PATH, send, spend

CONSEQUENTIAL = ({}, {"stakes": "unmarked"}, {"stakes": "consequential", "verb": "spends"}, {"stakes": "consequential", "verb": "deletes"})
IDS = ["declares nothing", "unmarked", "spends", "deletes"]
REFUSED = {"verdict": "not_yet", "assumption": page.ANSWERED_ELSEWHERE_DRAFT, "source": None, "elsewhere": True}


@pytest.fixture(autouse=True)
def _no_browser_and_no_page_left_running(monkeypatch, tmp_path):
    monkeypatch.setenv("COREFORGED_NO_BROWSER", "1")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    yield
    page.stop_page("the test ended")


def step_gate(**way):
    return Gate(step="s1", paths={"default": Check(buyer_does="Did you click Connect in the popup?", sources=("elicit", "page", "tty"), **way)})


def served(monkeypatch, tmp_path, **way):
    """The page serves this gate, its answer kept in a journey file of the test's own."""
    gate, journey_path = step_gate(**way), str(tmp_path / "j.json")
    monkeypatch.setattr(page, "_gate_owner", lambda name, plugin=None: (gate, journey_path))
    return gate, journey_path


def ai_session():
    """A page whose address went to the AI: the reply's address, spent by whoever holds it."""
    url = page.open_page(open_browser=False)["url"]
    live = page._page
    _, cookie = spend(url)
    assert live.owner_screen() is False
    return url, live, cookie


def owner_session(live):
    """A page the gateway opened itself: a launch's own address, which no reply held, spent by the owner's browser."""
    _, cookie = spend(live.launch_address())
    assert live.owner_screen() is True
    return cookie


def answer(url, cookie, gate, text="yes", **extra):
    return send(url, "POST", PAGE_PATH + "/gate", cookie=cookie, body={"gate": gate.step, "product": "stand-in", "answer": text, **extra})


def recorded(journey_path):
    return bool(g.read_journey(journey_path).get("gate_verdicts"))


@pytest.mark.parametrize("way", CONSEQUENTIAL, ids=IDS)
def test_a_page_whose_address_went_to_the_ai_takes_no_answer_to_a_consequential_or_unmarked_way(monkeypatch, tmp_path, way):
    gate, journey_path = served(monkeypatch, tmp_path, **way)
    url, live, cookie = ai_session()
    reply = answer(url, cookie, gate)
    assert reply.status == 200 and reply.json == REFUSED
    assert not recorded(journey_path)


@pytest.mark.parametrize("way", CONSEQUENTIAL, ids=IDS)
def test_a_page_the_gateway_opened_itself_takes_it(monkeypatch, tmp_path, way):
    gate, journey_path = served(monkeypatch, tmp_path, **way)
    url, live, _ = ai_session()
    cookie = owner_session(live)
    reply = answer(url, cookie, gate)
    assert reply.status == 200 and reply.json["verdict"] == "pass" and reply.json["source"] == "page"
    assert recorded(journey_path)


@pytest.mark.parametrize("session", ["the ai's", "the owner's"])
def test_a_way_marked_pacing_is_unchanged_on_both(monkeypatch, tmp_path, session):
    gate, journey_path = served(monkeypatch, tmp_path, stakes="pacing")
    url, live, cookie = ai_session()
    reply = answer(url, cookie if session == "the ai's" else owner_session(live), gate)
    assert reply.json["verdict"] == "pass" and reply.json["source"] == "page" and recorded(journey_path)


def test_a_page_nobody_has_spent_an_address_of_is_not_the_owners_screen():
    page.open_page(open_browser=False)
    assert page._page.owner_screen() is False


def test_the_address_the_reply_gave_the_ai_dies_when_the_owners_browser_arrives_by_the_launch_s_own(monkeypatch, tmp_path):
    gate, journey_path = served(monkeypatch, tmp_path)
    url = page.open_page(open_browser=False)["url"]
    live = page._page
    live.launch_address()  # the first launch is the page's own address, which the reply carries
    cookie = owner_session(live)
    assert send(url).status == 403, "the AI's copy is spent with no cookie given"
    assert live.owner_screen() is True, "and it can't take the page back"
    assert answer(url, cookie, gate).json["verdict"] == "pass"


def test_nothing_in_the_request_makes_a_page_the_owners_screen(monkeypatch, tmp_path):
    gate, journey_path = served(monkeypatch, tmp_path)
    url, live, cookie = ai_session()
    reply = answer(url, cookie, gate, owner_screen=True, trusted=True, source="elicit")
    assert reply.json == REFUSED and not recorded(journey_path)


def test_the_route_is_told_the_pages_own_word_and_never_assumes_one():
    with pytest.raises(TypeError):
        page._gate_answer({"gate": "s1", "answer": "yes"})


# --- a question that lets the AI act for the owner is never marked pacing ---

CONSENT = (("yes", ExactOnly("You may use my browser")), ("no", "I'll do them myself"))


def consent_question(**way):
    return {"browser": Gate(step="browser", question=True, owner="digital-analytics", choices=CONSENT,
                            paths={"default": Check(buyer_does="May I use your browser?", sources=("elicit", "page", "tty"),
                                                    expects=("choice",), **way)})}


def test_validate_gates_refuses_a_consent_question_marked_pacing():
    with pytest.raises(GateError, match="act for the owner"):
        validate_gates(consent_question(stakes="pacing"))
    validate_gates(consent_question(stakes="consequential", verb="uses a key"))
    validate_gates(consent_question())  # declares nothing: unmarked, so the chat never answers it


def test_a_question_with_no_consenting_choice_may_still_be_marked_pacing():
    plain = Gate(step="q", question=True, owner="digital-analytics", choices=(("a", "One"), ("b", "Two")),
                 paths={"default": Check(buyer_does="Which?", sources=("elicit", "page", "tty"), expects=("choice",), stakes="pacing")})
    validate_gates({"q": plain})
