"""FF round FF6f: the page's own renderAsks draws the status's `answers` in the Your answers list and its `asks` in the Waiting list, and keeps them apart.

renderAsks, cardPlace, hold and askCard run under node on stand-in elements, as the script serves them: a call with only the cards uses the defaults (the asks' own
section, list and map), a call that names a section, a list and a map draws there, and a card the status no longer has goes from its own list only.
"""
import json
import shutil
import subprocess

import pytest

from checkout_fixtures import child_env
from coreforged_mcp import cfmcp_welcome_page as page
from test_ff6d_the_script import APP

STAGE = r"""
const WORDS = __WORDS__;
const calls = [];
async function post(path, body, ok) { calls.push({ path, body }); return { verdict: "pass", assumption: "Taken." }; }
function isObject(x) { return x !== null && typeof x === "object" && !Array.isArray(x); }
const ASK_HOLD_MS = 1500;
class El {
  constructor(tag) { this.tag = tag; this.children = []; this.handlers = {}; this.dataset = {}; this.attrs = {}; this.textContent = ""; this.className = ""; this.disabled = false;
                     this.hidden = false; this.value = ""; this.offsetTop = 0; this.parent = null; }
  setAttribute(name, value) { this.attrs[name] = value; }
  append(...nodes) { for (const node of nodes) { node.parent = this; this.children.push(node); } }
  insertBefore(node, ref) { node.remove(); const at = ref ? this.children.indexOf(ref) : -1; this.children.splice(at < 0 ? this.children.length : at, 0, node); node.parent = this; }
  remove() { if (this.parent) { const at = this.parent.children.indexOf(this); if (at >= 0) this.parent.children.splice(at, 1); this.parent = null; } }
  addEventListener(name, fn) { this.handlers[name] = fn; }
  querySelector(selector) { return selector === ".ask-text" ? this.children[0] : null; }
  querySelectorAll(selector) { return selector === "button" ? this.children[1].children.filter((one) => one.tag === "button") : []; }
}
const document = { createElement: (tag) => new El(tag) };
const asks = new El("section"), askList = new El("ul"), shownAsks = new Map();
const answers = new El("section"), answerList = new El("ul"), shownAnswers = new Map();
"""

PLAY = r"""
const card = (id, gate, text, choices, extra) => Object.assign({ id, gate, text, choices }, extra || {});
const texts = (list) => list.children.map((one) => one.children[0].textContent);
(async () => {
  const out = {};
  renderAsks([card("s1", "spend", "Run it?", ["yes", "skip"])]);
  renderAsks([card("a1", "answered", "Who set it up?\nAlready answered: Me.", ["Me", "A helper"], { product: "digital-analytics" }),
              card("a2", "answered", "Your address?\nAlready answered: a.", [], { product: "digital-analytics", words: true })], answers, answerList, shownAnswers);
  out.asks = texts(askList);
  out.answers = texts(answerList);
  out.hidden = [asks.hidden, answers.hidden];
  out.buttons = answerList.children[0].children[1].children.map((one) => one.textContent);
  out.box = answerList.children[1].children[1].children.map((one) => one.tag);
  await answerList.children[0].children[1].children[1].handlers.click();
  out.posted = calls.map((one) => one.body);
  renderAsks([card("a2", "answered", "Your address?\nAlready answered: b.", [], { product: "digital-analytics", words: true })], answers, answerList, shownAnswers);
  out.afterChange = texts(answerList);
  out.asksKept = texts(askList);
  renderAsks(undefined, answers, answerList, shownAnswers);
  out.afterNone = [answerList.children.length, answers.hidden, askList.children.length, asks.hidden];
  console.log(JSON.stringify(out));
  process.exit(0);
})();
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node isn't installed")
def test_the_page_draws_answers_in_their_own_list_and_asks_in_theirs(tmp_path):
    script = APP.read_text(encoding="utf-8")
    body = script[script.index("function renderAsks"):script.index("async function refresh")]
    words = script[script.index("  const ASK_WORDS = "):].split("\n", 1)[0]
    served = {key: page.WORDS_DRAFT[key] for key in ("ask_yes", "ask_skip", "ask_no", "ask_later", "ask_sending", "ask_type", "ask_send")}
    run = tmp_path / "render.js"
    run.write_text(STAGE.replace("__WORDS__", json.dumps(served)) + words + "\n" + body + PLAY, encoding="utf-8")
    out = subprocess.run(["node", str(run)], capture_output=True, text=True, env=child_env(), timeout=60)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout.strip().splitlines()[-1])
    assert got["asks"] == ["Run it?"] and got["answers"] == ["Who set it up?\nAlready answered: Me.", "Your address?\nAlready answered: a."]
    assert got["hidden"] == [False, False] and got["buttons"] == ["Me", "A helper"] and got["box"] == ["input", "button"]
    assert got["posted"] == [{"gate": "answered", "answer": "A helper", "name": "a1", "product": "digital-analytics"}]
    assert got["afterChange"] == ["Your address?\nAlready answered: b."], "a card the status no longer has goes, and the one that stays has its words brought up to date"
    assert got["asksKept"] == ["Run it?"], "the waiting list is not touched by the answers"
    assert got["afterNone"] == [0, True, 1, False]
