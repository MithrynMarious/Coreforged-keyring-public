"""WP04 round C2d7a, item 2: a menu card that moves up is held too (CipherWard's C2d6 note 3).

When the card above it goes, the next card slides up into its place without insertBefore running. Its buttons are held then too, so a fast
second click can't land on the card that slid up. A card that didn't move isn't held again, since the page polls every second. The test runs
the served page's own renderAsks, cardPlace and hold from app.js under node, with a stand-in list, and is skipped where node isn't installed.
"""
from __future__ import annotations

import json
import pathlib
import shutil
import subprocess

import pytest

from coreforged_mcp import cfmcp_welcome_page as wp
from checkout_fixtures import child_env

APP = pathlib.Path(wp.__file__).resolve().parent / "templates" / "welcome_page" / "app.js"

STAGE = r"""
const ASK_HOLD_MS = 1500;
const timers = [];
function setTimeout(fn) { timers.push(fn); return timers.length; }
function clearTimeout() {}
function isObject(value) { return value !== null && typeof value === "object" && !Array.isArray(value); }
class Node {
  constructor() { this.children = []; this.parent = null; this.dataset = {}; this.disabled = false; this.hidden = false; this.buttons = []; }
  get offsetTop() { return this.parent ? this.parent.children.indexOf(this) * 40 : 0; }
  insertBefore(node, ref) {
    if (node.parent) node.remove();
    const at = ref ? this.children.indexOf(ref) : -1;
    node.parent = this;
    if (at < 0) this.children.push(node); else this.children.splice(at, 0, node);
    return node;
  }
  remove() { if (this.parent) { this.parent.children.splice(this.parent.children.indexOf(this), 1); this.parent = null; } }
  querySelectorAll() { return this.buttons; }
  querySelector() { return this.text; }
}
const askList = new Node();
const asks = new Node();
const shownAsks = new Map();
function askCard(card) {
  const item = new Node();
  item.text = new Node();
  item.text.textContent = card.text;
  item.buttons = card.choices.map(() => new Node());
  return item;
}
"""

PLAY = r"""
const spend = { id: "s1", gate: "spend", text: "Run it?", choices: ["yes", "skip"] };
const removal = { id: "r1", gate: "removal", text: "Remove the key?", choices: ["no", "yes"] };
const held = (id) => shownAsks.get(id).buttons.map((button) => button.disabled);
renderAsks([spend, removal]);
const atFirst = held("r1");
timers.splice(0).forEach((fn) => fn());
const settled = held("r1");
renderAsks([removal]);
const slidUp = held("r1");
timers.splice(0).forEach((fn) => fn());
renderAsks([removal]);
const polledAgain = held("r1");
console.log(JSON.stringify({ atFirst, settled, slidUp, polledAgain }));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node isn't installed")
def test_a_card_that_slides_up_is_held_and_one_that_stays_put_is_not(tmp_path):
    script = APP.read_text(encoding="utf-8")
    body = script[script.index("function renderAsks"):script.index("function askCard")]
    run = tmp_path / "play.js"
    run.write_text(STAGE + body + PLAY, encoding="utf-8")
    out = subprocess.run(["node", str(run)], capture_output=True, text=True, env=child_env(), timeout=60)
    assert out.returncode == 0, out.stderr
    seen = json.loads(out.stdout.strip().splitlines()[-1])
    assert seen["atFirst"] == [True, True] and seen["settled"] == [False, False]
    assert seen["slidUp"] == [True, True]  # the spend card went and the removal card slid up into its place: held
    assert seen["polledAgain"] == [False, False]  # the next poll moved nothing: not held again
