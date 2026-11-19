"""WP04 round C2c addendum: the side door refuses the tracker's own requests, and nothing else on the key.

Another product may use the same key. What the spend limit holds is what the tracker would send with it: that secret, that method, a path ending in
that endpoint, whatever the call calls its service. Any other use of the key, by another product or another route, goes on under the KeyRing's own
grants. A call that says nothing of what it sends can't be told from the tracker's and is held with it.
"""
import pytest

from coreforged_mcp import cfmcp_gate as g
from test_up265_s06_remove import MANIFEST, PERMISSIONS, STORE, _build, _held, _ledger, home, ring, served  # noqa: F401  (the KeyRing fixtures)

SITE, PLAN = "/clients/one/website", "a" * 64
KEY = "shared-key"  # one key, bound to OpenAI's host, that the tracker and another product both hold a grant for
TRACKER = {"secret_name": KEY, "method": "POST", "endpoint": "/responses"}


class Reply:
    status = 200

    def read(self):
        return b'{"ok": true}'

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture(autouse=True)
def _nothing_held():
    g.clear_spend_gates()
    g.clear_spend_grants()
    yield
    g.clear_spend_gates()
    g.clear_spend_grants()


@pytest.fixture
def shared(ring):
    """The test ring with one more key, bound to api.openai.com and granted to the caller, as a key two products would share."""
    _build(ring, store={**STORE, KEY: "UP265-C2C-SHARED-VALUE-0006"},
           manifest={"secrets": {**MANIFEST["secrets"], KEY: {"service": "openai", "description": "shared", "hosts": ["api.openai.com"]}}},
           permissions={**PERMISSIONS, "tester": ["alpha", KEY]})
    return ring


@pytest.fixture
def network(served, monkeypatch):
    """The KeyRing's own send, stood in: it keeps what would have gone out."""
    sent = []

    def send(req, timeout=30):
        sent.append((req.get_method(), req.full_url))
        return Reply()

    monkeypatch.setattr(served, "safe_urlopen", send)
    return sent


def call(served, **more):
    arguments = {"service": "openai", "secret_name": KEY, "method": "POST", "endpoint": "/responses", **more}
    return served.keyring_authenticated_request(**arguments)


def test_the_trackers_own_request_on_a_held_key_is_refused_however_it_is_spelled(served, shared, network):
    g.spend_gate_requests("eom", [TRACKER])
    for spelling in ("/responses", "responses", "/v1/responses", "/Responses/", "/responses?x=1", "//responses", "/./responses",
                     "/a/../responses", "/%72esponses", "\\responses", "v1/models/../responses"):
        assert g.SPEND_SIDE_DOOR_DRAFT in str(call(served, endpoint=spelling)), spelling
    for service in ("github", "custom", "no-such-service"):
        assert g.SPEND_SIDE_DOOR_DRAFT in str(call(served, service=service)), service
    assert g.SPEND_SIDE_DOOR_DRAFT in str(call(served, method="post"))
    assert network == [], "nothing went out"


def test_another_products_approved_use_of_the_same_key_goes_through(served, shared, network):
    g.spend_gate_requests("eom", [TRACKER])
    other = call(served, method="GET", endpoint="models")  # another product's read with the same key
    assert (other["status"], other["data"]) == (200, {"ok": True}) and g.SPEND_SIDE_DOOR_DRAFT not in str(other)
    assert network == [("GET", "https://api.openai.com/v1/models")]
    again = call(served, method="POST", endpoint="/chat/completions")  # the same method, another path
    assert again["status"] == 200 and network[-1] == ("POST", "https://api.openai.com/v1/chat/completions")
    assert call(served, method="GET", endpoint="/responses")["status"] == 200, "the tracker's path, but a read"


def test_the_trackers_own_request_goes_through_inside_an_approved_run(served, shared, network):
    g.spend_gate_requests("eom", [TRACKER])
    with g.spend_run(g.grant_spend(SITE, PLAN, 1.0)):
        reply = call(served)
    assert reply["status"] == 200 and network == [("POST", "https://api.openai.com/v1/responses")]


def test_a_call_that_says_nothing_of_what_it_sends_is_held_with_the_trackers():
    g.spend_gate_requests("eom", [TRACKER])
    assert g.spend_guard(KEY) == g.SPEND_SIDE_DOOR_DRAFT and g.spend_guard(KEY, "POST") == g.SPEND_SIDE_DOOR_DRAFT
    assert g.spend_guard(KEY, "GET", "models") is None and g.spend_guard("another-key", "POST", "/responses") is None


def test_a_key_held_whole_is_still_held_for_every_use(served, shared, network):
    g.spend_gate_secrets("eom", [KEY])
    assert g.SPEND_SIDE_DOOR_DRAFT in str(call(served, method="GET", endpoint="models")) and network == []


def test_a_model_in_the_endpoint_matches_one_segment():
    g.spend_gate_requests("gem", [{"secret_name": "k", "method": "POST", "endpoint": "/models/{model}:generate"}])
    assert g.spend_guard("k", "POST", "v1beta/models/gemini-3:generate") == g.SPEND_SIDE_DOOR_DRAFT
    assert g.spend_guard("k", "POST", "v1beta/models/gemini-3:embed") is None and g.spend_guard("k", "GET", "models/x:generate") is None


def test_shapes_that_are_not_shapes_hold_nothing():
    g.spend_gate_requests("eom", [None, {}, {"secret_name": "k"}, {"secret_name": "", "method": "POST", "endpoint": "/r"},
                                  {"secret_name": "k", "method": 7, "endpoint": "/r"}])
    assert g.spend_guard("k", "POST", "/r") is None
