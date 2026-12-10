"""AST-aware Python refactoring transformation engine."""

import ast
import copy
import difflib
from typing import Any, Dict, List, Optional, Set, Tuple, Union

from backend.analyzer import CONFIG, normalize_function_ast
from backend.core.config import AVAILABLE_REFACTORING_OPERATIONS, VALID_OPERATION_IDS
from backend.core.exceptions import InvalidOperationError, InvalidSourceCodeError
from backend.schemas.responses import (
    ModificationDetail,
    RefactorResponse,
    SkippedOperation,
)
from backend.services.ast_analyzer import (
    find_unused_imports,
    find_unused_variables_in_function,
    is_pure_expression,
    validate_language_and_size,
)
from backend.services.code_validator import validate_python_code
from backend.services.metrics import compute_code_metrics

FunctionNode = Union[ast.FunctionDef, ast.AsyncFunctionDef]
DEFAULT_OPERATION_ORDER: List[str] = [op["id"] for op in AVAILABLE_REFACTORING_OPERATIONS]


def _block_always_terminates(stmts: List[ast.stmt]) -> bool:
    """Return True if control flow cannot fall through the end of stmts."""
    if not stmts:
        return False
    last = stmts[-1]
    if isinstance(last, (ast.Return, ast.Raise)):
        return True
    if isinstance(last, ast.If) and last.orelse:
        return _block_always_terminates(last.body) and _block_always_terminates(last.orelse)
    return False


def _is_boolean_typed_expr(node: ast.AST) -> bool:
    """Return True if an expression already evaluates strictly to a bool."""
    if isinstance(node, (ast.Compare, ast.BoolOp)):
        if isinstance(node, ast.Compare):
            return True
        # BoolOp (and/or) returns one of its operands in Python unless operands are bools!
        return all(_is_boolean_typed_expr(v) for v in node.values)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return True
    if isinstance(node, ast.Constant) and isinstance(node.value, bool):
        return True
    return False


def _make_bool_return_expr(cond: ast.expr, negate: bool) -> ast.expr:
    """Construct an equivalent boolean return expression for cond (or not cond)."""
    if negate:
        return ast.UnaryOp(op=ast.Not(), operand=cond)
    if _is_boolean_typed_expr(cond):
        return cond
    return ast.Call(func=ast.Name(id="bool", ctx=ast.Load()), args=[cond], keywords=[])


def _is_mutable_literal_default(node: ast.AST) -> Tuple[bool, bool]:
    """
    Check if default node is a mutable literal ([], {}, set()).
    Returns (is_mutable, is_pure_safe_to_move_into_body).
    """
    if isinstance(node, (ast.List, ast.Set)):
        return True, all(isinstance(e, ast.Constant) for e in node.elts)
    if isinstance(node, ast.Dict):
        pure = all(
            (k is None or isinstance(k, ast.Constant)) and isinstance(v, ast.Constant)
            for k, v in zip(node.keys, node.values)
        )
        return True, pure
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        if node.func.id in {"list", "dict", "set"} and not node.args and not node.keywords:
            return True, True
    return False, False


def _apply_remove_unused_imports(
    tree: ast.Module,
    modifications: List[ModificationDetail],
    skipped: List[SkippedOperation],
) -> ast.Module:
    unused_safe, skipped_unsafe = find_unused_imports(tree)

    for binding, reason in skipped_unsafe:
        skipped.append(
            SkippedOperation(
                operation="remove_unused_imports",
                reason=reason,
                line_start=binding.line_start,
                symbol=binding.bound_name,
            )
        )

    if not unused_safe:
        return tree

    # Map id(node) -> set of alias object ids to remove
    node_to_remove_aliases: Dict[int, Set[int]] = {}
    for b in unused_safe:
        node_to_remove_aliases.setdefault(id(b.node), set()).add(id(b.alias))
        modifications.append(
            ModificationDetail(
                operation="remove_unused_imports",
                description=f"Removed unused import '{b.bound_name}' ({b.full_name}).",
                reason="Imported symbol is never referenced in the module, reducing dead dependencies.",
                line_start=b.line_start,
                line_end=b.line_end,
                symbol=b.bound_name,
            )
        )

    class _ImportRemover(ast.NodeTransformer):
        def _filter_import(self, node: Union[ast.Import, ast.ImportFrom]) -> Optional[ast.stmt]:
            remove_ids = node_to_remove_aliases.get(id(node))
            if not remove_ids:
                return node
            kept = [a for a in node.names if id(a) not in remove_ids]
            if not kept:
                return None
            node.names = kept
            return node

        def visit_Import(self, node: ast.Import) -> Optional[ast.stmt]:
            return self._filter_import(node)

        def visit_ImportFrom(self, node: ast.ImportFrom) -> Optional[ast.stmt]:
            return self._filter_import(node)

        def generic_visit(self, node: ast.AST) -> ast.AST:
            super().generic_visit(node)
            for field in ("body", "orelse", "finalbody"):
                val = getattr(node, field, None)
                if isinstance(val, list) and len(val) == 0 and hasattr(node, "lineno"):
                    # Keep suites syntactically valid if a try/if body only contained an unused import
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try, ast.ExceptHandler)):
                        if field == "body":
                            setattr(node, field, [ast.Pass()])
            return node

    transformed = _ImportRemover().visit(tree)
    ast.fix_missing_locations(transformed)
    return transformed


def _apply_remove_unused_variables(
    tree: ast.Module,
    modifications: List[ModificationDetail],
    skipped: List[SkippedOperation],
) -> ast.Module:
    removable_stmt_ids: Set[int] = set()

    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        rem_vars, skip_vars = find_unused_variables_in_function(node)
        for v in rem_vars:
            removable_stmt_ids.add(id(v["node"]))
            modifications.append(
                ModificationDetail(
                    operation="remove_unused_variables",
                    description=f"Removed unused local variable '{v['name']}' in '{v['function']}'.",
                    reason="Local variable is assigned a side-effect-free value and never read.",
                    line_start=v["line_start"],
                    line_end=v["line_end"],
                    symbol=v["name"],
                )
            )
        for v in skip_vars:
            skipped.append(
                SkippedOperation(
                    operation="remove_unused_variables",
                    reason=v["reason"],
                    line_start=v["line_start"],
                    symbol=v["name"],
                )
            )

    if not removable_stmt_ids:
        return tree

    def _clean_suite(stmts: List[ast.stmt]) -> List[ast.stmt]:
        kept: List[ast.stmt] = []
        for stmt in stmts:
            if id(stmt) in removable_stmt_ids:
                continue
            _clean_stmt(stmt)
            kept.append(stmt)
        if not kept:
            return [ast.Pass()]
        return kept

    def _clean_stmt(stmt: ast.stmt) -> None:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            stmt.body = _clean_suite(stmt.body)
        elif isinstance(stmt, (ast.If, ast.For, ast.AsyncFor, ast.While)):
            stmt.body = _clean_suite(stmt.body)
            if stmt.orelse:
                stmt.orelse = _clean_suite(stmt.orelse)
        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            stmt.body = _clean_suite(stmt.body)
        elif isinstance(stmt, ast.Try):
            stmt.body = _clean_suite(stmt.body)
            for h in stmt.handlers:
                h.body = _clean_suite(h.body)
            if stmt.orelse:
                stmt.orelse = _clean_suite(stmt.orelse)
            if stmt.finalbody:
                stmt.finalbody = _clean_suite(stmt.finalbody)

    new_body: List[ast.stmt] = []
    for stmt in tree.body:
        _clean_stmt(stmt)
        new_body.append(stmt)
    tree.body = new_body
    ast.fix_missing_locations(tree)
    return tree


def _apply_remove_unreachable_code(
    tree: ast.Module,
    modifications: List[ModificationDetail],
    skipped: List[SkippedOperation],
) -> ast.Module:
    terminators = (ast.Return, ast.Raise, ast.Break, ast.Continue)

    def _prune_suite(stmts: List[ast.stmt]) -> List[ast.stmt]:
        new_stmts: List[ast.stmt] = []
        terminated_at: Optional[ast.stmt] = None
        removed_lines: List[int] = []

        for stmt in stmts:
            if terminated_at is not None:
                if isinstance(stmt, (ast.Global, ast.Nonlocal)):
                    new_stmts.append(stmt)
                    skipped.append(
                        SkippedOperation(
                            operation="remove_unreachable_code",
                            reason="Preserved global/nonlocal declaration because Python applies scope declarations function-wide.",
                            line_start=stmt.lineno,
                        )
                    )
                else:
                    removed_lines.append(stmt.lineno)
                continue

            _prune_stmt(stmt)
            new_stmts.append(stmt)
            if isinstance(stmt, terminators):
                terminated_at = stmt

        if removed_lines and terminated_at is not None:
            modifications.append(
                ModificationDetail(
                    operation="remove_unreachable_code",
                    description=(
                        f"Removed {len(removed_lines)} unreachable statement(s) "
                        f"after '{type(terminated_at).__name__.lower()}' on line {terminated_at.lineno}."
                    ),
                    reason="Statements following an unconditional terminator can never execute.",
                    line_start=min(removed_lines),
                    line_end=max(removed_lines),
                )
            )
        return new_stmts

    def _prune_stmt(stmt: ast.stmt) -> None:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            stmt.body = _prune_suite(stmt.body)
        elif isinstance(stmt, (ast.If, ast.For, ast.AsyncFor, ast.While)):
            stmt.body = _prune_suite(stmt.body)
            if stmt.orelse:
                stmt.orelse = _prune_suite(stmt.orelse)
        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            stmt.body = _prune_suite(stmt.body)
        elif isinstance(stmt, ast.Try):
            stmt.body = _prune_suite(stmt.body)
            for h in stmt.handlers:
                h.body = _prune_suite(h.body)
            if stmt.orelse:
                stmt.orelse = _prune_suite(stmt.orelse)
            if stmt.finalbody:
                stmt.finalbody = _prune_suite(stmt.finalbody)
        elif isinstance(stmt, ast.Match):
            for c in stmt.cases:
                c.body = _prune_suite(c.body)

    tree.body = _prune_suite(tree.body)
    ast.fix_missing_locations(tree)
    return tree


def _apply_fix_mutable_defaults(
    tree: ast.Module,
    modifications: List[ModificationDetail],
    skipped: List[SkippedOperation],
) -> ast.Module:
    class _MutableDefaultFixer(ast.NodeTransformer):
        def _fix_func(self, node: FunctionNode) -> FunctionNode:
            self.generic_visit(node)
            init_stmts: List[ast.stmt] = []

            # Positional defaults apply to the last N of (posonlyargs + args)
            pos_params = node.args.posonlyargs + node.args.args
            num_defaults = len(node.args.defaults)
            offset = len(pos_params) - num_defaults

            for i, default_expr in enumerate(node.args.defaults):
                param = pos_params[offset + i]
                is_mut, is_pure = _is_mutable_literal_default(default_expr)
                if not is_mut:
                    continue
                if not is_pure:
                    skipped.append(
                        SkippedOperation(
                            operation="fix_mutable_default_arguments",
                            reason=(
                                f"Mutable default for '{param.arg}' in '{node.name}' contains non-constant expressions "
                                f"whose evaluation timing would change if moved into function body."
                            ),
                            line_start=node.lineno,
                            symbol=param.arg,
                        )
                    )
                    continue

                fresh_val = copy.deepcopy(default_expr)
                node.args.defaults[i] = ast.Constant(value=None)
                init_stmts.append(
                    ast.If(
                        test=ast.Compare(
                            left=ast.Name(id=param.arg, ctx=ast.Load()),
                            ops=[ast.Is()],
                            comparators=[ast.Constant(value=None)],
                        ),
                        body=[
                            ast.Assign(
                                targets=[ast.Name(id=param.arg, ctx=ast.Store())],
                                value=fresh_val,
                            )
                        ],
                        orelse=[],
                    )
                )
                modifications.append(
                    ModificationDetail(
                        operation="fix_mutable_default_arguments",
                        description=f"Replaced mutable default argument for '{param.arg}' in '{node.name}' with None sentinel.",
                        reason="Mutable defaults are shared across calls in Python; initializing inside the body avoids state leakage bugs.",
                        line_start=node.lineno,
                        line_end=node.lineno,
                        symbol=f"{node.name}.{param.arg}",
                    )
                )

            # Keyword-only defaults
            for i, default_expr in enumerate(node.args.kw_defaults):
                if default_expr is None:
                    continue
                param = node.args.kwonlyargs[i]
                is_mut, is_pure = _is_mutable_literal_default(default_expr)
                if not is_mut:
                    continue
                if not is_pure:
                    skipped.append(
                        SkippedOperation(
                            operation="fix_mutable_default_arguments",
                            reason=f"Mutable default for '{param.arg}' in '{node.name}' contains non-constant expressions.",
                            line_start=node.lineno,
                            symbol=param.arg,
                        )
                    )
                    continue

                fresh_val = copy.deepcopy(default_expr)
                node.args.kw_defaults[i] = ast.Constant(value=None)
                init_stmts.append(
                    ast.If(
                        test=ast.Compare(
                            left=ast.Name(id=param.arg, ctx=ast.Load()),
                            ops=[ast.Is()],
                            comparators=[ast.Constant(value=None)],
                        ),
                        body=[
                            ast.Assign(
                                targets=[ast.Name(id=param.arg, ctx=ast.Store())],
                                value=fresh_val,
                            )
                        ],
                        orelse=[],
                    )
                )
                modifications.append(
                    ModificationDetail(
                        operation="fix_mutable_default_arguments",
                        description=f"Replaced mutable default argument for '{param.arg}' in '{node.name}' with None sentinel.",
                        reason="Mutable defaults are shared across calls in Python; initializing inside the body avoids state leakage bugs.",
                        line_start=node.lineno,
                        line_end=node.lineno,
                        symbol=f"{node.name}.{param.arg}",
                    )
                )

            if init_stmts:
                # Preserve docstring at index 0 if present
                has_doc = (
                    bool(node.body)
                    and isinstance(node.body[0], ast.Expr)
                    and isinstance(node.body[0].value, ast.Constant)
                    and isinstance(node.body[0].value.value, str)
                )
                insert_idx = 1 if has_doc else 0
                node.body = node.body[:insert_idx] + init_stmts + node.body[insert_idx:]
            return node

        def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
            return self._fix_func(node)

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
            return self._fix_func(node)

    transformed = _MutableDefaultFixer().visit(tree)
    ast.fix_missing_locations(transformed)
    return transformed


def _apply_simplify_boolean_expressions(
    tree: ast.Module,
    modifications: List[ModificationDetail],
) -> ast.Module:
    class _BooleanSimplifier(ast.NodeTransformer):
        def _simplify_bool_context_expr(self, expr: ast.expr) -> ast.expr:
            expr = self.visit(expr)
            if (
                isinstance(expr, ast.UnaryOp)
                and isinstance(expr.op, ast.Not)
                and isinstance(expr.operand, ast.UnaryOp)
                and isinstance(expr.operand.op, ast.Not)
            ):
                modifications.append(
                    ModificationDetail(
                        operation="simplify_boolean_expressions",
                        description="Eliminated redundant double negation ('not not ...') in boolean context.",
                        reason="Double negation in conditional context is redundant and reduces readability.",
                        line_start=getattr(expr, "lineno", None),
                        line_end=getattr(expr, "end_lineno", None),
                    )
                )
                return expr.operand.operand
            return expr

        def visit_UnaryOp(self, node: ast.UnaryOp) -> ast.AST:
            self.generic_visit(node)
            if isinstance(node.op, ast.Not) and isinstance(node.operand, ast.Compare):
                cmp = node.operand
                if len(cmp.ops) == 1:
                    op = cmp.ops[0]
                    inverted = None
                    if isinstance(op, ast.Is):
                        inverted = ast.IsNot()
                    elif isinstance(op, ast.IsNot):
                        inverted = ast.Is()
                    elif isinstance(op, ast.In):
                        inverted = ast.NotIn()
                    elif isinstance(op, ast.NotIn):
                        inverted = ast.In()
                    if inverted is not None:
                        modifications.append(
                            ModificationDetail(
                                operation="simplify_boolean_expressions",
                                description="Simplified negated comparison ('not (a is/in b)') to direct 'is not' / 'not in' operator.",
                                reason="Direct negated membership/identity operators are more idiomatic and readable.",
                                line_start=getattr(node, "lineno", None),
                                line_end=getattr(node, "end_lineno", None),
                            )
                        )
                        return ast.Compare(left=cmp.left, ops=[inverted], comparators=cmp.comparators)
            return node

        def visit_If(self, node: ast.If) -> ast.AST:
            node.test = self._simplify_bool_context_expr(node.test)
            node.body = [self.visit(s) for s in node.body]
            node.orelse = [self.visit(s) for s in node.orelse]

            # Pattern: if cond: return True else: return False
            if (
                len(node.body) == 1
                and len(node.orelse) == 1
                and isinstance(node.body[0], ast.Return)
                and isinstance(node.orelse[0], ast.Return)
                and isinstance(node.body[0].value, ast.Constant)
                and isinstance(node.orelse[0].value, ast.Constant)
                and isinstance(node.body[0].value.value, bool)
                and isinstance(node.orelse[0].value.value, bool)
                and node.body[0].value.value != node.orelse[0].value.value
            ):
                negate = node.body[0].value.value is False
                modifications.append(
                    ModificationDetail(
                        operation="simplify_boolean_expressions",
                        description="Collapsed redundant if/else boolean return into a single direct return statement.",
                        reason="Returning a boolean condition directly removes unnecessary branching.",
                        line_start=getattr(node, "lineno", None),
                        line_end=getattr(node, "end_lineno", None),
                    )
                )
                return ast.Return(value=_make_bool_return_expr(node.test, negate=negate))
            return node

        def visit_While(self, node: ast.While) -> ast.AST:
            node.test = self._simplify_bool_context_expr(node.test)
            node.body = [self.visit(s) for s in node.body]
            node.orelse = [self.visit(s) for s in node.orelse]
            return node

        def visit_IfExp(self, node: ast.IfExp) -> ast.AST:
            node.test = self._simplify_bool_context_expr(node.test)
            node.body = self.visit(node.body)
            node.orelse = self.visit(node.orelse)
            return node

        def _simplify_suite_pairs(self, stmts: List[ast.stmt]) -> List[ast.stmt]:
            result: List[ast.stmt] = []
            i = 0
            while i < len(stmts):
                curr = stmts[i]
                if (
                    i + 1 < len(stmts)
                    and isinstance(curr, ast.If)
                    and not curr.orelse
                    and len(curr.body) == 1
                    and isinstance(curr.body[0], ast.Return)
                    and isinstance(curr.body[0].value, ast.Constant)
                    and isinstance(curr.body[0].value.value, bool)
                    and isinstance(stmts[i + 1], ast.Return)
                    and isinstance(stmts[i + 1].value, ast.Constant)
                    and isinstance(stmts[i + 1].value.value, bool)
                    and curr.body[0].value.value != stmts[i + 1].value.value
                ):
                    negate = curr.body[0].value.value is False
                    modifications.append(
                        ModificationDetail(
                            operation="simplify_boolean_expressions",
                            description="Collapsed guard boolean if/return followed by opposite boolean return into a direct return.",
                            reason="Direct boolean return simplifies control flow while preserving identical return values.",
                            line_start=getattr(curr, "lineno", None),
                            line_end=getattr(stmts[i + 1], "end_lineno", None),
                        )
                    )
                    result.append(ast.Return(value=_make_bool_return_expr(curr.test, negate=negate)))
                    i += 2
                    continue
                result.append(curr)
                i += 1
            return result

        def generic_visit(self, node: ast.AST) -> ast.AST:
            super().generic_visit(node)
            for field in ("body", "orelse", "finalbody"):
                val = getattr(node, field, None)
                if isinstance(val, list):
                    setattr(node, field, self._simplify_suite_pairs(val))
            return node

    transformed = _BooleanSimplifier().visit(tree)
    ast.fix_missing_locations(transformed)
    return transformed


def _apply_flatten_nested_conditionals(
    tree: ast.Module,
    modifications: List[ModificationDetail],
) -> ast.Module:
    def _transform_suite(stmts: List[ast.stmt], is_func_root: bool = False) -> List[ast.stmt]:
        out: List[ast.stmt] = []
        for idx, stmt in enumerate(stmts):
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                stmt.body = _transform_suite(stmt.body, is_func_root=True)
                out.append(stmt)
                continue
            if isinstance(stmt, ast.ClassDef):
                stmt.body = _transform_suite(stmt.body, is_func_root=False)
                out.append(stmt)
                continue
            if isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)):
                stmt.body = _transform_suite(stmt.body)
                if stmt.orelse:
                    stmt.orelse = _transform_suite(stmt.orelse)
                out.append(stmt)
                continue
            if isinstance(stmt, (ast.With, ast.AsyncWith)):
                stmt.body = _transform_suite(stmt.body)
                out.append(stmt)
                continue
            if isinstance(stmt, ast.Try):
                stmt.body = _transform_suite(stmt.body)
                for h in stmt.handlers:
                    h.body = _transform_suite(h.body)
                if stmt.orelse:
                    stmt.orelse = _transform_suite(stmt.orelse)
                if stmt.finalbody:
                    stmt.finalbody = _transform_suite(stmt.finalbody)
                out.append(stmt)
                continue
            if not isinstance(stmt, ast.If):
                out.append(stmt)
                continue

            # Recursively transform inner suites first
            stmt.body = _transform_suite(stmt.body)
            if stmt.orelse:
                stmt.orelse = _transform_suite(stmt.orelse)

            # 1. Merge single nested if without else: if a: if b: ...
            while (
                not stmt.orelse
                and len(stmt.body) == 1
                and isinstance(stmt.body[0], ast.If)
                and not stmt.body[0].orelse
            ):
                inner = stmt.body[0]
                if isinstance(stmt.test, ast.BoolOp) and isinstance(stmt.test.op, ast.And):
                    stmt.test.values.append(inner.test)
                else:
                    stmt.test = ast.BoolOp(op=ast.And(), values=[stmt.test, inner.test])
                stmt.body = inner.body
                modifications.append(
                    ModificationDetail(
                        operation="flatten_nested_conditionals",
                        description="Merged nested 'if' statements without 'else' using short-circuit 'and'.",
                        reason="Reduces control-flow nesting depth while preserving short-circuit evaluation order.",
                        line_start=getattr(stmt, "lineno", None),
                        line_end=getattr(inner, "end_lineno", None),
                    )
                )

            # 2. Unwrap redundant else after return/raise (when orelse is not an elif chain)
            if (
                stmt.orelse
                and _block_always_terminates(stmt.body)
                and not (len(stmt.orelse) == 1 and isinstance(stmt.orelse[0], ast.If))
            ):
                lifted = stmt.orelse
                stmt.orelse = []
                out.append(stmt)
                out.extend(lifted)
                modifications.append(
                    ModificationDetail(
                        operation="flatten_nested_conditionals",
                        description="Removed redundant 'else' block after terminating 'if' branch.",
                        reason="Because the 'if' branch returns or raises, un-indenting the 'else' branch reduces nesting.",
                        line_start=getattr(stmt, "lineno", None),
                        line_end=getattr(stmt, "end_lineno", None),
                    )
                )
                continue

            # 3. Guard clause for trailing big if-block at end of function
            is_last_stmt = idx == len(stmts) - 1
            if (
                is_func_root
                and is_last_stmt
                and not stmt.orelse
                and (len(stmt.body) >= 3 or any(isinstance(s, (ast.If, ast.For, ast.While, ast.Try)) for s in stmt.body))
            ):
                if isinstance(stmt.test, ast.UnaryOp) and isinstance(stmt.test.op, ast.Not):
                    guard_test = stmt.test.operand
                else:
                    guard_test = ast.UnaryOp(op=ast.Not(), operand=stmt.test)
                guard_if = ast.If(test=guard_test, body=[ast.Return(value=None)], orelse=[])
                out.append(guard_if)
                out.extend(stmt.body)
                modifications.append(
                    ModificationDetail(
                        operation="flatten_nested_conditionals",
                        description="Introduced early-return guard clause to flatten trailing nested conditional.",
                        reason="Inverting a wrapping conditional into an early return reduces function nesting depth.",
                        line_start=getattr(stmt, "lineno", None),
                        line_end=getattr(stmt, "end_lineno", None),
                    )
                )
                continue

            out.append(stmt)
        return out

    tree.body = _transform_suite(tree.body, is_func_root=False)
    ast.fix_missing_locations(tree)
    return tree


def _apply_remove_redundant_pass(
    tree: ast.Module,
    modifications: List[ModificationDetail],
) -> ast.Module:
    def _clean(stmts: List[ast.stmt]) -> List[ast.stmt]:
        if len(stmts) <= 1:
            for s in stmts:
                _walk_stmt(s)
            return stmts
        kept: List[ast.stmt] = []
        for s in stmts:
            if isinstance(s, ast.Pass):
                modifications.append(
                    ModificationDetail(
                        operation="remove_redundant_pass",
                        description="Removed redundant 'pass' statement in non-empty block.",
                        reason="'pass' is a no-op when sibling statements are already present.",
                        line_start=getattr(s, "lineno", None),
                        line_end=getattr(s, "end_lineno", None),
                    )
                )
                continue
            _walk_stmt(s)
            kept.append(s)
        return kept if kept else [ast.Pass()]

    def _walk_stmt(stmt: ast.stmt) -> None:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            stmt.body = _clean(stmt.body)
        elif isinstance(stmt, (ast.If, ast.For, ast.AsyncFor, ast.While)):
            stmt.body = _clean(stmt.body)
            if stmt.orelse:
                stmt.orelse = _clean(stmt.orelse)
        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            stmt.body = _clean(stmt.body)
        elif isinstance(stmt, ast.Try):
            stmt.body = _clean(stmt.body)
            for h in stmt.handlers:
                h.body = _clean(h.body)
            if stmt.orelse:
                stmt.orelse = _clean(stmt.orelse)
            if stmt.finalbody:
                stmt.finalbody = _clean(stmt.finalbody)

    tree.body = _clean(tree.body)
    ast.fix_missing_locations(tree)
    return tree


def _external_names_in_func(node: ast.FunctionDef) -> Set[str]:
    """Return names referenced in Load context that are neither parameters nor local Store targets."""
    local_names: Set[str] = {a.arg for a in node.args.args}
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store):
            local_names.add(sub.id)
        elif isinstance(sub, ast.ExceptHandler) and sub.name:
            local_names.add(sub.name)
    loaded = {
        sub.id for sub in ast.walk(node) if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Load)
    }
    return loaded - local_names


def _can_safely_deduplicate_func(node: ast.stmt) -> Tuple[bool, Optional[str]]:
    if not isinstance(node, ast.FunctionDef):
        return False, "Only synchronous top-level functions are eligible for automatic extraction."
    if node.decorator_list:
        return False, f"Function '{node.name}' uses decorators."
    if node.args.vararg or node.args.kwarg or node.args.kwonlyargs or node.args.posonlyargs or node.args.defaults:
        return False, f"Function '{node.name}' uses advanced parameter forms (varargs/kwargs/defaults)."
    for sub in ast.walk(node):
        if isinstance(sub, (ast.Global, ast.Nonlocal, ast.Yield, ast.YieldFrom)):
            return False, f"Function '{node.name}' uses global/nonlocal/yield statements."
        if isinstance(sub, ast.Name) and sub.id == node.name:
            return False, f"Function '{node.name}' references itself recursively."
    return True, None


def _apply_extract_duplicate_functions(
    tree: ast.Module,
    modifications: List[ModificationDetail],
    skipped: List[SkippedOperation],
) -> ast.Module:
    min_lines = CONFIG["min_duplicate_lines"]
    groups: Dict[Tuple[str, Tuple[str, ...]], List[ast.FunctionDef]] = {}

    for stmt in tree.body:
        if isinstance(stmt, ast.FunctionDef):
            end_l = getattr(stmt, "end_lineno", stmt.lineno)
            if (end_l - stmt.lineno + 1) >= min_lines:
                dump_str = normalize_function_ast(stmt)
                if dump_str:
                    ext = tuple(sorted(_external_names_in_func(stmt)))
                    groups.setdefault((dump_str, ext), []).append(stmt)

    if not any(len(g) >= 2 for g in groups.values()):
        return tree

    existing_names = {
        n.id for n in ast.walk(tree) if isinstance(n, ast.Name)
    } | {
        n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    }

    helper_insertions: Dict[int, ast.FunctionDef] = {}
    rewritten_funcs: Dict[int, ast.FunctionDef] = {}

    for dump_str, funcs in groups.items():
        if len(funcs) < 2:
            continue

        # Check all functions share identical arg count and safety preconditions
        eligible = True
        arg_count = len(funcs[0].args.args)
        for fn in funcs:
            ok, reason = _can_safely_deduplicate_func(fn)
            if not ok or len(fn.args.args) != arg_count:
                eligible = False
                skipped.append(
                    SkippedOperation(
                        operation="extract_duplicate_functions",
                        reason=reason or f"Duplicate function '{fn.name}' has incompatible signature.",
                        line_start=fn.lineno,
                        symbol=fn.name,
                    )
                )
                break
        if not eligible:
            continue

        base_name = f"_shared_{funcs[0].name}"
        helper_name = base_name
        suffix = 1
        while helper_name in existing_names:
            suffix += 1
            helper_name = f"{base_name}_{suffix}"
        existing_names.add(helper_name)

        # Build helper from template function (strip docstring, keep exact AST body)
        template = copy.deepcopy(funcs[0])
        helper_body = template.body
        if (
            helper_body
            and isinstance(helper_body[0], ast.Expr)
            and isinstance(helper_body[0].value, ast.Constant)
            and isinstance(helper_body[0].value.value, str)
        ):
            helper_body = helper_body[1:]

        helper_args = [ast.arg(arg=a.arg, annotation=copy.deepcopy(a.annotation)) for a in template.args.args]
        helper_fn = ast.FunctionDef(
            name=helper_name,
            args=ast.arguments(
                posonlyargs=[],
                args=helper_args,
                vararg=None,
                kwonlyargs=[],
                kw_defaults=[],
                kwarg=None,
                defaults=[],
            ),
            body=helper_body if helper_body else [ast.Pass()],
            decorator_list=[],
            returns=copy.deepcopy(template.returns),
        )
        helper_insertions[id(funcs[0])] = helper_fn

        names_list = [f.name for f in funcs]
        for fn in funcs:
            call_args = [ast.Name(id=a.arg, ctx=ast.Load()) for a in fn.args.args]
            call_expr = ast.Call(
                func=ast.Name(id=helper_name, ctx=ast.Load()),
                args=call_args,
                keywords=[],
            )
            new_body: List[ast.stmt] = []
            if (
                fn.body
                and isinstance(fn.body[0], ast.Expr)
                and isinstance(fn.body[0].value, ast.Constant)
                and isinstance(fn.body[0].value.value, str)
            ):
                new_body.append(copy.deepcopy(fn.body[0]))
            new_body.append(ast.Return(value=call_expr))

            fn_copy = copy.deepcopy(fn)
            fn_copy.body = new_body
            rewritten_funcs[id(fn)] = fn_copy

        modifications.append(
            ModificationDetail(
                operation="extract_duplicate_functions",
                description=f"Extracted shared helper '{helper_name}' for duplicate functions: {', '.join(names_list)}.",
                reason="Eliminates duplicated function logic while preserving public function names, docstrings, and signatures.",
                line_start=funcs[0].lineno,
                line_end=getattr(funcs[-1], "end_lineno", funcs[-1].lineno),
                symbol=helper_name,
            )
        )

    if not helper_insertions:
        return tree

    new_module_body: List[ast.stmt] = []
    for stmt in tree.body:
        if id(stmt) in helper_insertions:
            new_module_body.append(helper_insertions[id(stmt)])
        if id(stmt) in rewritten_funcs:
            new_module_body.append(rewritten_funcs[id(stmt)])
        else:
            new_module_body.append(stmt)

    tree.body = new_module_body
    ast.fix_missing_locations(tree)
    return tree


def refactor_python_source(
    source_code: str,
    file_name: str = "snippet.py",
    language: str = "python",
    operations: Optional[List[str]] = None,
    validate_result: bool = True,
) -> RefactorResponse:
    """
    Analyze and apply safe AST-aware refactoring transformations to Python source code.
    Never returns unchanged code while claiming refactoring succeeded.
    """
    norm_lang = validate_language_and_size(source_code, file_name, language)

    if operations is not None:
        if len(operations) == 0:
            raise InvalidOperationError([], list(VALID_OPERATION_IDS))
        invalid = [op for op in operations if op not in VALID_OPERATION_IDS]
        if invalid:
            raise InvalidOperationError(invalid, list(VALID_OPERATION_IDS))
        selected_ops = list(dict.fromkeys(operations))
    else:
        selected_ops = list(DEFAULT_OPERATION_ORDER)

    try:
        tree = ast.parse(source_code, filename=file_name)
    except SyntaxError as exc:
        raise InvalidSourceCodeError(
            f"Cannot refactor '{file_name}' due to Python SyntaxError at line {exc.lineno or 1}: {exc.msg}",
            details={"line": exc.lineno or 1, "column": exc.offset, "msg": exc.msg},
        ) from exc

    metrics_before = compute_code_metrics(source_code, tree=tree)

    modifications: List[ModificationDetail] = []
    skipped_operations: List[SkippedOperation] = []

    working_tree = copy.deepcopy(tree)

    # Execute requested AST transformations in safe deterministic order
    for op in selected_ops:
        if op == "remove_unused_imports":
            working_tree = _apply_remove_unused_imports(working_tree, modifications, skipped_operations)
        elif op == "remove_unused_variables":
            working_tree = _apply_remove_unused_variables(working_tree, modifications, skipped_operations)
        elif op == "remove_unreachable_code":
            working_tree = _apply_remove_unreachable_code(working_tree, modifications, skipped_operations)
        elif op == "fix_mutable_default_arguments":
            working_tree = _apply_fix_mutable_defaults(working_tree, modifications, skipped_operations)
        elif op == "simplify_boolean_expressions":
            working_tree = _apply_simplify_boolean_expressions(working_tree, modifications)
        elif op == "flatten_nested_conditionals":
            working_tree = _apply_flatten_nested_conditionals(working_tree, modifications)
        elif op == "remove_redundant_pass":
            working_tree = _apply_remove_redundant_pass(working_tree, modifications)
        elif op == "extract_duplicate_functions":
            working_tree = _apply_extract_duplicate_functions(working_tree, modifications, skipped_operations)

    # Never claim refactoring succeeded if no real AST modification occurred
    if not modifications:
        validation_res = (
            validate_python_code(source_code, original_code=source_code, file_name=file_name, language=norm_lang)
            if validate_result
            else None
        )
        skip_note = (
            f" ({len(skipped_operations)} candidate(s) safely skipped)" if skipped_operations else ""
        )
        return RefactorResponse(
            status="no_changes",
            changed=False,
            file_name=file_name,
            language=norm_lang,
            original_code=source_code,
            refactored_code=source_code,
            modifications=[],
            skipped_operations=skipped_operations,
            diff="",
            metrics_before=metrics_before,
            metrics_after=metrics_before,
            validation=validation_res,
            summary=f"No safe AST refactoring transformations were applicable to '{file_name}'{skip_note}. Original code returned unchanged.",
        )

    unparsed = ast.unparse(working_tree)
    refactored_code = unparsed + ("\n" if source_code.endswith("\n") or not unparsed.endswith("\n") else "")

    # Guard against AST transformation collapsing back to identical source
    if refactored_code == source_code:
        return RefactorResponse(
            status="no_changes",
            changed=False,
            file_name=file_name,
            language=norm_lang,
            original_code=source_code,
            refactored_code=source_code,
            modifications=[],
            skipped_operations=skipped_operations,
            diff="",
            metrics_before=metrics_before,
            metrics_after=metrics_before,
            validation=None,
            summary=f"No effective source changes produced for '{file_name}'. Original code returned unchanged.",
        )

    diff_lines = list(
        difflib.unified_diff(
            source_code.splitlines(keepends=True),
            refactored_code.splitlines(keepends=True),
            fromfile=f"a/{file_name}",
            tofile=f"b/{file_name}",
        )
    )
    diff_text = "".join(diff_lines)
    metrics_after = compute_code_metrics(refactored_code)

    validation_res = (
        validate_python_code(
            refactored_code=refactored_code,
            original_code=source_code,
            file_name=file_name,
            language=norm_lang,
        )
        if validate_result
        else None
    )

    return RefactorResponse(
        status="refactored",
        changed=True,
        file_name=file_name,
        language=norm_lang,
        original_code=source_code,
        refactored_code=refactored_code,
        modifications=modifications,
        skipped_operations=skipped_operations,
        diff=diff_text,
        metrics_before=metrics_before,
        metrics_after=metrics_after,
        validation=validation_res,
        summary=(
            f"Successfully applied {len(modifications)} AST refactoring modification(s) to '{file_name}'"
            + (f" ({len(skipped_operations)} skipped for safety)." if skipped_operations else ".")
        ),
    )
