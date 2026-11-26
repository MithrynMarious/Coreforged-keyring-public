"""Test helper: what a walk that ran the stage box leaves in the journey, for tests that advance a boxed step."""


def pass_the_box(journey, step="25"):
    """Record a receipt and a pass for ``step`` in the journey's state, as a passing coreforged_stage_box check would.

    The receipt holds the hash of each section of the manual as it is now, so it counts. A step that isn't boxed, and
    a journey that hasn't started, are left as they are."""
    if step not in getattr(journey, "BOXED_STEPS", ()):
        return
    state = journey._read()
    if not state.get("version"):
        return
    kit = journey.stage_box()
    sections = journey._stage_box._current_sections(kit, step) or {"manual": "0" * 64}
    stage = journey._stage_box.load_stage(kit, step)[0]
    entry = state.setdefault("stage_box", {}).setdefault(step, {})
    entry["receipt"] = {"id": "fixture", "at": "2000-01-01T00:00:00.000000Z", "sections": sections,
                        "checklist": getattr(stage, "checklist_sha", ""), "source": {"read": "a test fixture", "folder": None}}
    entry["pass"] = {"at": "2000-01-01T00:00:01.000000Z", "receipt": "fixture", "output_sha256": "0" * 16,
                     "chars": 1, "points": 1}
    journey._write(state)
