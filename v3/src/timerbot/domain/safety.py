"""Static safety checker for Python files pulled by ``/restart_pull``.

Ported from the legacy ``v3/check_safety_code.py``: it parses the file and
reports syntax errors and obviously undefined names before code is deployed.

Undefined names are resolved with :mod:`symtable` (the compiler's own scope
analysis) instead of a hand-rolled AST walk: that gets forward references,
``__file__`` / ``__name__``, comprehensions, closures and class scopes right
while still flagging names that would raise ``NameError`` at import time.
"""
from __future__ import annotations

import ast
import builtins
import symtable
from typing import Any

#: Names the legacy bot injected into module globals before running handlers.
_IMPLICIT_NAMES = frozenset({"dp", "context", "update"})

#: Module-level attributes Python sets before executing a module.
_DUNDER_NAMES = frozenset(
    {
        "__file__", "__name__", "__doc__", "__package__", "__spec__", "__loader__",
        "__builtins__", "__annotations__", "__cached__", "__path__", "__class__",
        "__qualname__", "__module__",
    }
)

_SAFE_GLOBALS = frozenset(dir(builtins)) | _IMPLICIT_NAMES | _DUNDER_NAMES


def has_star_import(code_content: str) -> bool:
    """True when the module does ``from x import *``.

    A star import binds names static analysis cannot see (the legacy
    ``v3/modul/*.py`` files all do ``from config import *``), so undefined-name
    reporting is skipped for such files. Syntax errors are still reported.
    """
    try:
        tree = ast.parse(code_content)
    except SyntaxError:
        return False
    return any(
        isinstance(node, ast.ImportFrom)
        and any(alias.name == "*" for alias in node.names)
        for node in ast.walk(tree)
    )


def _name_lines(code_content: str) -> dict[str, int]:
    """First source line where each name is loaded (for error reporting)."""
    lines: dict[str, int] = {}
    try:
        tree = ast.parse(code_content)
    except SyntaxError:
        return lines
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            lines.setdefault(node.id, node.lineno)
    return lines


def _module_bindings(table: Any) -> set[str]:
    """Names bound at module level (assignment, import, def/class, global decl)."""
    bound: set[str] = set()
    for symbol in table.get_symbols():
        if (
            symbol.is_assigned()
            or symbol.is_imported()
            or symbol.is_namespace()
            or symbol.is_declared_global()
        ):
            bound.add(symbol.get_name())
    return bound


def find_undefined_names(code_content: str) -> list[tuple[str, int | None]]:
    """Return ``[(name, lineno), ...]`` for names loaded but never bound."""
    table = symtable.symtable(code_content, "<string>", "exec")
    bound = _module_bindings(table)
    lines = _name_lines(code_content)
    errors: list[tuple[str, int | None]] = []
    seen: set[str] = set()

    def check(table: Any) -> None:
        for symbol in table.get_symbols():
            name = symbol.get_name()
            if not symbol.is_referenced() or name in seen:
                continue
            if (
                symbol.is_assigned()
                or symbol.is_imported()
                or symbol.is_parameter()
                or symbol.is_namespace()
                or symbol.is_local()
                or symbol.is_free()
                or symbol.is_declared_global()
            ):
                continue
            if name in _SAFE_GLOBALS or name in bound:
                continue
            seen.add(name)
            errors.append((name, lines.get(name)))
        for child in table.get_children():
            check(child)

    check(table)
    return errors


def get_context_lines(lines: list[str], lineno: int, context: int = 2) -> str:
    """Return surrounding source lines for an error report."""
    start = max(0, lineno - 1 - context)
    end = min(len(lines), lineno + context)
    return "\n".join(f"{i + 1}: {lines[i]}" for i in range(start, end))


def check_code_safety(code_content: str, filename: str) -> tuple[bool, str]:
    """Return ``(is_safe, message)`` for a Python source file."""
    lines = code_content.splitlines()
    try:
        ast.parse(code_content, filename)
    except SyntaxError as exc:
        context = get_context_lines(lines, exc.lineno or 0)
        return False, f"\n*SyntaxError di baris {exc.lineno}*\n\n{context}\n*Error:* {exc}"
    if has_star_import(code_content):
        return True, "Code is safe (star import: undefined-name check skipped)"
    errors = find_undefined_names(code_content)
    if errors:
        undefined_name, lineno = errors[0]
        lineno = lineno or 1
        context = get_context_lines(lines, lineno)
        return (
            False,
            f"\n*NameError di baris {lineno}*\n\n{context}\n"
            f"*Error:* name '{undefined_name}' is not defined",
        )
    return True, "Code is safe"
