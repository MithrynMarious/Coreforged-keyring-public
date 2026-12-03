"""FF round FF6d: the page's script draws the new cards and posts what the gate takes. The served ASK_WORDS line and askCard body run under node on stand-in
elements (no browser): a free-text card is a text box and a send button whose words go in through textContent and value only; a button is labelled with the
kit's own words only when ASK_WORDS has them for its own, so a choice named "constructor" shows as itself; a confirm for all posts the product it is for.
"""
import json
import pathlib
import re
import shutil
import subprocess

import pytest

from checkout_fixtures import child_env
from coreforged_mcp import cfmcp_welcome_page as page

APP = pathlib.Path(page.__file__).resolve().parent / "templates" / "welcome_page" / "app.js"

STAGE = r"""
const WORDS = __WORDS__;
const calls = [];
async function post(path, body, ok) { calls.push({ path, body }); return { verdict: "pass", assumption: "Taken." }; }
class El {
  constructor(tag) { this.tag = tag; this.children = []; this.handlers = {}; this.dataset = {}; this.attrs = {}; this.textContent = ""; this.className = ""; this.disabled = false; this.value = ""; }
  setAttribute(name, value) { this.attrs[name] = value; }
  append(...nodes) { this.children.push(...nodes); }
  addEventListener(name, fn) { this.handlers[name] = fn; }
}
const document = { createElement: (tag) => new El(tag) };
"""

PLAY = r"""
const labels = (card) => askCard(card).children[1].children.map((one) => one.textContent);
(async () => {
  const out = {};
  const words = askCard({ id: "w1", gate: "listed_ask", text: "<img src=x onerror=alert(1)> & more", choices: [], words: true });
  const row = words.children[1];
  out.text = words.children[0].textContent;
  out.parts = row.children.map((one) => one.tag + ":" + one.type);
  out.send = row.children[1].textContent;
  out.aria = row.children[0].attrs["aria-label"];
  await row.children[1].handlers.click();
  out.afterBlank = calls.length;
  row.children[0].value = "  https://example.com/<b>x</b>  ";
  await row.children[1].handlers.click();
  out.typed = calls.map((one) => one.body);
  out.answered = words.dataset.answered;
  out.constructor_listed = labels({ id: "c1", gate: "listed_ask", text: "Which?", choices: ["constructor", "toString", "yes"] });
  out.constructor_other = labels({ id: "c2", gate: "kit_card", text: "Seal it?", choices: ["constructor", "hasOwnProperty", "yes"] });
  calls.length = 0;
  const reopen = askCard({ id: "r1", gate: "reopened", product: "paid-media", text: "Did you do these?", choices: ["yes", "no"] });
  await reopen.children[1].children[0].handlers.click();
  const plain = askCard({ id: "s1", gate: "spend", text: "Run it?", choices: ["yes", "skip"] });
  await plain.children[1].children[1].handlers.click();
  out.posted = calls.map((one) => one.body);
  console.log(JSON.stringify(out));
})();
"""


def _run(tmp_path):
    script = APP.read_text(encoding="utf-8")
    words = re.search(r"^[ \t]*const ASK_WORDS = .*?;[ \t]*(?://.*)?$", script, re.M).group(0)
    body = script[script.index("function askCard"):script.index("async function refresh")]
    served = {key: page.WORDS_DRAFT[key] for key in ("ask_yes", "ask_skip", "ask_no", "ask_later", "ask_sending", "ask_type", "ask_send")}
    run = tmp_path / "draw.js"
    run.write_text(STAGE.replace("__WORDS__", json.dumps(served)) + words + "\n" + body + PLAY, encoding="utf-8")
    out = subprocess.run(["node", str(run)], capture_output=True, text=True, env=child_env(), timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1]), body


@pytest.mark.skipif(shutil.which("node") is None, reason="node isn't installed")
def test_a_free_text_card_is_a_box_and_a_send_button_and_its_words_never_become_markup(tmp_path):
    out, body = _run(tmp_path)
    assert out["text"] == "<img src=x onerror=alert(1)> & more", "the card's words are set as text"
    assert out["parts"] == ["input:text", "button:button"] and out["send"] == page.WORDS_DRAFT["ask_send"] and out["aria"] == page.WORDS_DRAFT["ask_type"]
    assert out["afterBlank"] == 0, "nothing typed sends nothing"
    assert out["typed"] == [{"gate": "listed_ask", "answer": "https://example.com/<b>x</b>", "name": "w1"}] and out["answered"] == "1"
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write", body), "the card draws through textContent and value only"


@pytest.mark.skipif(shutil.which("node") is None, reason="node isn't installed")
def test_a_button_is_labelled_only_by_a_word_ask_words_has_for_its_own(tmp_path):
    out, _body = _run(tmp_path)
    assert out["constructor_listed"] == ["constructor", "toString", page.WORDS_DRAFT["ask_yes"]]
    assert out["constructor_other"] == [page.WORDS_DRAFT["ask_yes"]], "a card that is not a listed ask draws only the four words"


@pytest.mark.skipif(shutil.which("node") is None, reason="node isn't installed")
def test_a_confirm_for_all_posts_its_product_and_no_other_card_does(tmp_path):
    out, _body = _run(tmp_path)
    assert out["posted"] == [{"gate": "reopened", "answer": "yes", "name": "r1", "product": "paid-media"},
                             {"gate": "spend", "answer": "skip", "name": "s1"}]
