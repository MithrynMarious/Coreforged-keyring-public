"""Every module in src/ parses on the oldest Python the package claims (pyproject: requires-python >= 3.10): no f-string
reuses its own quote inside a replacement field, a form only Python 3.12 and later parse (PEP 701). The gateway imports
some modules lazily, so on 3.10 or 3.11 such a module raises SyntaxError only when it is first used, and the tests,
which run on a newer Python, would never see it.

From Python 3.12 the tokenizer splits an f-string into its parts (FSTRING_START, the tokens of its fields, FSTRING_END),
so a string, or a nested f-string, inside an f-string's fields that opens with that f-string's own quote is the form.
On an older Python each module is compiled instead, which fails on the form outright.
"""
import io
import tokenize
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
_PREFIXES = "rRbBfFuUtT"


def _quote(text: str) -> str:
    """The quote a string token opens with: three characters for a triple-quoted string, else one."""
    body = text.lstrip(_PREFIXES)
    return body[:3] if body[:3] in ('"""', "'''") else body[:1]


def _reused_quotes(source: str, name: str) -> list[int]:
    """The lines of ``source`` where a string inside an f-string's replacement field opens with the f-string's quote."""
    if not hasattr(tokenize, "FSTRING_START"):  # before 3.12 the form doesn't parse at all
        try:
            compile(source, name, "exec")
        except SyntaxError as e:
            return [e.lineno or 0]
        return []
    lines, open_quotes = [], []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.FSTRING_END and open_quotes:
            open_quotes.pop()
            continue
        inner = token.type in (tokenize.STRING, tokenize.FSTRING_START)
        if inner and open_quotes and _quote(token.string).startswith(open_quotes[-1]):
            lines.append(token.start[0])
        if token.type == tokenize.FSTRING_START:
            open_quotes.append(_quote(token.string))
    return lines


def test_no_f_string_in_src_reuses_its_own_quote_inside_a_replacement_field():
    found = {}
    for module in sorted(SRC.rglob("*.py")):
        name = module.relative_to(SRC).as_posix()
        lines = _reused_quotes(module.read_bytes().decode("utf-8"), name)
        if lines:
            found[name] = lines
    assert found == {}, found


def test_the_scan_finds_the_form_and_passes_the_other_quote():
    assert _reused_quotes("x = f\"steps: {\", \".join(gates)}.\"\n", "sample") == [1] or not hasattr(
        tokenize, "FSTRING_START")
    assert _reused_quotes("x = f\"steps: {', '.join(gates)}.\"\n", "sample") == []
    assert _reused_quotes("x = f'''{\"a\"}'''\n", "sample") == []
