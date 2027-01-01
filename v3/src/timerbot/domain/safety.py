"""Static safety checker for Python files pulled by ``/restart_pull``.

Ported from the legacy ``v3/check_safety_code.py``: it parses the file and
reports syntax errors and obviously undefined names before code is deployed.
"""
from __future__ import annotations

import ast
import builtins

_IMPLICIT_NAMES = {"dp", "context", "update"}


class UndefinedNameVisitor(ast.NodeVisitor):
    """Collects names that are loaded but never defined in any enclosing scope."""

    def __init__(self) -> None:
        self.scopes: list[set[str]] = [set(dir(builtins)) | _IMPLICIT_NAMES]
        self.imported_names: set[str] = set()
        self.errors: list[tuple[str, int]] = []
        self.in_annotation = False
        # ``from module import *`` binds an unknown set of names (the legacy
        # ``v3/modul/*.py`` files all do ``from config import *``), so the
        # name check cannot be trusted for that file. Syntax errors still apply.
        self.star_import = False

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            name = alias.asname if alias.asname else alias.name
            self.scopes[-1].add(name.split(".")[0])
            self.imported_names.add(name.split(".")[0])

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for alias in node.names:
            if alias.name == "*":
                self.star_import = True
                continue
            name = alias.asname if alias.asname else alias.name
            self.scopes[-1].add(name)
            self.imported_names.add(name)

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self.scopes[-1].add(node.name)
        for decorator in node.decorator_list:
            self.visit(decorator)
        all_args = list(node.args.args) + list(node.args.posonlyargs) + list(node.args.kwonlyargs)
        if node.args.vararg:
            all_args.append(node.args.vararg)
        if node.args.kwarg:
            all_args.append(node.args.kwarg)
        for arg in all_args:
            if arg.annotation:
                self.in_annotation = True
                self.visit(arg.annotation)
                self.in_annotation = False
        if node.returns:
            self.in_annotation = True
            self.visit(node.returns)
            self.in_annotation = False
        self.scopes.append({arg.arg for arg in all_args})
        for stmt in node.body:
            self.visit(stmt)
        self.scopes.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_function(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.scopes[-1].add(node.name)
        for decorator in node.decorator_list:
            self.visit(decorator)
        for base in node.bases:
            self.visit(base)
        self.scopes.append(set())
        for stmt in node.body:
            self.visit(stmt)
        self.scopes.pop()

    def visit_Try(self, node: ast.Try) -> None:
        for stmt in node.body:
            self.visit(stmt)
        for handler in node.handlers:
            self.visit(handler)
        for stmt in node.orelse:
            self.visit(stmt)
        for stmt in node.finalbody:
            self.visit(stmt)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        self.scopes.append(set())
        if node.name:
            self.scopes[-1].add(node.name)
        if node.type:
            self.visit(node.type)
        for stmt in node.body:
            self.visit(stmt)
        self.scopes.pop()

    def visit_Name(self, node: ast.Name) -> None:
        if self.in_annotation:
            return
        if isinstance(node.ctx, ast.Store):
            self.scopes[-1].add(node.id)
        elif isinstance(node.ctx, ast.Load):
            if not any(node.id in scope for scope in reversed(self.scopes)):
                self.errors.append((node.id, node.lineno))

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if node.annotation:
            self.in_annotation = True
            self.visit(node.annotation)
            self.in_annotation = False
        if node.value:
            self.visit(node.value)
        if isinstance(node.target, ast.Name):
            self.scopes[-1].add(node.target.id)
        else:
            self.visit(node.target)

    def visit_arg(self, node: ast.arg) -> None:
        if node.annotation:
            self.in_annotation = True
            self.visit(node.annotation)
            self.in_annotation = False

    def visit_ListComp(self, node: ast.ListComp) -> None:
        self._handle_comprehension(node)

    def visit_SetComp(self, node: ast.SetComp) -> None:
        self._handle_comprehension(node)

    def visit_DictComp(self, node: ast.DictComp) -> None:
        self._handle_comprehension(node)

    def visit_GeneratorExp(self, node: ast.GeneratorExp) -> None:
        self._handle_comprehension(node)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        self.scopes.append(set())
        for arg in node.args.args + node.args.posonlyargs + node.args.kwonlyargs:
            self.scopes[-1].add(arg.arg)
        if node.args.vararg:
            self.scopes[-1].add(node.args.vararg.arg)
        if node.args.kwarg:
            self.scopes[-1].add(node.args.kwarg.arg)
        self.visit(node.body)
        self.scopes.pop()

    def _handle_comprehension(
        self, node: ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp
    ) -> None:
        self.scopes.append(set())
        for generator in node.generators:
            self.visit(generator.iter)
            self._visit_assignment_target(generator.target)
            for condition in generator.ifs:
                self.visit(condition)
        if isinstance(node, ast.DictComp):
            self.visit(node.key)
            self.visit(node.value)
        else:
            self.visit(node.elt)
        self.scopes.pop()

    def _visit_assignment_target(self, target: ast.expr) -> None:
        if isinstance(target, ast.Name):
            self.scopes[-1].add(target.id)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for element in target.elts:
                self._visit_assignment_target(element)
        else:
            self.visit(target)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        self.visit(node.value)


def get_context_lines(lines: list[str], lineno: int, context: int = 2) -> str:
    """Return surrounding source lines for an error report."""
    start = max(0, lineno - 1 - context)
    end = min(len(lines), lineno + context)
    return "\n".join(f"{i + 1}: {lines[i]}" for i in range(start, end))


def check_code_safety(code_content: str, filename: str) -> tuple[bool, str]:
    """Return ``(is_safe, message)`` for a Python source file."""
    lines = code_content.splitlines()
    try:
        tree = ast.parse(code_content, filename)
    except SyntaxError as exc:
        context = get_context_lines(lines, exc.lineno or 0)
        return False, f"\n*SyntaxError di baris {exc.lineno}*\n\n{context}\n*Error:* {exc}"
    visitor = UndefinedNameVisitor()
    visitor.visit(tree)
    # A star import binds names the AST cannot see; reporting them as undefined
    # blocked /restart_pull on every legacy ``from config import *`` module.
    if visitor.star_import:
        return True, "Code is safe (star import: undefined-name check skipped)"
    if visitor.errors:
        undefined_name, lineno = visitor.errors[0]
        context = get_context_lines(lines, lineno)
        return (
            False,
            f"\n*NameError di baris {lineno}*\n\n{context}\n"
            f"*Error:* name '{undefined_name}' is not defined",
        )
    return True, "Code is safe"
