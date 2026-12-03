"""FF round FF6f, N2: Enter sends the typed words only when no input method is composing, Safari's last Enter of a composition included (it reports
isComposing false and keyCode 229)."""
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
  const words = askCard({ id: "w1", gate: "listed_ask", text: "Which address?", choices: [], words: true });
  const input = words.children[1].children[0];
  input.value = "https://example.com";
  input.handlers.keydown({ key: "Enter", isComposing: false, keyCode: 229 });
  const safari = calls.length;
  input.handlers.keydown({ key: "Enter", isComposing: true, keyCode: 13 });
  const composing = calls.length;
  input.handlers.keydown({ key: "Enter", isComposing: false, keyCode: 13 });
  console.log(JSON.stringify({ safari, composing, sent: calls.map((one) => one.body) }));
})();
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node isn't installed")
def test_enter_ending_a_composition_in_safari_sends_nothing_and_a_plain_enter_sends(tmp_path):
    script = APP.read_text(encoding="utf-8")
    words = re.search(r"^[ \t]*const ASK_WORDS = .*?;[ \t]*(?://.*)?$", script, re.M).group(0)
    body = script[script.index("function askCard"):script.index("async function refresh")]
    served = {key: page.WORDS_DRAFT[key] for key in ("ask_yes", "ask_skip", "ask_no", "ask_later", "ask_sending", "ask_type", "ask_send")}
    run = tmp_path / "enter.js"
    run.write_text(STAGE.replace("__WORDS__", json.dumps(served)) + words + "\n" + body + PLAY, encoding="utf-8")
    out = subprocess.run(["node", str(run)], capture_output=True, text=True, env=child_env(), timeout=60)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout.strip().splitlines()[-1])
    assert got["safari"] == 0 and got["composing"] == 0
    assert got["sent"] == [{"gate": "listed_ask", "answer": "https://example.com", "name": "w1"}]
