"""Walk B, DAM round 2 #26: step 10's Cloud read never passed, though dam_verify_setup passed with the same key.

INTENT: code does: runs a gate's KeyRing read in a bare thread (cfmcp_site_scan._within, cfmcp_gate._read_within), so the
read runs as no principal and the KeyRing refuses it; check expects: (none until now; round 3e's fake door ignores the
principal); spec says: cfmcp_principal, where the KeyRing serves a product's principal inside that product's tool calls,
and a task the call starts keeps it, as asyncio.to_thread does on the in-app path.

Each read below runs the real thread code. A fake door stands in for the KeyRing, served by the rule cfkr_server._caller
keeps in a gateway that manages principals: a product's principal is served, and a call with none is refused. It keeps no
key, and nothing reaches Google or any network.
"""
import asyncio

from coreforged_mcp import cfmcp_gate, cfmcp_principal, cfmcp_site_scan

GOOGLE_SETUP_UNANSWERED = True  # conftest: step 10's real read is the subject here, not round 3e's fake that calls nothing
CONVERSIONS_UNANSWERED = True  # and step 17's real key_events, not round 4b's fake

PRODUCT = "digital-analytics"
PROPERTY = "123456789"


class Door:
    """DAM's KeyRing door, as the KeyRing answers it: Google's 200 for a product's principal, a refusal for none."""

    SERVICE_GA4 = "ga4"

    def __init__(self):
        self.ran_as = []

    def validate_property_id(self, value):
        return value

    def request(self, service, method, endpoint, **kwargs):
        who = cfmcp_principal.principal.get()
        self.ran_as.append(who)
        if not isinstance(who, str):
            return {"ok": False, "status": None, "problem": "keyring", "error": "no principal"}
        return {"ok": True, "status": 200, "data": {"rows": []}}


class StepTenRead:
    """Step 10's read, as journey._property_access_read makes it."""

    def __init__(self, door):
        self.door = door

    def passes(self, state):
        reached = cfmcp_site_scan.property_access(PROPERTY, self.door)
        return "pass" if reached is True else ("fails_on:no_access" if reached is False else "not_yet")


def test_the_thread_runs_as_the_call_runs():
    with cfmcp_principal.running_as(PRODUCT, "dam_gate_check"):
        assert cfmcp_site_scan._within(5.0, cfmcp_principal.principal.get) == PRODUCT


def test_the_thread_gains_no_principal_where_the_call_has_none():
    assert cfmcp_principal.principal.get() is cfmcp_principal.UNSET
    assert cfmcp_site_scan._within(5.0, cfmcp_principal.principal.get) is cfmcp_principal.UNSET


def test_step_10s_read_reaches_the_property_as_the_product():
    door = Door()
    with cfmcp_principal.running_as(PRODUCT, "dam_journey_advance"):
        assert cfmcp_site_scan.property_access(PROPERTY, door) is True
    assert door.ran_as == [PRODUCT]


def test_step_10s_read_outside_a_call_is_still_refused():
    door = Door()
    assert cfmcp_site_scan.property_access(PROPERTY, door) is None
    assert door.ran_as == [cfmcp_principal.UNSET]


def test_step_17s_key_events_come_back_as_a_count():
    with cfmcp_principal.running_as(PRODUCT, "dam_journey_advance"):
        assert cfmcp_site_scan.key_events(PROPERTY, Door()) == 0


def test_the_terminal_gate_read_keeps_the_principal():
    with cfmcp_principal.running_as(PRODUCT, "dam_gate_check"):
        assert cfmcp_gate._read_within(StepTenRead(Door()), {}) == "pass"


def test_the_in_app_gate_read_keeps_the_principal():
    async def advance():
        with cfmcp_principal.running_as(PRODUCT, "dam_journey_advance"):
            return await cfmcp_gate._read_off_loop(StepTenRead(Door()), {})

    assert asyncio.run(advance()) == "pass"
