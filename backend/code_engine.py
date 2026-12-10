import ast
import copy
from collections import Counter
from typing import Any, Iterable


SUPPORTED_LANGUAGE = "python"
MAX_SOURCE_CHARS = 500_000
MAX_REPOSITORY_CHARS = 2_000_000
MAX_REPOSITORY_FILES = 500


def normalize_language(language: str) -> str:
    value = (language or "").strip().lower()
    aliases = {"py": "python", "python3": "python", "py3": "python"}
    return aliases.get(value, value)


def syntax_error(source: str, filename: str = "<source>") -> dict[str, Any] | None:
    try:
        ast.parse(source, filename=filename)
        return None
    except SyntaxError as exc:
        return {
            "line": exc.lineno,
            "column": exc.offset,
            "message": exc.msg,
            "text": exc.text.strip() if exc.text else None,
        }


class LoadedNameCollector(ast.NodeVisitor):
    def __init__(self) -> None:
        self.names: set[str] = set()

    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, ast.Load):
            self.names.add(node.id)
        self.generic_visit(node)


def collect_loaded_names(tree: ast.AST) -> set[str]:
    collector = LoadedNameCollector()
    collector.visit(tree)
    return collector.names


def calculate_nesting(node: ast.AST) -> int:
    deepest = 0

    def walk(current: ast.AST, depth: int) -> None:
        nonlocal deepest
        if isinstance(current, (ast.If, ast.For, ast.AsyncFor, ast.While,
                                ast.Try, ast.With, ast.AsyncWith, ast.Match)):
            depth += 1
            deepest = max(deepest, depth)
        for child in ast.iter_child_nodes(current):
            walk(child, depth)

    walk(node, 0)
    return deepest


def cyclomatic_complexity(tree: ast.AST) -> int:
    decision_nodes = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try,
                      ast.IfExp, ast.comprehension, ast.Match)
    count = 1
    for node in ast.walk(tree):
        if isinstance(node, decision_nodes):
            count += len(node.cases) if isinstance(node, ast.Match) else 1
    return count


def analyze_source(source: str, filename: str = "<source>", language: str = "python") -> dict[str, Any]:
    lang = normalize_language(language)
    if lang != SUPPORTED_LANGUAGE:
        return {
            "status": "unsupported",
            "language": lang,
            "issues": [{
                "type": "unsupported_language",
                "severity": "high",
                "line": None,
                "message": f"Language '{language}' is not supported. Only Python is implemented.",
            }],
            "file": {"name": filename, "language": lang, "size_bytes": len(source.encode("utf-8"))},
            "metrics": {},
            "suggestions": [],
            "summary": f"Unsupported language: {language}",
            "syntax": {"valid": False, "errors": [{"message": "Unsupported language"}]},
        }

    if not source.strip():
        return {
            "status": "invalid",
            "language": "python",
            "issues": [{
                "type": "empty_source",
                "severity": "high",
                "line": None,
                "message": "Source code is empty.",
            }],
            "file": {"name": filename, "language": "python", "size_bytes": len(source.encode("utf-8"))},
            "metrics": {},
            "suggestions": ["Provide at least one Python statement."],
            "summary": "No source code was supplied.",
            "syntax": {"valid": False, "errors": [{"message": "Source code is empty"}]},
        }

    parse_error = syntax_error(source, filename)
    if parse_error:
        return {
            "status": "invalid",
            "language": "python",
            "issues": [{
                "type": "syntax_error",
                "severity": "high",
                "line": parse_error["line"],
                "column": parse_error["column"],
                "message": parse_error["message"],
            }],
            "file": {"name": filename, "language": "python", "size_bytes": len(source.encode("utf-8"))},
            "metrics": {
                "lines": len(source.splitlines()),
                "characters": len(source),
            },
            "suggestions": ["Fix the reported syntax error and run analysis again."],
            "summary": f"Python syntax validation failed at line {parse_error['line']}.",
            "syntax": {"valid": False, "errors": [parse_error]},
        }

    tree = ast.parse(source, filename=filename)
    loaded = collect_loaded_names(tree)
    issues: list[dict[str, Any]] = []
    suggestions: list[str] = []

    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                local_name = alias.asname or alias.name.split(".")[0]
                if local_name not in loaded:
                    issues.append({
                        "type": "unused_import",
                        "severity": "medium",
                        "line": node.lineno,
                        "message": f"Unused import '{alias.name}'.",
                        "symbol": alias.name,
                    })
                    suggestions.append(f"Remove unused import '{alias.name}'.")
        elif isinstance(node, ast.ImportFrom):
            if node.module == "__future__":
                continue
            for alias in node.names:
                if alias.name == "*":
                    continue
                local_name = alias.asname or alias.name
                if local_name not in loaded:
                    issues.append({
                        "type": "unused_import",
                        "severity": "medium",
                        "line": node.lineno,
                        "message": f"Unused import '{alias.name}' from '{node.module or ''}'.",
                        "symbol": alias.name,
                    })
                    suggestions.append(f"Remove unused import '{alias.name}'.")

    functions = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
    classes = [node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)]

    for func in functions:
        complexity = cyclomatic_complexity(func)
        if complexity > 10:
            issues.append({
                "type": "high_complexity",
                "severity": "high" if complexity > 15 else "medium",
                "line": func.lineno,
                "message": f"Function '{func.name}' has cyclomatic complexity {complexity}.",
                "symbol": func.name,
            })
            suggestions.append(f"Split '{func.name}' or reduce its conditional branches.")

        nesting = calculate_nesting(func)
        if nesting > 3:
            issues.append({
                "type": "deep_nesting",
                "severity": "medium",
                "line": func.lineno,
                "message": f"Function '{func.name}' has nesting depth {nesting}.",
                "symbol": func.name,
            })
            suggestions.append(f"Use guard clauses or extract helpers from '{func.name}'.")

        line_count = (getattr(func, "end_lineno", func.lineno) or func.lineno) - func.lineno + 1
        if line_count > 40:
            issues.append({
                "type": "long_function",
                "severity": "medium",
                "line": func.lineno,
                "message": f"Function '{func.name}' spans {line_count} lines.",
                "symbol": func.name,
            })
            suggestions.append(f"Extract cohesive parts of '{func.name}' into helper functions.")

        locals_loaded = collect_loaded_names(ast.Module(body=func.body, type_ignores=[]))
        for stmt in func.body:
            if isinstance(stmt, ast.Assign):
                targets = [target.id for target in stmt.targets if isinstance(target, ast.Name)]
                unused = [name for name in targets if name not in locals_loaded and name not in {"_"}]
                for name in unused:
                    if is_safe_assignment_rhs(stmt.value):
                        issues.append({
                            "type": "unused_variable",
                            "severity": "low",
                            "line": stmt.lineno,
                            "message": f"Local variable '{name}' is assigned but never used.",
                            "symbol": name,
                        })
                        suggestions.append(f"Remove unused local variable '{name}' if it has no side effects.")

    normalized_functions: dict[str, list[str]] = {}
    for func in functions:
        clone = copy.deepcopy(func)
        clone.name = "<function>"
        normalized = ast.dump(clone, include_attributes=False)
        normalized_functions.setdefault(normalized, []).append(func.name)
    duplicate_names = [names for names in normalized_functions.values() if len(names) > 1]
    if duplicate_names:
        for names in duplicate_names:
            issues.append({
                "type": "duplicate_code",
                "severity": "medium",
                "line": None,
                "message": f"Duplicate function structures detected: {', '.join(names)}.",
            })
            suggestions.append("Extract shared logic from duplicate functions.")

    complexity_values = [cyclomatic_complexity(func) for func in functions]
    metrics = {
        "lines": len(source.splitlines()),
        "characters": len(source),
        "function_count": len(functions),
        "class_count": len(classes),
        "import_count": sum(isinstance(node, (ast.Import, ast.ImportFrom)) for node in tree.body),
        "average_complexity": round(sum(complexity_values) / len(complexity_values), 2) if complexity_values else 1.0,
        "max_complexity": max(complexity_values) if complexity_values else 1,
        "maximum_nesting_depth": max((calculate_nesting(func) for func in functions), default=0),
    }

    severity_counts = Counter(issue["severity"] for issue in issues)
    status = "analyzed" if not issues else "issues_found"
    return {
        "status": status,
        "language": "python",
        "issues": issues,
        "file": {"name": filename, "language": "python", "size_bytes": len(source.encode("utf-8"))},
        "metrics": metrics,
        "suggestions": list(dict.fromkeys(suggestions)),
        "summary": f"Analyzed {len(functions)} functions and {len(classes)} classes; found {len(issues)} issue(s).",
        "syntax": {"valid": True, "errors": []},
        "_severity_counts": dict(severity_counts),
    }


def is_safe_assignment_rhs(node: ast.AST) -> bool:
    return isinstance(node, (ast.Constant, ast.Name, ast.List, ast.Tuple, ast.Dict, ast.Set))


class SafePythonTransformer(ast.NodeTransformer):
    def __init__(self, operations: set[str]) -> None:
        self.operations = operations
        self.modifications: list[dict[str, str]] = []

    def visit_Import(self, node: ast.Import) -> ast.AST | list[ast.AST] | None:
        if "remove_unused_imports" not in self.operations:
            return node
        loaded = getattr(self, "_loaded_names", set())
        kept = []
        for alias in node.names:
            local_name = alias.asname or alias.name.split(".")[0]
            if local_name in loaded:
                kept.append(alias)
            else:
                self.modifications.append({
                    "operation": "remove_unused_imports",
                    "description": f"Removed unused import '{alias.name}'.",
                    "reason": "The imported name is not loaded anywhere in the module.",
                })
        if kept:
            node.names = kept
            return node
        return None

    def visit_ImportFrom(self, node: ast.ImportFrom) -> ast.AST | list[ast.AST] | None:
        if "remove_unused_imports" not in self.operations or node.module == "__future__":
            return node
        loaded = getattr(self, "_loaded_names", set())
        kept = []
        for alias in node.names:
            if alias.name == "*":
                kept.append(alias)
                continue
            local_name = alias.asname or alias.name
            if local_name in loaded:
                kept.append(alias)
            else:
                self.modifications.append({
                    "operation": "remove_unused_imports",
                    "description": f"Removed unused import '{alias.name}' from '{node.module or ''}'.",
                    "reason": "The imported name is not loaded anywhere in the module.",
                })
        if kept:
            node.names = kept
            return node
        return None

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        node = self._transform_function(node)
        return self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
        node = self._transform_function(node)
        return self.generic_visit(node)

    def _transform_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> ast.AST:
        if "remove_unused_variables" not in self.operations:
            return node
        loaded = collect_loaded_names(ast.Module(body=node.body, type_ignores=[]))
        kept_body = []
        for stmt in node.body:
            if isinstance(stmt, ast.Assign):
                targets = [target.id for target in stmt.targets if isinstance(target, ast.Name)]
                if targets and all(name not in loaded and name != "_" for name in targets) and is_safe_assignment_rhs(stmt.value):
                    names = ", ".join(targets)
                    self.modifications.append({
                        "operation": "remove_unused_variables",
                        "description": f"Removed unused local assignment '{names}'.",
                        "reason": "The assigned names are never loaded and the right-hand side has no obvious side effects.",
                    })
                    continue
            kept_body.append(stmt)
        node.body = kept_body or [ast.Pass()]
        return node

    def visit_If(self, node: ast.If) -> ast.AST:
        if "simplify_constant_conditions" in self.operations and isinstance(node.test, ast.Constant):
            if node.test.value:
                self.modifications.append({
                    "operation": "simplify_constant_conditions",
                    "description": "Replaced an always-true if condition with its body.",
                    "reason": "The condition can only evaluate to True.",
                })
                return node.body
            self.modifications.append({
                "operation": "simplify_constant_conditions",
                "description": "Replaced an always-false if condition with its else body.",
                "reason": "The condition can only evaluate to False.",
            })
            return node.orelse
        return self.generic_visit(node)


def refactor_source(source: str, filename: str = "<source>", language: str = "python",
                    operations: Iterable[str] | None = None) -> dict[str, Any]:
    lang = normalize_language(language)
    if lang != SUPPORTED_LANGUAGE:
        return {
            "status": "unsupported",
            "original_source": source,
            "refactored_source": source,
            "modifications": [],
            "skipped": [{"operation": "*", "reason": f"Language '{language}' is not supported."}],
            "validation": {"valid": False, "errors": [{"message": "Unsupported language"}]},
        }
    parse_error = syntax_error(source, filename)
    if parse_error:
        return {
            "status": "invalid",
            "original_source": source,
            "refactored_source": source,
            "modifications": [],
            "skipped": [{"operation": "*", "reason": "Cannot transform invalid Python syntax."}],
            "validation": {"valid": False, "errors": [parse_error]},
        }

    requested = set(operations or [
        "remove_unused_imports",
        "remove_unused_variables",
        "simplify_constant_conditions",
    ])
    supported = {
        "remove_unused_imports",
        "remove_unused_variables",
        "simplify_constant_conditions",
    }
    unsupported = sorted(requested - supported)
    transformer = SafePythonTransformer(requested & supported)
    tree = ast.parse(source, filename=filename)
    transformer._loaded_names = collect_loaded_names(tree)
    transformed = transformer.visit(tree)
    ast.fix_missing_locations(transformed)
    refactored = ast.unparse(transformed) + "\n"

    validation_error = syntax_error(refactored, filename)
    if validation_error:
        refactored = source
        transformer.modifications = []

    return {
        "status": "refactored" if refactored != source and transformer.modifications else "no_safe_changes",
        "original_source": source,
        "refactored_source": refactored,
        "modifications": transformer.modifications,
        "skipped": [{"operation": op, "reason": "This operation is not implemented for Python."}
                    for op in unsupported],
        "validation": {"valid": validation_error is None, "errors": [] if validation_error is None else [validation_error]},
    }


def validate_source(original: str | None, refactored: str, language: str = "python") -> dict[str, Any]:
    lang = normalize_language(language)
    if lang != SUPPORTED_LANGUAGE:
        return {
            "status": "unsupported",
            "valid": False,
            "syntax": {"valid": False, "errors": [{"message": "Unsupported language"}]},
            "errors": ["Only Python is supported."],
            "warnings": [],
            "summary": f"Unsupported language: {language}",
            "verification": {"performed": False, "reason": "Structural verification is unavailable."},
        }

    refactor_error = syntax_error(refactored)
    errors = []
    warnings = []
    if refactor_error:
        errors.append(f"Refactored code syntax error at line {refactor_error['line']}: {refactor_error['message']}")

    verification = {"performed": False, "reason": "No original code supplied."}
    if original is not None:
        original_error = syntax_error(original)
        if original_error:
            warnings.append(f"Original code has a syntax error at line {original_error['line']}: {original_error['message']}")
        elif not refactor_error:
            original_tree = ast.parse(original)
            refactored_tree = ast.parse(refactored)
            original_api = structural_api(original_tree)
            refactored_api = structural_api(refactored_tree)
            missing = [
                item for item in original_api
                if item not in refactored_api
            ]
            verification = {
                "performed": True,
                "original_structural_properties": original_api,
                "refactored_structural_properties": refactored_api,
                "missing_original_properties": missing,
                "preserved": not missing,
            }
            if missing:
                warnings.append("Some original function or class signatures are missing from the refactored code.")

    valid = not refactor_error and bool(refactored.strip())
    return {
        "status": "valid" if valid and not errors else "invalid",
        "valid": valid,
        "syntax": {"valid": not refactor_error and bool(refactored.strip()),
                   "errors": [] if not refactor_error and refactored.strip() else ([refactor_error] if refactor_error else [{"message": "Refactored code is empty"}])},
        "errors": errors,
        "warnings": warnings,
        "summary": "Refactored source is syntactically valid." if valid else "Refactored source failed validation.",
        "verification": verification,
    }


def structural_api(tree: ast.AST) -> list[dict[str, Any]]:
    properties: list[dict[str, Any]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            properties.append({
                "kind": "function",
                "name": node.name,
                "positional_args": len(node.args.posonlyargs) + len(node.args.args),
                "keyword_args": len(node.args.kwonlyargs),
            })
        elif isinstance(node, ast.AsyncFunctionDef):
            properties.append({
                "kind": "async_function",
                "name": node.name,
                "positional_args": len(node.args.posonlyargs) + len(node.args.args),
                "keyword_args": len(node.args.kwonlyargs),
            })
        elif isinstance(node, ast.ClassDef):
            properties.append({"kind": "class", "name": node.name})
    return properties
