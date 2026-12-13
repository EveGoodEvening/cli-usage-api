"""Static guard: providers, demo and services emit catalog messages, never prose."""

import ast
import re
from pathlib import Path

import pytest

from cli_usage_api.i18n.catalog import CATALOG

SRC = Path(__file__).resolve().parent.parent / "src" / "cli_usage_api"
CJK = re.compile(r"[　-〿一-鿿＀-￯]")
NO_CJK = sorted(
    path for folder in ("providers", "core", "http_api") for path in (SRC / folder).glob("*.py")
) + [
    SRC / name
    for name in ("demo.py", "scheduler.py", "polling.py", "observations.py", "api.py", "domain.py")
]
PRODUCERS = sorted([*SRC.joinpath("providers").glob("*.py"), SRC / "demo.py"])


def tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def is_prose(node: ast.AST) -> bool:
    """A str constant, f-string, or str concatenation/format."""
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str)
    if isinstance(node, ast.JoinedStr):
        return True
    if isinstance(node, ast.BinOp):
        return is_prose(node.left) or is_prose(node.right)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        return node.func.attr in {"join", "format"} and is_prose(node.func.value)
    return False


@pytest.mark.parametrize("path", NO_CJK, ids=lambda path: path.name)
def test_no_cjk_string_literals(path):
    for node in ast.walk(tree(path)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            assert not CJK.search(node.value), f"{path.name}:{node.lineno}"


@pytest.mark.parametrize("path", PRODUCERS, ids=lambda path: path.name)
def test_metric_label_and_detail_are_never_prose(path):
    for node in ast.walk(tree(path)):
        if not (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "Metric"):
            continue
        label = node.args[1] if len(node.args) > 1 else None
        values = [label, *(kw.value for kw in node.keywords if kw.arg in {"label", "detail"})]
        for value in values:
            assert value is None or not is_prose(value), f"{path.name}:{node.lineno}"


def test_literal_message_keys_exist_and_raw_is_never_literal():
    for path in sorted(SRC.rglob("*.py")):
        for node in ast.walk(tree(path)):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            first = node.args[0] if node.args else None
            literal = isinstance(first, ast.Constant) and isinstance(first.value, str)
            if name in {"msg", "t"} and literal:
                assert first.value in CATALOG, f"{path.name}:{node.lineno} {first.value}"
            if name == "raw" and path.parent.name != "tests":
                assert first is not None and not is_prose(first), f"{path.name}:{node.lineno}"
