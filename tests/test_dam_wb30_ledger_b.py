"""wb30: the findings ledger, part B: the owner's confirmed entries change the numbers.

INTENT: code does read no ledger at ingest or in the dashboard, so a confirmed exclusion removes nothing beyond the two setup sources, a confirmed cut-off for test orders
changes no figure, the Overview has no "Since last time" box, and ingest never starts a ledger run; check expects: nothing pinned (the s45 file counts GA4 and Search Console
requests for a home with no ledger, and DAM writes nothing under HOME for it, which still holds); spec says (the plan's sections 3 and 5, and his answers): the confirmed
exclusions join the GA4 filter (host name, referral source, page path) and one read with the filter turned round counts the sessions removed, a confirmed context's cut-off keeps
test orders out of sales and rates where the data has dates and says so where it hasn't, the box at the top of the Overview shows each due recommendation's baseline beside DAM's
own number and never refuses, and ingest starts the ledger's run. Only sealed, latest, open entries count. A test named guard passes before the change too.
"""
import json
import os
import re
from pathlib import Path

import duckdb
import pytest

from test_dam_wb24_pages_first import PAGES, QUERIES, _built, _dash_db, imod, world  # noqa: F401  (imod and world are fixtures)
from test_dam_wb21_honest_numbers import page_data
from test_dam_wb26_ledger import PROPERTY, led, ledger_module  # noqa: F401  (fixtures: the ledger module on a scratch HOME)
from test_s13b_dashboard_backups import home  # noqa: F401  (a scratch HOME)

DB_PROPERTY = "123456789"  # the property the dashboard fixture's database is for
EXCLUSION = {"type": "exclusion", "text": "Visits from localhost and the render bot are not visitors.", "note": "host: localhost; source: polar.sh; path: /render"}
CUTOFF = {"type": "context", "text": "Every purchase through 24 Nov is an owner test.", "note": "test orders through: 2026-11-24"}
DUE = {"type": "recommendation", "text": "Fix the tools page title and description.", "metric": "impressions for /resources/tools",
       "baseline": "556 impressions, 0 clicks", "check_on": "2026-01-01", "note": "today: 9,999 clicks"}
LATER = {"type": "recommendation", "text": "Add a pricing page link.", "metric": "sessions", "baseline": "100 sessions", "check_on": "2099-01-01"}
QUESTION = {"type": "question", "text": "Did the November newsletter send traffic to the tools page?"}
METHOD_WORDS = ("villain", "to prevent", "active headline", "early zero", "viz listener", "greenfield", "narrative phase")


def confirm(led, *entries, property_id=PROPERTY):
    """Propose each entry and confirm it as the owner does, through the ledger's own answer (never a hand-made seal)."""
    written = led.propose_many([{"said_by": "ai", **entry} for entry in entries], property_id=property_id)
    for item in written:
        held = next(entry for entry in led.waiting() if entry["id"] == item["id"])
        assert led.answer(item["id"], "yes", "tty", held["hash"])["applied"] is True
    return [item["id"] for item in written]


def fake_ga4(imod, refuse=None, removed=126, purchases=(), daily=()):
    """A GA4 that records each body and answers by what the body asks: the reversed-filter count, purchases by date, sessions by date, or no rows."""
    bodies = []

    def read(endpoint, body):
        bodies.append(body)
        text = json.dumps(body.get("dimensionFilter") or {})
        if refuse and refuse(text):
            raise imod._with_code(imod.IngestError("GA4 API error (HTTP 400): Field hostName is not compatible with this report"), 400)
        if "orGroup" in text or (not body.get("dimensions") and body.get("metrics") == [{"name": "sessions"}]):
            return {"rows": [{"metricValues": [{"value": str(removed)}]}]}
        if '"eventName"' in text:
            return {"rows": [{"dimensionValues": [{"value": day}], "metricValues": [{"value": str(count)}]} for day, count in purchases]}
        if body.get("dimensions") == [{"name": "date"}]:
            return {"rows": [{"dimensionValues": [{"value": day}], "metricValues": [{"value": str(count)}] + [{"value": value} for value in ("1", "1", "1", "1.0", "0.1", "2", "0.05")]}
                             for day, count in daily]}
        return {"rows": []}

    read.bodies = bodies
    return read


def run_ingest(imod, ga4, tmp_path, monkeypatch):
    monkeypatch.setattr(imod, "_ga4_request", ga4)
    result = imod.ingest(property_id=PROPERTY, days=30, db_path=str(tmp_path / "x.duckdb"))
    assert result["status"] == "ok", result
    return result


def pulls(ga4):
    return [body for body in ga4.bodies if body.get("dimensions")]


def meta_of(tmp_path):
    con = duckdb.connect(str(tmp_path / "x.duckdb"), read_only=True)
    names = [d[0] for d in con.execute("SELECT * FROM _meta").description]
    row = dict(zip(names, con.execute("SELECT * FROM _meta").fetchone()))
    con.close()
    return row


# --- exclusions at ingest ---

def test_a_confirmed_exclusion_reaches_every_ga4_filter(imod, led, tmp_path, monkeypatch):
    confirm(led, EXCLUSION)
    ga4 = fake_ga4(imod)
    run_ingest(imod, ga4, tmp_path, monkeypatch)
    assert len(pulls(ga4)) >= 7
    for body in pulls(ga4):
        text = json.dumps(body["dimensionFilter"])
        assert all(word in text for word in ("hostName", "localhost", "sessionSource", "polar.sh", "tagassistant.google.com", "pagePath", "/render")), text


def test_a_proposed_exclusion_reaches_no_filter(imod, led, tmp_path, monkeypatch):
    led.propose_many([{"said_by": "ai", **EXCLUSION}], property_id=PROPERTY)
    ga4 = fake_ga4(imod)
    run_ingest(imod, ga4, tmp_path, monkeypatch)
    assert not any("localhost" in json.dumps(body.get("dimensionFilter") or {}) or "orGroup" in json.dumps(body.get("dimensionFilter") or {}) for body in ga4.bodies)


def test_an_unsealed_or_tampered_line_changes_no_number(imod, led, tmp_path, monkeypatch):
    confirm(led, EXCLUSION)
    text = open(led.path(), encoding="utf-8").read().replace("localhost", "tampered.example")
    typed = {"schema": 1, "id": "L-0099", "type": "exclusion", "property": PROPERTY, "text": "typed in", "note": "host: typed.example", "status": "open",
             "said_by": "ai", "confirmed_by": "tty", "seq": 1, "at": "2026-11-25T00:00:00+00:00", "run": 1}
    open(led.path(), "w", encoding="utf-8").write(text + json.dumps(typed) + "\n")
    ga4 = fake_ga4(imod)
    run_ingest(imod, ga4, tmp_path, monkeypatch)
    everything = json.dumps([body.get("dimensionFilter") for body in ga4.bodies])
    assert "tampered.example" not in everything and "typed.example" not in everything and "localhost" not in everything and "polar.sh" not in everything


def test_an_ingest_leaves_ledger_jsonl_byte_identical(imod, led, tmp_path, monkeypatch):
    confirm(led, EXCLUSION, CUTOFF)
    led.propose_many([{"said_by": "ai", **QUESTION}], property_id=PROPERTY)
    before = open(led.path(), "rb").read()
    run_ingest(imod, fake_ga4(imod), tmp_path, monkeypatch)
    assert open(led.path(), "rb").read() == before


def test_the_sessions_removed_come_from_one_extra_read_with_the_filter_reversed(imod, led, tmp_path, monkeypatch):
    confirm(led, EXCLUSION)
    ga4 = fake_ga4(imod, removed=126)
    run_ingest(imod, ga4, tmp_path, monkeypatch)
    reversed_reads = [body for body in ga4.bodies if "orGroup" in json.dumps(body.get("dimensionFilter") or {})]
    assert len(reversed_reads) == 1 and "dimensions" not in reversed_reads[0]
    meta = meta_of(tmp_path)
    assert meta["excluded_sessions"] == 126 and json.loads(meta["exclusions"]) == ["L-0001"], meta


def test_guard_with_no_ledger_ingest_makes_no_extra_read_and_writes_nothing_of_its_own(imod, led, tmp_path, monkeypatch):
    ga4 = fake_ga4(imod)
    run_ingest(imod, ga4, tmp_path, monkeypatch)
    assert all(body.get("dimensions") for body in ga4.bodies)
    assert not os.path.exists(led.path()) and not os.path.exists(os.path.join(led._dam_dir(), "ledger_run.json"))
    meta = meta_of(tmp_path)
    assert "excluded_sessions" not in meta and "test_orders_through" not in meta


def test_ga4_refusing_the_host_filter_leaves_it_not_yet_removed_and_keeps_the_rest(imod, led, tmp_path, monkeypatch):
    confirm(led, EXCLUSION)
    ga4 = fake_ga4(imod, refuse=lambda text: "hostName" in text and "orGroup" not in text)
    result = run_ingest(imod, ga4, tmp_path, monkeypatch)
    unapplied = json.loads(meta_of(tmp_path)["exclusions_unapplied"])
    assert set(unapplied) == {"host", "path"} and len(unapplied["host"]) == 7, unapplied
    assert "Not yet removed" in result["note"] and "host name" in result["note"], result["note"]
    kept = [json.dumps(body["dimensionFilter"]) for body in pulls(ga4)]
    assert any("polar.sh" in text and "hostName" not in text for text in kept)  # the source exclusion still applied where the host one wasn't


# --- the test-order cut-off ---

PURCHASES = (("20261122", 3), ("20261124", 2), ("20261125", 4))
DAILY = (("20261123", 100), ("20261125", 50), ("20261126", 50))


def test_the_cutoff_keeps_test_orders_out_of_sales_and_rates_and_says_where_it_cannot(imod, led, world, tmp_path, monkeypatch):
    confirm(led, CUTOFF)
    run_ingest(imod, fake_ga4(imod, purchases=PURCHASES, daily=DAILY), tmp_path, monkeypatch)
    assert str(meta_of(tmp_path)["test_orders_through"])[:10] == "2026-11-24"  # the database holds it as a date
    dash, views, _dam_dir = world
    views.build_views(str(tmp_path / "x.duckdb"))  # a database ingested with no Search Console leaves some views out
    built = dash.build_dashboard(db_path=str(tmp_path / "x.duckdb"))
    assert built["status"] == "ok", built
    html = Path(built["output_path"]).read_text(encoding="utf-8")
    data = page_data(html)
    sales = data["ledger"]["sales"]
    assert (sales["tests"], sales["sales"], sales["sessions_after"], sales["rate"]) == (5, 4, 100, 4.0), sales
    assert any("Purchases on or before 2026-11-24 are the owner's tests: 5 are left out of sales" in note for note in data["notes"]), data["notes"]
    assert any("tabs include those tests" in note for note in data["notes"]), data["notes"]
    assert data["overview"][0]["total_conversions"] == 6 and re.search(r"Key events counted</span>\s*<span class=\"tile-value\">1<", html), html[:200]


# --- the ledger's run ---

def test_ingest_starts_the_ledgers_run_so_the_cap_resets_and_an_unanswered_proposal_lapses(imod, led, tmp_path, monkeypatch):
    five = [{"type": "finding", "text": f"Finding number {n}."} for n in range(5)]
    led.propose_many([{"said_by": "ai", **entry} for entry in five], property_id=PROPERTY)  # run 1
    with pytest.raises(led.LedgerRefused):
        led.propose_many([{"said_by": "ai", "type": "finding", "text": "One too many."}], property_id=PROPERTY)
    assert led.current_run() == 1
    run_ingest(imod, fake_ga4(imod), tmp_path, monkeypatch)  # run 2: the cap resets
    assert led.current_run() == 2
    led.propose_many([{"said_by": "ai", **entry} for entry in five], property_id=PROPERTY)
    run_ingest(imod, fake_ga4(imod), tmp_path, monkeypatch)  # run 3: what was left from run 1 lapses
    assert led.current_run() == 3
    waiting = [entry["id"] for entry in led.waiting()]
    assert waiting == [f"L-{n:04d}" for n in range(6, 11)], waiting
    lapsed = {entry["id"]: entry for entry in led.listing()["entries"]}["L-0001"]
    assert lapsed["status"] == "dropped" and lapsed["confirmed"] is False


# --- the box, and the notes ---

def _set_meta(db, **columns):
    con = duckdb.connect(str(db))
    for name, (kind, value) in columns.items():
        con.execute(f"ALTER TABLE _meta ADD COLUMN {name} {kind}")
        con.execute(f"UPDATE _meta SET {name} = ?", [value])
    con.close()


def _ledgered_page(world, led, *entries, **columns):
    confirm(led, *entries, property_id=DB_PROPERTY)
    db = _dash_db(world, PAGES, QUERIES)
    if columns:
        _set_meta(db, **columns)
    return _built(world, db)


def _box(html):
    start = html.index("Since last time")
    return html[start - 80:html.index("</div>", start)]


def test_the_box_shows_dams_own_number_beside_the_baseline_and_says_not_answered_yet(world, led):
    html, data = _ledgered_page(world, led, DUE, LATER, QUESTION)
    box = _box(html)
    assert html.index("Since last time") < html.index("Is my site growing?")
    assert "Fix the tools page title and description." in box and "Baseline: 556 impressions, 0 clicks." in box
    assert "Today: 556 impressions." in box and "not answered yet" in box, box
    assert "9,999" not in html.split('<script')[0], "the AI's own number must never stand in for DAM's"
    assert "Add a pricing page link." not in box  # not due yet
    assert "Did the November newsletter send traffic to the tools page?" in box and "Open questions" in box


def test_the_box_says_when_dam_cannot_measure_a_metric_and_never_uses_the_ais_words(world, led):
    html, _data = _ledgered_page(world, led, {**DUE, "metric": "how pretty the page is", "note": "today: 9,999 clicks"})
    assert "DAM can't measure this one" in _box(html) and "9,999" not in html.split('<script')[0]


def test_the_box_and_the_notes_carry_none_of_the_methods_words(world, led):
    html, data = _ledgered_page(world, led, DUE, QUESTION, EXCLUSION, CUTOFF, exclusions=("VARCHAR", '["L-0002"]'), excluded_sessions=("INTEGER", 126),
                                exclusions_unapplied=("VARCHAR", '{"path": ["landing_pages", "events"]}'))
    shown = (_box(html) + " ".join(data["notes"])).lower()
    assert not [word for word in METHOD_WORDS if word in shown], shown


def test_the_notes_say_what_the_owners_entries_left_out_and_what_is_not_yet_removed(world, led):
    _html, data = _ledgered_page(world, led, EXCLUSION, {"type": "exclusion", "text": "Old fact with no rule DAM can apply."}, CUTOFF,
                                 exclusions=("VARCHAR", '["L-0001"]'), excluded_sessions=("INTEGER", 126), exclusions_unapplied=("VARCHAR", '{"path": ["landing_pages", "events"]}'))
    notes = " ".join(data["notes"])
    assert "Visits from localhost and the render bot are not visitors." in notes and "126 sessions" in notes, notes
    assert "Not yet removed: page path exclusions" in notes and "landing_pages and events" in notes, notes
    assert "gives no rule DAM can apply" in notes and "Every purchase through 24 Nov is an owner test." in notes, notes


def test_the_step_25b_tabs_are_still_in_the_built_dashboard(world, led):
    html, _data = _ledgered_page(world, led, DUE, QUESTION)
    assert all(f'data-tab="{tab}"' in html for tab in ("overview", "channels", "devices", "geo"))


def test_guard_with_no_ledger_the_dashboard_has_no_box_and_no_ledger_notes(world, led):
    db = _dash_db(world, PAGES, QUERIES)
    html, data = _built(world, db)
    assert "Since last time" not in html and not data.get("ledger")


def test_an_ingest_that_fails_before_its_data_is_written_does_not_start_a_run(imod, led, tmp_path, monkeypatch):
    led.propose_many([{"said_by": "ai", "type": "finding", "text": "A finding."}], property_id=PROPERTY)
    def refused(endpoint, body):
        raise imod.AuthError("GA4 auth failed (HTTP 403).")
    monkeypatch.setattr(imod, "_ga4_request", refused)
    assert imod.ingest(property_id=PROPERTY, days=30, db_path=str(tmp_path / "x.duckdb"))["status"] == "error"
    assert led.current_run() == 1 and not os.path.exists(os.path.join(led._dam_dir(), "ledger_run.json"))
    run_ingest(imod, fake_ga4(imod), tmp_path, monkeypatch)
    assert led.current_run() == 2
