"""A fixture kit whose questions take free text: the stand-in for what EOM's three free-word asks become in a later EOM round. Installed in a test's scratch home as a product
the gateway knows (eom), it declares two questions whose way expects "text", and one step that expects a yes."""
import os

from coreforged_mcp.cfmcp_gate import Check, Gate, validate_gates

JOURNEY_PATH = os.path.join(os.path.expanduser("~"), ".coreforged", "text-asks-journey.json")
QUESTIONS = {
    "brand_card": Gate(step="brand_card", question=True, owner="eom", document="discovery", paths={"default": Check(
        buyer_does="In your own words, what is your Brand Card? Say what you stand for and who you serve.", sources=("page", "tty"), expects=("text",), stakes="pacing")}),
    "how_found": Gate(step="how_found", question=True, owner="eom", document="discovery", paths={"default": Check(
        buyer_does="In your own words, how do people find you today?", sources=("page", "tty"), expects=("text",), stakes="pacing")}),
}
GATES = {"sign_off": Gate(step="sign_off", paths={"default": Check(
    buyer_does="Is the Brand Card right? Type yes or no.", sources=("page", "tty"), expects=("yes",), stakes="pacing")})}
validate_gates(QUESTIONS)
validate_gates(GATES)
