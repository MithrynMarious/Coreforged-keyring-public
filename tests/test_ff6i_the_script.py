"""FF round FF6i: the page's script draws a free-text card as a box of several lines and a send button. Enter in it makes a new line and never sends; the button sends the words as
typed, trimmed; the words go in through textContent and value only."""
import json
import re
import shutil
import subprocess

import pytest

from checkout_fixtures import child_env
from coreforged_mcp import cfmcp_welcome_page as page
from test_ff6d_the_script import APP, STAGE

PLAY = r"""
(async () => {
  const card = { id: "t1", gate: "listed_ask", text: "In your own words, what is your Brand Card?", choices: [], words: true, multiline: true };
  const item = askCard(card);
  const row = item.children[1];
  const box = row.children[0];
  const out = { parts: row.children.map((one) => one.tag + ":" + (one.type || "")), rows: box.rows, max: box.maxLength, handlers: Object.keys(box.handlers) };
  box.value = "  Line one\nLine two <b>not markup</b>  \n\n";
  await row.children[1].handlers.click();
  const single = askCard({ id: "w1", gate: "listed_ask", text: "Your address?", choices: [], words: true });
  out.single = single.children[1].children.map((one) => one.tag + ":" + (one.type || ""));
  out.singleHandlers = Object.keys(single.children[1].children[0].handlers);
  out.posted = calls.map((one) => one.body);
  console.log(JSON.stringify(out));
  process.exit(0);
})();
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node isn't installed")
def test_a_free_text_card_is_a_box_of_several_lines_that_enter_never_sends(tmp_path):
    script = APP.read_text(encoding="utf-8")
    words = re.search(r"^[ \t]*const ASK_WORDS = .*?;[ \t]*(?://.*)?$", script, re.M).group(0)
    body = script[script.index("function askCard"):script.index("async function refresh")]
    served = {key: page.WORDS_DRAFT[key] for key in ("ask_yes", "ask_skip", "ask_no", "ask_later", "ask_sending", "ask_type", "ask_send")}
    run = tmp_path / "text.js"
    run.write_text(STAGE.replace("__WORDS__", json.dumps(served)) + words + "\n" + body + PLAY, encoding="utf-8")
    out = subprocess.run(["node", str(run)], capture_output=True, text=True, env=child_env(), timeout=60)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout.strip().splitlines()[-1])
    assert got["parts"] == ["textarea:", "button:button"] and got["rows"] == 5 and got["max"] == 600 and got["handlers"] == []
    assert got["single"] == ["input:text", "button:button"] and got["singleHandlers"] == ["keydown"], "the one-line box still sends on Enter"
    assert got["posted"] == [{"gate": "listed_ask", "answer": "Line one\nLine two <b>not markup</b>", "name": "t1"}]
    assert "innerHTML" not in body
