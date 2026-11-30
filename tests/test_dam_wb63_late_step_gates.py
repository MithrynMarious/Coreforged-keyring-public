"""wb63: the operations and SEO steps wait on the gates their own guide pages give, the completion steps come last and count them, and step
32 passes on the baseline DAM saved in its own folder.

INTENT: code does chain steps 29 to 32 behind completion step 28 (33 behind 32, 34 behind 33, 35 behind 34), so one open step such as 17B held
back every operations and SEO step, and lets a session write step 32's baseline into a folder it can't reach; check expects: no merged test
pins the chain itself, only step 31's reopen case (it seeds step 28 alone) and the counts of DAM's tools (18); spec says: 10-operations.md
S-29 to S-31 and 11-seo.md S-32 to S-35 give each step's gate, his word that "the completion steps (27, 28) come last and count them", and a
DAM tool that saves the baseline itself (Sofer's pick, not yet ruled).

Every test runs under a scratch folder and a journey file of its own. Nothing contacts the network.
"""
import ast
import json

import pytest

from dam_fixtures import load_journey, load_server

GUIDE_GATES = {  # each late step, and the steps its guide page names as its gate
    "29": ["17", "24"],  # 10-operations.md S-29: "Gate: S-17 (events validated), S-24 (convertable traffic built)"
    "30": ["17", "22"],  # S-30: "Gate: S-17 (events validated), S-22 (funnels built)"
    "31": ["11", "17"],  # S-31: "Gate: S-11 (container audited), S-17 (events validated)"
    "32": ["10"],        # 11-seo.md S-32: "Gate: S-10 (connectivity validated)"
    "33": ["5"],         # S-33: "Gate: S-05 (credentials created)"
    "34": ["33"],        # S-34: "Gate: S-33 (GSC verified + credentials connected)"
    "35": ["34"],        # S-35: "Gate: S-34 (initial reports generated)"
}


@pytest.fixture
def jmod(tmp_path, monkeypatch):
    mod = load_journey("_wb63_journey")
    monkeypatch.setattr(mod, "_DAM_DIR", str(tmp_path))
    monkeypatch.setattr(mod, "JOURNEY_PATH", str(tmp_path / "journey.json"))
    return mod


def _mark(jmod, *done):
    state = jmod._read()
    for step in done:
        state["steps"][step] = {"status": "done", "completed_at": "t"}
    jmod._write(state)


def _started(jmod, *done):
    """A journey with its discovery done and ``done`` recorded as done directly. Step 12, the tag gate, is done too, since no later step
    advances while it waits."""
    jmod.discover("ga4", "gtm", "none", "no")
    _mark(jmod, "12", *done)


def _baseline(pages=3, issues=2):
    return {"captured_at": "2026-01-01T00:00:00Z", "domain": "example.com", "total_pages": pages,
            "pages": [{"url": f"/page-{n}", "title": {"content": "A title", "length": 7}} for n in range(pages)],
            "issues": [{"severity": "high", "type": "missing_description", "pages": ["/page-0"]} for _ in range(issues)]}


def _unmet(refusal):
    """The steps a refusal says the step depends on: "Step 29 depends on incomplete steps: ['17', '24']"."""
    assert "depends on incomplete steps" in refusal.get("error", ""), refusal
    return ast.literal_eval(refusal["error"].split("incomplete steps: ", 1)[1])


# --- each late step waits on the gate its own guide page gives ---

@pytest.mark.parametrize("step", sorted(GUIDE_GATES))
def test_each_late_step_waits_on_the_gate_its_guide_page_gives(jmod, step):
    assert jmod.STEP_DEPENDS[step] == GUIDE_GATES[step]
    assert "28" not in jmod.STEP_DEPENDS[step]


def test_the_late_steps_refuse_for_their_own_gate_alone(jmod):
    _started(jmod)
    assert _unmet(jmod.advance("29")) == ["17", "24"]
    assert _unmet(jmod.advance("30")) == ["17", "22"]
    assert _unmet(jmod.advance("31", proof="https://example.com/scan-output")) == ["11", "17"]
    assert _unmet(jmod.advance("35")) == ["34"]


def test_a_late_step_passes_once_its_own_gate_is_done_with_17B_and_the_completion_steps_open(jmod):
    _started(jmod, "17", "24", "22")
    for step in ("29", "30", "34", "35"):  # 34 waits on 33, which is off the paths offered, so it holds nothing
        assert jmod.advance(step)["status"] == "done", step
    steps = jmod._read()["steps"]
    assert "17B" not in steps and "27" not in steps and "28" not in steps


def test_step_31_waits_on_the_container_audit_and_the_event_check_alone(jmod):
    _started(jmod, "11", "17")
    refused = jmod.advance("31", proof="https://example.com/scan-output")
    assert "depends on incomplete" not in refused.get("error", ""), refused


# --- the completion steps come last and count them ---

def test_the_completion_steps_come_last_and_every_step_follows_what_it_waits_on(jmod):
    order = [s for phase in jmod.PHASES for s in phase["steps"]]
    assert jmod.PHASES[-1]["id"] == "validation" and order[-3:] == ["27", "27B", "28"]
    for step, deps in jmod.STEP_DEPENDS.items():
        assert all(order.index(dep) < order.index(step) for dep in deps), (step, deps)


def test_step_27_counts_the_late_steps_and_28_follows_it(jmod):
    _started(jmod, "26")
    assert _unmet(jmod.advance("27")) == ["29", "30", "31", "32", "34", "35"]  # 33 is off the paths offered: it holds nothing
    assert _unmet(jmod.advance("28")) == ["27"]
    _mark(jmod, "29", "30", "31", "32", "34", "35")
    assert jmod.advance("27")["status"] == "done"
    assert jmod.advance("28")["status"] == "done"


# --- step 32 passes on the baseline DAM holds ---

def test_step_32_records_the_saved_baseline_with_17B_and_28_open(jmod):
    _started(jmod, "10")
    refused = jmod.advance("32", proof="I saved it in DAM's folder")  # the AI's word is not the baseline
    assert "dam_save_seo_baseline" in refused["hint"] and "28" not in refused["error"], refused
    assert "32" not in jmod._read()["steps"]
    saved = jmod.save_seo_baseline(_baseline(3, 2))
    assert (saved["status"], saved["pages"], saved["issues"], saved["replaced"]) == ("saved", 3, 2, False)
    done = jmod.advance("32")
    assert done["status"] == "done" and (done["baseline"]["pages"], done["baseline"]["issues"]) == (3, 2)
    assert done["baseline"]["file"] == "seo_baseline.json"
    steps = jmod._read()["steps"]
    assert steps["32"]["baseline"] == done["baseline"] and "17B" not in steps and "28" not in steps


def test_step_32_still_waits_on_connectivity(jmod):
    _started(jmod)
    jmod.save_seo_baseline(_baseline())
    assert _unmet(jmod.advance("32")) == ["10"]


def test_step_32_reads_a_baseline_put_in_the_folder_by_hand_and_refuses_one_it_cannot_use(jmod, tmp_path):
    _started(jmod, "10")
    path = tmp_path / "seo_baseline.json"
    for text, why in (("{not json", "isn't readable JSON"), (json.dumps({"pages": []}), "needs"), (json.dumps([1, 2]), "one JSON object")):
        path.write_text(text, encoding="utf-8")
        refused = jmod.advance("32")
        assert why in refused.get("error", ""), refused
        assert "32" not in jmod._read()["steps"]
    path.write_bytes(b" " * (jmod.SEO_BASELINE_MAX_BYTES + 1))
    assert "over" in jmod.advance("32")["error"]
    path.write_text("garbage", encoding="utf-8")  # a file that can't be a baseline never blocks the first save
    assert jmod.save_seo_baseline(_baseline(2, 0))["status"] == "saved"
    assert jmod.advance("32")["baseline"]["pages"] == 2


# --- the save: checked as JSON, size-capped, and the "before" snapshot kept ---

@pytest.mark.parametrize("given, said", [
    ("{not json", "isn't JSON"),
    ('{"pages": []}', "pages"),
    ("[1, 2, 3]", "one JSON object"),
    ('{"pages": [{"title": "no address"}]}', "url"),
    ('{"pages": [{"url": "/a"}], "issues": "none"}', "issues"),
    ({"pages": [{"url": "/a"}], "issues": [float("nan")]}, "can't be written"),
])
def test_a_baseline_that_is_not_one_it_can_use_is_refused_and_nothing_is_written(jmod, tmp_path, given, said):
    refused = jmod.save_seo_baseline(given)
    assert said in refused.get("error", ""), refused
    assert not (tmp_path / "seo_baseline.json").exists() and not list(tmp_path.glob(".seo_baseline.*"))


def test_a_refusal_never_repeats_what_it_was_given(jmod):
    refused = jmod.save_seo_baseline('{"pages": [{"url": "/secret-path-xyz"}], "issues": "oops-text-abc"}')
    assert "secret-path-xyz" not in json.dumps(refused) and "oops-text-abc" not in json.dumps(refused)


def test_a_baseline_over_the_size_cap_is_refused_as_text_and_as_an_object(jmod, tmp_path):
    big = {"pages": [{"url": "/p", "note": "x" * (jmod.SEO_BASELINE_MAX_BYTES + 10)}]}
    assert "over" in jmod.save_seo_baseline(big)["error"]
    assert "over" in jmod.save_seo_baseline(json.dumps(big))["error"]
    assert not (tmp_path / "seo_baseline.json").exists()
    assert jmod.save_seo_baseline({"pages": [{"url": "/p", "note": "x" * (jmod.SEO_BASELINE_MAX_BYTES - 200)}]})["status"] == "saved"


def test_a_saved_baseline_is_kept_unless_the_call_says_replace(jmod, tmp_path):
    path = tmp_path / "seo_baseline.json"
    assert jmod.save_seo_baseline(_baseline(2, 0))["status"] == "saved"
    kept = jmod.save_seo_baseline(_baseline(5, 1))
    assert "error" in kept and kept["saved"]["pages"] == 2 and "replace=true" in kept["hint"]
    assert len(json.loads(path.read_text(encoding="utf-8"))["pages"]) == 2
    done = jmod.save_seo_baseline(_baseline(5, 1), replace=True)
    assert done["status"] == "saved" and done["replaced"] is True
    assert len(json.loads(path.read_text(encoding="utf-8"))["pages"]) == 5
    assert len(json.loads((tmp_path / "seo_baseline.previous.json").read_text(encoding="utf-8"))["pages"]) == 2
    assert not list(tmp_path.glob(".seo_baseline.*"))


# --- the tool ---

@pytest.fixture
def smod(tmp_path, monkeypatch):
    mod = load_server("_wb63_server")
    monkeypatch.setattr(mod.journey, "_DAM_DIR", str(tmp_path))
    monkeypatch.setattr(mod.journey, "JOURNEY_PATH", str(tmp_path / "journey.json"))
    return mod


def test_the_save_tool_is_registered_and_saves_in_dams_folder_without_naming_it(smod, tmp_path):
    tool = {t.name: t for t in smod.mcp._tool_manager.list_tools()}["dam_save_seo_baseline"]
    assert set(tool.parameters["properties"]) == {"baseline", "replace"} and tool.parameters["required"] == ["baseline"]
    said = tool.fn(baseline=json.dumps(_baseline(2, 1)))
    assert said["status"] == "saved" and said["pages"] == 2 and str(tmp_path) not in json.dumps(said)
    assert json.loads((tmp_path / "seo_baseline.json").read_text(encoding="utf-8"))["pages"][0]["url"] == "/page-0"
