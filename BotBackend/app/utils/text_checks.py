"""Small text classifiers shared by chat and NEXUS."""

import ast
import operator
import re

_CALCULATION_RE = re.compile(
    r"^(?:what(?:'s| is)|calculate|compute|how much is|solve)?\s*[\d\s.,()]+"
    r"(?:(?:[-+*/x×÷^%=]|plus|minus|times|multiplied by|divided by|percent of|% of)\s*[\d\s.,()]*)+[?.=\s]*$",
    re.IGNORECASE,
)


def is_plain_calculation(text: str) -> bool:
    """True for sums such as "what is 12 times 12"."""
    return len(text) <= 120 and bool(_CALCULATION_RE.match(text.strip()))


_CALC_WORDS = (
    (r"^(?:what(?:'s| is)|calculate|compute|how much is|solve)\b", ""),
    (r"percent of|% of", "/100*"),
    (r"multiplied by|times|[x×]", "*"),
    (r"divided by|÷", "/"),
    (r"plus", "+"),
    (r"minus", "-"),
    (r"\^", "**"),
    (r"(?<=\d),(?=\d{2,3}\b)", ""),
    (r"[=?\s]+$|\.\s*$", ""),
)
_CALC_OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.Pow: operator.pow, ast.USub: operator.neg, ast.UAdd: operator.pos,
}


def _calc(node: ast.AST) -> float:
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return node.value
    if isinstance(node, ast.UnaryOp) and type(node.op) in _CALC_OPS:
        return _CALC_OPS[type(node.op)](_calc(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in _CALC_OPS:
        left, right = _calc(node.left), _calc(node.right)
        if isinstance(node.op, ast.Pow) and (abs(right) > 64 or abs(left) > 10**6):
            raise ValueError("too large")
        return _CALC_OPS[type(node.op)](left, right)
    raise ValueError("not a plain sum")


def solve_calculation(text: str) -> str | None:
    """Answer a plain sum exactly and at once, or None when it is not one ("12 * 12" -> "144")."""
    # "2026-12-18" is a date and "98765-43210" a phone number, not a subtraction.
    if not is_plain_calculation(text) or re.fullmatch(r"\s*\d+(?:(?:[-/]\d+){2,}|-\d{4,})\s*", text):
        return None
    expr = text.strip().lower()
    for pattern, replacement in _CALC_WORDS:
        expr = re.sub(pattern, replacement, expr)
    try:
        value = _calc(ast.parse(expr.strip(), mode="eval").body)
    except ZeroDivisionError:
        return "Zero se divide nahi ho sakta (division by zero)."
    except (ValueError, SyntaxError, OverflowError, TypeError):
        return None
    if isinstance(value, complex):
        return None
    if isinstance(value, float):
        value = int(value) if value.is_integer() and abs(value) < 1e15 else float(f"{value:.12g}")
    return f"{expr.strip().replace('**', '^').replace('*', ' × ')} = {value:,}"
