"""FF round FF6e, F6: the page's script asks for no ES2022 feature (Object.hasOwn) and sends the typed words on Enter only when no input method is composing."""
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
  input.handlers.keydown({ key: "Enter", isComposing: true });
  const composing = calls.length;
  input.handlers.keydown({ key: "a", isComposing: false });
  const other = calls.length;
  input.handlers.keydown({ key: "Enter", isComposing: false });
  console.log(JSON.stringify({ composing, other, sent: calls.map((one) => one.body) }));
})();
"""


def test_the_script_asks_for_no_es2022_feature_and_keeps_the_same_lookup():
    script = APP.read_text(encoding="utf-8")
    assert "Object.hasOwn(" not in script
    assert script.count("Object.prototype.hasOwnProperty.call(ASK_WORDS, choice)") == 2


@pytest.mark.skipif(shutil.which("node") is None, reason="node isn't installed")
def test_enter_sends_the_box_only_when_no_input_method_is_composing(tmp_path):
    script = APP.read_text(encoding="utf-8")
    words = re.search(r"^[ \t]*const ASK_WORDS = .*?;[ \t]*(?://.*)?$", script, re.M).group(0)
    body = script[script.index("function askCard"):script.index("async function refresh")]
    served = {key: page.WORDS_DRAFT[key] for key in ("ask_yes", "ask_skip", "ask_no", "ask_later", "ask_sending", "ask_type", "ask_send")}
    run = tmp_path / "enter.js"
    run.write_text(STAGE.replace("__WORDS__", json.dumps(served)) + words + "\n" + body + PLAY, encoding="utf-8")
    out = subprocess.run(["node", str(run)], capture_output=True, text=True, env=child_env(), timeout=60)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout.strip().splitlines()[-1])
    assert got["composing"] == 0 and got["other"] == 0, "composing, and a key that is not Enter, send nothing"
    assert got["sent"] == [{"gate": "listed_ask", "answer": "https://example.com", "name": "w1"}]
