"""AST-based static code analyzer for single Python source files."""

import ast
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set, Tuple, Union

from backend.analyzer import (
    CONFIG,
    calculate_deep_nesting,
    count_function_parameters,
    detect_duplicates,
    normalize_function_ast,
)
from backend.core.config import MAX_CODE_LENGTH_CHARS, MAX_CODE_LINES, SUPPORTED_LANGUAGES, normalize_language
from backend.core.exceptions import InputTooLargeError, UnsupportedLanguageError
from backend.schemas.responses import (
    AnalyzeResponse,
    ClassInfo,
    CodeIssue,
    CodeStructure,
    FileInfo,
    FunctionInfo,
    ImprovementSuggestion,
)
from backend.services.metrics import compute_code_metrics, compute_complexity_map, compute_raw_line_counts

FunctionNode = Union[ast.FunctionDef, ast.AsyncFunctionDef]


@dataclass
class ImportBinding:
    """Represents a bound symbol introduced by an import statement."""

    bound_name: str
    full_name: str
    module: Optional[str]
    line_start: int
    line_end: int
    is_future: bool
    is_wildcard: bool
    in_try_except: bool
    node: Union[ast.Import, ast.ImportFrom]
    alias: ast.alias


def validate_language_and_size(source_code: str, file_name: str, language: Optional[str]) -> str:
    """Validate input size limits and verify language support."""
    if len(source_code) > MAX_CODE_LENGTH_CHARS:
        raise InputTooLargeError(
            f"Source code length ({len(source_code)} chars) exceeds limit of {MAX_CODE_LENGTH_CHARS} chars.",
            details={"length": len(source_code), "max_length": MAX_CODE_LENGTH_CHARS},
        )
    line_count = len(source_code.splitlines())
    if line_count > MAX_CODE_LINES:
        raise InputTooLargeError(
            f"Source code line count ({line_count}) exceeds limit of {MAX_CODE_LINES} lines.",
            details={"lines": line_count, "max_lines": MAX_CODE_LINES},
        )

    norm_lang = normalize_language(language, file_name)
    if norm_lang not in SUPPORTED_LANGUAGES:
        raise UnsupportedLanguageError(norm_lang, list(SUPPORTED_LANGUAGES.keys()))
    return norm_lang


def _collect_string_annotation_names(tree: ast.AST) -> Set[str]:
    """Collect identifier tokens inside string type annotations (forward references)."""
    referenced: Set[str] = set()

    def _extract_from_expr(expr: Optional[ast.AST]) -> None:
        if expr is None:
            return
        for sub in ast.walk(expr):
            if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                try:
                    parsed = ast.parse(sub.value, mode="eval")
                    for node in ast.walk(parsed):
                        if isinstance(node, ast.Name):
                            referenced.add(node.id)
                except SyntaxError:
                    pass

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _extract_from_expr(node.returns)
            for arg in node.args.posonlyargs + node.args.args + node.args.kwonlyargs:
                _extract_from_expr(arg.annotation)
            if node.args.vararg:
                _extract_from_expr(node.args.vararg.annotation)
            if node.args.kwarg:
                _extract_from_expr(node.args.kwarg.annotation)
        elif isinstance(node, ast.AnnAssign):
            _extract_from_expr(node.annotation)

    return referenced


def _collect_all_export_names(tree: ast.Module) -> Tuple[Set[str], bool]:
    """Return literal strings listed in __all__ and whether __all__ is dynamic."""
    exported: Set[str] = set()
    dynamic = False
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                if isinstance(target, ast.Name) and target.id == "__all__":
                    if isinstance(stmt.value, (ast.List, ast.Tuple, ast.Set)):
                        for elt in stmt.value.elts:
                            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                                exported.add(elt.value)
                            else:
                                dynamic = True
                    else:
                        dynamic = True
    return exported, dynamic


def _has_dynamic_lookup_calls(tree: ast.AST) -> bool:
    """Detect calls like eval/exec/globals/locals that make import/var removal unsafe."""
    dynamic_funcs = {"eval", "exec", "globals", "locals"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in dynamic_funcs:
                return True
    return False


def collect_import_bindings(tree: ast.Module) -> List[ImportBinding]:
    """Collect all import bindings along with enclosing Try block context."""
    bindings: List[ImportBinding] = []

    def _walk(node: ast.AST, in_try: bool) -> None:
        if isinstance(node, ast.Try):
            for child in node.body:
                _walk(child, True)
            for handler in node.handlers:
                for child in handler.body:
                    _walk(child, True)
            for child in node.orelse + node.finalbody:
                _walk(child, in_try)
            return

        if isinstance(node, ast.Import):
            for alias in node.names:
                bound = alias.asname if alias.asname else alias.name.split(".")[0]
                bindings.append(
                    ImportBinding(
                        bound_name=bound,
                        full_name=alias.name,
                        module=None,
                        line_start=node.lineno,
                        line_end=getattr(node, "end_lineno", node.lineno),
                        is_future=False,
                        is_wildcard=False,
                        in_try_except=in_try,
                        node=node,
                        alias=alias,
                    )
                )
            return

        if isinstance(node, ast.ImportFrom):
            is_future = node.module == "__future__"
            for alias in node.names:
                is_wildcard = alias.name == "*"
                bound = alias.asname if alias.asname else alias.name
                bindings.append(
                    ImportBinding(
                        bound_name=bound,
                        full_name=f"{node.module or ''}.{alias.name}".lstrip("."),
                        module=node.module,
                        line_start=node.lineno,
                        line_end=getattr(node, "end_lineno", node.lineno),
                        is_future=is_future,
                        is_wildcard=is_wildcard,
                        in_try_except=in_try,
                        node=node,
                        alias=alias,
                    )
                )
            return

        for child in ast.iter_child_nodes(node):
            _walk(child, in_try)

    for stmt in tree.body:
        _walk(stmt, False)

    return bindings


def collect_used_names(tree: ast.AST) -> Set[str]:
    """Collect all identifier names referenced in Load/Del contexts or string annotations."""
    used: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Load, ast.Del)):
            used.add(node.id)
    used.update(_collect_string_annotation_names(tree))
    return used


def find_unused_imports(tree: ast.Module) -> Tuple[List[ImportBinding], List[Tuple[ImportBinding, str]]]:
    """
    Identify safely removable unused imports and unsafe/skipped ones with reasons.
    Returns (unused_safe, skipped_unsafe).
    """
    bindings = collect_import_bindings(tree)
    used_names = collect_used_names(tree)
    exported, dynamic_all = _collect_all_export_names(tree)
    has_dynamic_eval = _has_dynamic_lookup_calls(tree)

    unused_safe: List[ImportBinding] = []
    skipped_unsafe: List[Tuple[ImportBinding, str]] = []

    # Track names bound multiple times (shadowed) or referenced via __all__
    for binding in bindings:
        if binding.is_future:
            continue
        if binding.is_wildcard:
            skipped_unsafe.append(
                (binding, "Wildcard import ('import *') cannot be safely analyzed for unused symbols.")
            )
            continue
        if binding.bound_name in used_names or binding.bound_name in exported:
            continue
        if binding.in_try_except:
            skipped_unsafe.append(
                (binding, f"Import '{binding.bound_name}' is inside a try/except availability guard.")
            )
            continue
        if dynamic_all:
            skipped_unsafe.append(
                (binding, f"Module defines dynamic __all__; cannot safely remove '{binding.bound_name}'.")
            )
            continue
        if has_dynamic_eval:
            skipped_unsafe.append(
                (
                    binding,
                    f"Module calls eval/exec/globals/locals; cannot safely verify '{binding.bound_name}' is unused.",
                )
            )
            continue
        unused_safe.append(binding)

    return unused_safe, skipped_unsafe


def is_pure_expression(expr: Optional[ast.AST]) -> bool:
    """Return True if an expression is guaranteed side-effect free."""
    if expr is None:
        return True
    if isinstance(expr, ast.Constant):
        return True
    if isinstance(expr, (ast.List, ast.Tuple, ast.Set)):
        return all(is_pure_expression(e) for e in expr.elts)
    if isinstance(expr, ast.Dict):
        return all(
            (k is None or is_pure_expression(k)) and is_pure_expression(v)
            for k, v in zip(expr.keys, expr.values)
        )
    if isinstance(expr, ast.Name):
        return True
    if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, (ast.UAdd, ast.USub, ast.Not, ast.Invert)):
        return is_pure_expression(expr.operand)
    if isinstance(expr, ast.BinOp) and isinstance(
        expr.op, (ast.Add, ast.Sub, ast.Mult, ast.FloorDiv, ast.Mod, ast.Pow, ast.LShift, ast.RShift, ast.BitOr, ast.BitXor, ast.BitAnd)
    ):
        # Division could raise ZeroDivisionError unless divisor is non-zero literal; skip Div to stay conservative
        return is_pure_expression(expr.left) and is_pure_expression(expr.right)
    if isinstance(expr, ast.BoolOp):
        return all(is_pure_expression(v) for v in expr.values)
    if isinstance(expr, ast.Compare):
        return is_pure_expression(expr.left) and all(is_pure_expression(c) for c in expr.comparators)
    if isinstance(expr, ast.IfExp):
        return is_pure_expression(expr.test) and is_pure_expression(expr.body) and is_pure_expression(expr.orelse)
    if isinstance(expr, ast.Lambda):
        return True
    if isinstance(expr, ast.JoinedStr):
        return all(is_pure_expression(v) for v in expr.values)
    if isinstance(expr, ast.FormattedValue):
        return is_pure_expression(expr.value)
    return False


def _collect_func_scope_info(func_node: FunctionNode) -> Tuple[Set[str], Set[str], bool]:
    """
    Inside a function, collect:
    - names read (Load/Del) anywhere inside the function (including nested functions)
    - names declared global/nonlocal
    - whether dynamic locals()/eval()/exec() is used
    """
    loaded: Set[str] = set()
    non_local_names: Set[str] = set()
    has_dynamic = False

    for child in func_node.body:
        for node in ast.walk(child):
            if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Load, ast.Del)):
                loaded.add(node.id)
            elif isinstance(node, (ast.Global, ast.Nonlocal)):
                non_local_names.update(node.names)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id in {"locals", "eval", "exec"}:
                    has_dynamic = True

    return loaded, non_local_names, has_dynamic


def find_unused_variables_in_function(func_node: FunctionNode) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Find unused local variable assignments in a function.
    Returns (removable_vars, skipped_vars).
    """
    loaded, non_local_names, has_dynamic = _collect_func_scope_info(func_node)
    removable: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []

    # Count how many times each local target is assigned (if assigned multiple times, still unused if never loaded)
    def _scan_stmts(stmts: List[ast.stmt]) -> None:
        for stmt in stmts:
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                var_name = stmt.targets[0].id
                if not var_name.startswith("_") and var_name not in non_local_names and var_name not in loaded:
                    info = {
                        "name": var_name,
                        "line_start": stmt.lineno,
                        "line_end": getattr(stmt, "end_lineno", stmt.lineno),
                        "function": func_node.name,
                        "node": stmt,
                    }
                    if has_dynamic:
                        skipped.append({**info, "reason": "Function uses locals()/eval()/exec()."})
                    elif not is_pure_expression(stmt.value):
                        skipped.append(
                            {
                                **info,
                                "reason": f"Assignment to unused variable '{var_name}' may have side effects on the right-hand side.",
                            }
                        )
                    else:
                        removable.append(info)
            elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value is not None:
                var_name = stmt.target.id
                if not var_name.startswith("_") and var_name not in non_local_names and var_name not in loaded:
                    info = {
                        "name": var_name,
                        "line_start": stmt.lineno,
                        "line_end": getattr(stmt, "end_lineno", stmt.lineno),
                        "function": func_node.name,
                        "node": stmt,
                    }
                    if has_dynamic:
                        skipped.append({**info, "reason": "Function uses locals()/eval()/exec()."})
                    elif not is_pure_expression(stmt.value):
                        skipped.append(
                            {
                                **info,
                                "reason": f"Assignment to unused variable '{var_name}' may have side effects on the right-hand side.",
                            }
                        )
                    else:
                        removable.append(info)

            # Recurse into control flow blocks (not nested functions, which are handled separately)
            if isinstance(stmt, (ast.If, ast.For, ast.AsyncFor, ast.While)):
                _scan_stmts(stmt.body)
                _scan_stmts(stmt.orelse)
            elif isinstance(stmt, (ast.With, ast.AsyncWith)):
                _scan_stmts(stmt.body)
            elif isinstance(stmt, ast.Try):
                _scan_stmts(stmt.body)
                for h in stmt.handlers:
                    _scan_stmts(h.body)
                _scan_stmts(stmt.orelse)
                _scan_stmts(stmt.finalbody)

    _scan_stmts(func_node.body)
    return removable, skipped


def find_unreachable_blocks(tree: ast.AST) -> List[Dict[str, Any]]:
    """Detect statements appearing after return/raise/break/continue within the same block."""
    findings: List[Dict[str, Any]] = []
    terminators = (ast.Return, ast.Raise, ast.Break, ast.Continue)

    def _scan_body(stmts: List[ast.stmt]) -> None:
        terminated_at: Optional[ast.stmt] = None
        for stmt in stmts:
            if terminated_at is not None:
                if not isinstance(stmt, (ast.Global, ast.Nonlocal)):
                    findings.append({
                        "line_start": stmt.lineno,
                        "line_end": getattr(stmt, "end_lineno", stmt.lineno),
                        "after_line": terminated_at.lineno,
                        "terminator": type(terminated_at).__name__.lower(),
                    })
                continue

            if isinstance(stmt, terminators):
                terminated_at = stmt

            # Recurse into nested suites of this statement
            for child_body_name in ("body", "orelse", "finalbody"):
                sub = getattr(stmt, child_body_name, None)
                if isinstance(sub, list) and sub:
                    _scan_body(sub)
            if isinstance(stmt, ast.Try):
                for handler in stmt.handlers:
                    _scan_body(handler.body)
            if isinstance(stmt, ast.Match):
                for case in stmt.cases:
                    _scan_body(case.body)

    if isinstance(tree, ast.Module):
        _scan_body(tree.body)
    return findings


def _is_mutable_default(node: ast.AST) -> bool:
    if isinstance(node, (ast.List, ast.Dict, ast.Set)):
        return True
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        if node.func.id in {"list", "dict", "set"} and not node.args and not node.keywords:
            return True
    return False


def _has_docstring(node: Union[ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module]) -> bool:
    return (
        bool(node.body)
        and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Constant)
        and isinstance(node.body[0].value.value, str)
    )


def analyze_python_source(source_code: str, file_name: str = "snippet.py", language: str = "python") -> AnalyzeResponse:
    """Perform comprehensive AST analysis on Python source code."""
    norm_lang = validate_language_and_size(source_code, file_name, language)
    loc, sloc, blank_lines, comment_lines = compute_raw_line_counts(source_code)
    size_bytes = len(source_code.encode("utf-8"))

    file_info = FileInfo(
        file_name=file_name,
        language=norm_lang,
        lines_of_code=loc,
        sloc=sloc,
        blank_lines=blank_lines,
        comment_lines=comment_lines,
        size_bytes=size_bytes,
    )

    try:
        tree = ast.parse(source_code, filename=file_name)
    except SyntaxError as exc:
        line_no = exc.lineno or 1
        col_no = exc.offset
        issue = CodeIssue(
            rule_id="SYNTAX_ERROR",
            category="syntax",
            severity="high",
            message=f"SyntaxError: {exc.msg}",
            line_start=line_no,
            line_end=line_no,
            column=col_no,
            suggestion="Fix the Python syntax error before refactoring or validation.",
        )
        metrics = compute_code_metrics(source_code, tree=None)
        return AnalyzeResponse(
            status="syntax_error",
            syntax_valid=False,
            file_info=file_info,
            issues=[issue],
            metrics=metrics,
            structure=CodeStructure(),
            suggestions=[],
            summary=f"Syntax error detected in '{file_name}' at line {line_no}: {exc.msg}.",
        )

    issues: List[CodeIssue] = []
    suggestions: List[ImprovementSuggestion] = []
    comp_map = compute_complexity_map(source_code)

    # 1. Structure extraction: imports, classes, functions
    import_strings: List[str] = []
    for stmt in ast.walk(tree):
        if isinstance(stmt, ast.Import):
            for alias in stmt.names:
                import_strings.append(f"import {alias.name}" + (f" as {alias.asname}" if alias.asname else ""))
        elif isinstance(stmt, ast.ImportFrom):
            names_str = ", ".join(
                f"{a.name}" + (f" as {a.asname}" if a.asname else "") for a in stmt.names
            )
            import_strings.append(f"from {'.' * stmt.level}{stmt.module or ''} import {names_str}")

    classes: List[ClassInfo] = []
    functions: List[FunctionInfo] = []
    all_func_records: List[Dict[str, Any]] = []

    def _visit_structure(body: List[ast.stmt], class_prefix: str = "") -> None:
        for node in body:
            if isinstance(node, ast.ClassDef):
                method_names = [
                    m.name for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))
                ]
                bases = [ast.unparse(b) for b in node.bases]
                classes.append(
                    ClassInfo(
                        name=node.name,
                        line_start=node.lineno,
                        line_end=getattr(node, "end_lineno", node.lineno),
                        bases=bases,
                        methods=method_names,
                        has_docstring=_has_docstring(node),
                    )
                )
                _visit_structure(node.body, class_prefix=f"{class_prefix}{node.name}.")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                end_line = getattr(node, "end_lineno", node.lineno)
                line_count = end_line - node.lineno + 1
                params = [a.arg for a in (node.args.posonlyargs + node.args.args + node.args.kwonlyargs)]
                param_count = count_function_parameters(node)
                cc = comp_map.get((node.name, node.lineno), 1)
                nesting = calculate_deep_nesting(node)
                qual_name = f"{class_prefix}{node.name}"

                functions.append(
                    FunctionInfo(
                        name=node.name,
                        qualified_name=qual_name,
                        is_async=isinstance(node, ast.AsyncFunctionDef),
                        line_start=node.lineno,
                        line_end=end_line,
                        line_count=line_count,
                        parameter_count=param_count,
                        parameters=params,
                        complexity=cc,
                        nesting_depth=nesting,
                        has_docstring=_has_docstring(node),
                    )
                )

                all_func_records.append({
                    "name": node.name,
                    "file": file_name,
                    "line_start": node.lineno,
                    "line_end": end_line,
                    "line_count": line_count,
                    "complexity": cc,
                    "norm_dump": normalize_function_ast(node),
                })
                _visit_structure(node.body, class_prefix=f"{qual_name}.")

    _visit_structure(tree.body)

    # 2. Unused imports
    unused_imports, skipped_imports = find_unused_imports(tree)
    for b in unused_imports:
        issues.append(
            CodeIssue(
                rule_id="UNUSED_IMPORT",
                category="unused_code",
                severity="low",
                message=f"Imported symbol '{b.bound_name}' ({b.full_name}) is never used.",
                line_start=b.line_start,
                line_end=b.line_end,
                symbol=b.bound_name,
                suggestion=f"Remove unused import '{b.bound_name}'.",
            )
        )
        suggestions.append(
            ImprovementSuggestion(
                operation="remove_unused_imports",
                title=f"Remove unused import '{b.bound_name}'",
                description=f"Remove unused import '{b.full_name}' on line {b.line_start}.",
                priority="low",
                line_start=b.line_start,
                line_end=b.line_end,
            )
        )
    for b, reason in skipped_imports:
        if b.is_wildcard:
            issues.append(
                CodeIssue(
                    rule_id="WILDCARD_IMPORT",
                    category="maintainability",
                    severity="medium",
                    message=f"Wildcard import '{b.full_name}' obscures namespace and prevents static dependency tracking.",
                    line_start=b.line_start,
                    line_end=b.line_end,
                    symbol=b.full_name,
                    suggestion="Replace wildcard import with explicit symbol imports.",
                )
            )

    # 3. Function-level smells (complexity, length, parameters, nesting, unused vars, mutable defaults)
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        start_line = node.lineno
        end_line = getattr(node, "end_lineno", start_line)
        line_count = end_line - start_line + 1
        cc = comp_map.get((node.name, start_line), 1)
        param_count = count_function_parameters(node)
        nesting = calculate_deep_nesting(node)

        if line_count > CONFIG["long_function_threshold"]:
            diff = line_count - CONFIG["long_function_threshold"]
            sev = "high" if diff > 40 else ("medium" if diff > 15 else "low")
            issues.append(
                CodeIssue(
                    rule_id="LONG_FUNCTION",
                    category="structure",
                    severity=sev,
                    message=f"Function '{node.name}' is {line_count} lines long (threshold: {CONFIG['long_function_threshold']}).",
                    line_start=start_line,
                    line_end=end_line,
                    symbol=node.name,
                    suggestion="Decompose into smaller single-responsibility helper functions.",
                )
            )

        if cc > CONFIG["high_complexity_threshold"]:
            diff = cc - CONFIG["high_complexity_threshold"]
            sev = "high" if diff > 10 else ("medium" if diff > 4 else "low")
            issues.append(
                CodeIssue(
                    rule_id="HIGH_COMPLEXITY",
                    category="complexity",
                    severity=sev,
                    message=f"Function '{node.name}' has cyclomatic complexity {cc} (threshold: {CONFIG['high_complexity_threshold']}).",
                    line_start=start_line,
                    line_end=end_line,
                    symbol=node.name,
                    suggestion="Simplify conditional branches, flatten nested blocks, or introduce guard clauses.",
                )
            )
            suggestions.append(
                ImprovementSuggestion(
                    operation="flatten_nested_conditionals",
                    title=f"Reduce complexity in '{node.name}'",
                    description="Flatten nested conditionals and simplify boolean logic.",
                    priority=sev,
                    line_start=start_line,
                    line_end=end_line,
                )
            )

        if param_count > CONFIG["too_many_parameters_threshold"]:
            diff = param_count - CONFIG["too_many_parameters_threshold"]
            sev = "high" if diff > 4 else ("medium" if diff > 2 else "low")
            issues.append(
                CodeIssue(
                    rule_id="TOO_MANY_PARAMETERS",
                    category="structure",
                    severity=sev,
                    message=f"Function '{node.name}' accepts {param_count} parameters (threshold: {CONFIG['too_many_parameters_threshold']}).",
                    line_start=start_line,
                    line_end=end_line,
                    symbol=node.name,
                    suggestion="Group related parameters into a dataclass or configuration object.",
                )
            )

        if nesting > CONFIG["deep_nesting_threshold"]:
            diff = nesting - CONFIG["deep_nesting_threshold"]
            sev = "high" if diff > 2 else ("medium" if diff > 1 else "low")
            issues.append(
                CodeIssue(
                    rule_id="DEEP_NESTING",
                    category="complexity",
                    severity=sev,
                    message=f"Function '{node.name}' has nesting depth {nesting} (threshold: {CONFIG['deep_nesting_threshold']}).",
                    line_start=start_line,
                    line_end=end_line,
                    symbol=node.name,
                    suggestion="Flatten nested control flow using guard clauses and early returns.",
                )
            )
            suggestions.append(
                ImprovementSuggestion(
                    operation="flatten_nested_conditionals",
                    title=f"Flatten deep nesting in '{node.name}'",
                    description=f"Nesting depth is {nesting}; apply guard clauses or merge nested conditionals.",
                    priority=sev,
                    line_start=start_line,
                    line_end=end_line,
                )
            )

        # Unused local variables
        rem_vars, skip_vars = find_unused_variables_in_function(node)
        for v in rem_vars:
            issues.append(
                CodeIssue(
                    rule_id="UNUSED_VARIABLE",
                    category="unused_code",
                    severity="low",
                    message=f"Local variable '{v['name']}' in '{node.name}' is assigned but never used.",
                    line_start=v["line_start"],
                    line_end=v["line_end"],
                    symbol=v["name"],
                    suggestion=f"Remove unused variable '{v['name']}'.",
                )
            )
            suggestions.append(
                ImprovementSuggestion(
                    operation="remove_unused_variables",
                    title=f"Remove unused variable '{v['name']}'",
                    description=f"Variable '{v['name']}' in '{node.name}' is never read.",
                    priority="low",
                    line_start=v["line_start"],
                    line_end=v["line_end"],
                )
            )
        for v in skip_vars:
            issues.append(
                CodeIssue(
                    rule_id="UNUSED_VARIABLE",
                    category="unused_code",
                    severity="low",
                    message=f"Local variable '{v['name']}' in '{node.name}' is never read ({v['reason']}).",
                    line_start=v["line_start"],
                    line_end=v["line_end"],
                    symbol=v["name"],
                    suggestion="Inspect for unintended side effects before removing.",
                )
            )

        # Mutable default arguments
        all_defaults = list(node.args.defaults) + [d for d in node.args.kw_defaults if d is not None]
        for default_node in all_defaults:
            if _is_mutable_default(default_node):
                issues.append(
                    CodeIssue(
                        rule_id="MUTABLE_DEFAULT_ARG",
                        category="bug_risk",
                        severity="high",
                        message=f"Function '{node.name}' uses a mutable default argument ({ast.unparse(default_node)}).",
                        line_start=start_line,
                        line_end=start_line,
                        symbol=node.name,
                        suggestion="Use None as the default value and initialize the mutable container inside the function.",
                    )
                )
                suggestions.append(
                    ImprovementSuggestion(
                        operation="fix_mutable_default_arguments",
                        title=f"Replace mutable default in '{node.name}'",
                        description="Replace mutable default argument with None and initialize inside function body.",
                        priority="high",
                        line_start=start_line,
                        line_end=start_line,
                    )
                )

    # 4. Unreachable code, bare except, redundant booleans, redundant pass
    for dead in find_unreachable_blocks(tree):
        issues.append(
            CodeIssue(
                rule_id="UNREACHABLE_CODE",
                category="dead_code",
                severity="medium",
                message=f"Unreachable statement at line {dead['line_start']} after '{dead['terminator']}' on line {dead['after_line']}.",
                line_start=dead["line_start"],
                line_end=dead["line_end"],
                suggestion="Remove unreachable dead code.",
            )
        )
        suggestions.append(
            ImprovementSuggestion(
                operation="remove_unreachable_code",
                title="Remove unreachable code",
                description=f"Statements starting at line {dead['line_start']} can never execute.",
                priority="medium",
                line_start=dead["line_start"],
                line_end=dead["line_end"],
            )
        )

    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler) and node.type is None:
            issues.append(
                CodeIssue(
                    rule_id="BARE_EXCEPT",
                    category="error_handling",
                    severity="medium",
                    message="Bare 'except:' catches SystemExit and KeyboardInterrupt along with application errors.",
                    line_start=node.lineno,
                    line_end=getattr(node, "end_lineno", node.lineno),
                    suggestion="Catch specific exception types (e.g., 'except Exception:').",
                )
            )
        elif isinstance(node, ast.If):
            # Detect redundant boolean return if/else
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
                end_l = getattr(node, "end_lineno", node.lineno)
                issues.append(
                    CodeIssue(
                        rule_id="REDUNDANT_BOOLEAN_RETURN",
                        category="readability",
                        severity="low",
                        message="Redundant 'if ...: return True else: return False' pattern.",
                        line_start=node.lineno,
                        line_end=end_l,
                        suggestion="Return the boolean condition directly.",
                    )
                )
                suggestions.append(
                    ImprovementSuggestion(
                        operation="simplify_boolean_expressions",
                        title="Simplify redundant boolean return",
                        description=f"Collapse if/else boolean return at lines {node.lineno}-{end_l} into a direct return.",
                        priority="low",
                        line_start=node.lineno,
                        line_end=end_l,
                    )
                )
            # Detect nested single if without else
            elif (
                not node.orelse
                and len(node.body) == 1
                and isinstance(node.body[0], ast.If)
                and not node.body[0].orelse
            ):
                end_l = getattr(node, "end_lineno", node.lineno)
                issues.append(
                    CodeIssue(
                        rule_id="COLLAPSIBLE_NESTED_IF",
                        category="complexity",
                        severity="low",
                        message="Nested 'if' statements without 'else' can be combined with 'and'.",
                        line_start=node.lineno,
                        line_end=end_l,
                        suggestion="Merge nested 'if' conditions using 'and'.",
                    )
                )
                suggestions.append(
                    ImprovementSuggestion(
                        operation="flatten_nested_conditionals",
                        title="Combine nested if statements",
                        description=f"Merge nested if statements starting at line {node.lineno}.",
                        priority="low",
                        line_start=node.lineno,
                        line_end=end_l,
                    )
                )
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            if isinstance(node.operand, ast.UnaryOp) and isinstance(node.operand.op, ast.Not):
                issues.append(
                    CodeIssue(
                        rule_id="DOUBLE_NEGATION",
                        category="readability",
                        severity="low",
                        message="Double boolean negation ('not not ...') reduces readability.",
                        line_start=node.lineno,
                        line_end=getattr(node, "end_lineno", node.lineno),
                        suggestion="Simplify double negation.",
                    )
                )
                suggestions.append(
                    ImprovementSuggestion(
                        operation="simplify_boolean_expressions",
                        title="Simplify double negation",
                        description=f"Simplify 'not not' expression at line {node.lineno}.",
                        priority="low",
                        line_start=node.lineno,
                        line_end=getattr(node, "end_lineno", node.lineno),
                    )
                )

    # 5. Intra-file duplicate functions via existing backend.analyzer.detect_duplicates
    dup_smells, duplicate_lines = detect_duplicates(all_func_records)
    for d in dup_smells:
        issues.append(
            CodeIssue(
                rule_id="DUPLICATE_CODE",
                category="duplication",
                severity=d.severity.value,
                message=d.description,
                line_start=d.line_start,
                line_end=d.line_end,
                symbol=d.function_name,
                suggestion="Extract shared logic into a single reusable helper function.",
            )
        )
    if dup_smells:
        suggestions.append(
            ImprovementSuggestion(
                operation="extract_duplicate_functions",
                title="Deduplicate structurally identical functions",
                description="Extract shared logic from duplicate functions into a common helper.",
                priority="medium",
                line_start=dup_smells[0].line_start,
                line_end=dup_smells[0].line_end,
            )
        )

    metrics = compute_code_metrics(source_code, tree=tree, duplicate_lines=duplicate_lines)

    # Deduplicate suggestions by (operation, line_start, title)
    seen_sug = set()
    unique_suggestions: List[ImprovementSuggestion] = []
    for s in suggestions:
        key = (s.operation, s.line_start, s.title)
        if key not in seen_sug:
            seen_sug.add(key)
            unique_suggestions.append(s)

    summary = (
        f"Analyzed '{file_name}' ({norm_lang}): {metrics.lines_of_code} lines, "
        f"{metrics.function_count} function(s), {metrics.class_count} class(es), "
        f"average complexity {metrics.avg_complexity}, detected {len(issues)} issue(s)."
    )

    return AnalyzeResponse(
        status="completed",
        syntax_valid=True,
        file_info=file_info,
        issues=issues,
        metrics=metrics,
        structure=CodeStructure(imports=import_strings, classes=classes, functions=functions),
        suggestions=unique_suggestions,
        summary=summary,
    )
