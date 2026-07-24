"""Safe evaluator for joint constraints across contract-space terms.

Constraints are boolean expressions over term names, e.g.::

    not (payment_terms_days >= 60) or early_pay_discount_pct <= 1.5

Only boolean logic, comparisons, names, and numeric literals are allowed —
the expression is walked as an AST, never eval'd.
"""
from __future__ import annotations

import ast
from decimal import Decimal
from typing import Mapping


class ConstraintError(ValueError):
    """Raised for a malformed or unsafe constraint expression."""


_ALLOWED_NODES = (
    ast.Expression, ast.BoolOp, ast.UnaryOp, ast.Compare,
    ast.Name, ast.Load, ast.Constant,
    ast.And, ast.Or, ast.Not,
    ast.Gt, ast.GtE, ast.Lt, ast.LtE, ast.Eq, ast.NotEq,
)


def evaluate(expr: str, values: Mapping[str, Decimal]) -> bool:
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise ConstraintError(f"invalid constraint syntax: {expr!r}") from exc
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODES):
            raise ConstraintError(
                f"disallowed construct {type(node).__name__} in constraint {expr!r}")
    return bool(_eval(tree.body, values))


def _eval(node: ast.AST, values: Mapping[str, Decimal]):
    if isinstance(node, ast.BoolOp):
        results = (_eval(v, values) for v in node.values)
        return all(results) if isinstance(node.op, ast.And) else any(results)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return not _eval(node.operand, values)
    if isinstance(node, ast.Compare):
        left = _eval(node.left, values)
        for op, comparator in zip(node.ops, node.comparators):
            right = _eval(comparator, values)
            if not _compare(op, left, right):
                return False
            left = right
        return True
    if isinstance(node, ast.Name):
        try:
            return values[node.id]
        except KeyError as exc:
            raise ConstraintError(f"unknown term {node.id!r} in constraint") from exc
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool):
            return node.value
        if isinstance(node.value, (int, float)):
            return Decimal(str(node.value))
        raise ConstraintError(f"disallowed literal {node.value!r}")
    raise ConstraintError(f"disallowed construct {type(node).__name__}")


def _compare(op: ast.cmpop, left, right) -> bool:
    if isinstance(op, ast.Gt):
        return left > right
    if isinstance(op, ast.GtE):
        return left >= right
    if isinstance(op, ast.Lt):
        return left < right
    if isinstance(op, ast.LtE):
        return left <= right
    if isinstance(op, ast.Eq):
        return left == right
    if isinstance(op, ast.NotEq):
        return left != right
    raise ConstraintError(f"disallowed comparison {type(op).__name__}")
