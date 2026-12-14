"""AST Code Smell Analyzer for RepoRefine."""

import ast
import copy
from dataclasses import dataclass
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, Union

import radon.complexity as radon_cc
from sqlalchemy.orm import Session

try:
    from .database import get_session
    from .models import Severity, SmellStatus, SmellType
    from .crud import add_smell, add_source_file, save_metrics
except ImportError:
    from backend.database import get_session
    from backend.models import Severity, SmellStatus, SmellType
    from backend.crud import add_smell, add_source_file, save_metrics

logger = logging.getLogger(__name__)

CONFIG: Dict[str, Any] = {
    "long_function_threshold": 40,
    "high_complexity_threshold": 10,
    "too_many_parameters_threshold": 5,
    "deep_nesting_threshold": 3,
    "min_duplicate_lines": 4,
    "ignored_dirs": {
        ".venv",
        "venv",
        "env",
        "__pycache__",
        ".git",
        "node_modules",
        "build",
        "dist",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
    },
}


@dataclass
class DetectedSmell:
    """Internal representation of a detected code smell."""
    file_path: str
    function_name: Optional[str]
    line_start: int
    line_end: int
    smell_type: SmellType
    severity: Severity
    description: str


class ASTNormalizer(ast.NodeTransformer):
    """Normalize an AST function definition to detect structural duplicates."""

    def __init__(self) -> None:
        self.var_map: Dict[str, str] = {}
        self.counter: int = 0

    def _get_var(self, name: str) -> str:
        if name not in self.var_map:
            self.counter += 1
            self.var_map[name] = f"v{self.counter}"
        return self.var_map[name]

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        return self._normalize_func(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
        return self._normalize_func(node)

    def _normalize_func(self, node: Union[ast.FunctionDef, ast.AsyncFunctionDef]) -> ast.AST:
        body = node.body
        # Strip docstring if first statement is a string literal
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, (ast.Constant, ast.Str)):
            body = body[1:]

        norm_args: List[ast.arg] = []
        for a in node.args.args:
            norm_args.append(ast.arg(arg=self._get_var(a.arg), annotation=None))

        transformed_body = [self.visit(stmt) for stmt in body]

        return ast.FunctionDef(
            name="_func",
            args=ast.arguments(
                posonlyargs=[],
                args=norm_args,
                vararg=None,
                kwonlyargs=[],
                kw_defaults=[],
                kwarg=None,
                defaults=[],
            ),
            body=transformed_body,
            decorator_list=[],
            returns=None,
        )

    def visit_Name(self, node: ast.Name) -> ast.AST:
        return ast.Name(id=self._get_var(node.id), ctx=type(node.ctx)())


def normalize_function_ast(node: Union[ast.FunctionDef, ast.AsyncFunctionDef]) -> str:
    """Produce a canonical string dump of a function AST ignoring names and docstrings."""
    try:
        normalizer = ASTNormalizer()
        normalized = normalizer.visit(copy.deepcopy(node))
        return ast.dump(normalized, annotate_fields=False, include_attributes=False)
    except Exception:
        return ""


def find_python_files(folder_path: Union[str, Path]) -> List[Path]:
    """Recursively collect .py files, skipping virtualenvs, caches, builds, and test files."""
    base = Path(folder_path).resolve()
    if not base.exists():
        logger.warning("Target folder does not exist: %s", base)
        return []

    if base.is_file() and base.suffix == ".py":
        return [base]

    collected: List[Path] = []
    ignored_dirs = CONFIG["ignored_dirs"]

    for path in base.rglob("*.py"):
        # Check parent folder parts for ignored folders
        parts = set(path.parts)
        if any(ignored in parts for ignored in ignored_dirs):
            continue

        # Skip test folders and test files
        if "tests" in parts or "test" in parts:
            continue
        filename = path.name.lower()
        if filename.startswith("test_") or filename.endswith("_test.py"):
            continue

        collected.append(path)

    return sorted(collected)


def calculate_deep_nesting(node: Union[ast.FunctionDef, ast.AsyncFunctionDef]) -> int:
    """Calculate maximum control structure nesting depth in a function."""
    nesting_types = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.With, ast.AsyncWith)

    def _walk_depth(stmt: ast.AST, current_depth: int) -> int:
        max_d = current_depth
        for child in ast.iter_child_nodes(stmt):
            if isinstance(child, nesting_types):
                max_d = max(max_d, _walk_depth(child, current_depth + 1))
            elif isinstance(child, ast.stmt):
                max_d = max(max_d, _walk_depth(child, current_depth))
        return max_d

    max_nesting = 0
    for stmt in node.body:
        if isinstance(stmt, nesting_types):
            max_nesting = max(max_nesting, _walk_depth(stmt, 1))
        elif isinstance(stmt, ast.stmt):
            max_nesting = max(max_nesting, _walk_depth(stmt, 0))

    return max_nesting


def count_function_parameters(node: Union[ast.FunctionDef, ast.AsyncFunctionDef]) -> int:
    """Count function parameters, excluding 'self' and 'cls'."""
    args = node.args
    all_args = args.posonlyargs + args.args + args.kwonlyargs
    names = [a.arg for a in all_args]
    if names and names[0] in ("self", "cls"):
        names = names[1:]
    return len(names)


import os


def safe_rel_path(path: Path, root: Path) -> str:
    """Safely compute relative path, handling Windows 8.3 short name aliases."""
    try:
        return str(path.resolve().relative_to(root.resolve())).replace("\\", "/")
    except ValueError:
        try:
            p_real = os.path.realpath(str(path))
            r_real = os.path.realpath(str(root))
            return os.path.relpath(p_real, r_real).replace("\\", "/")
        except Exception:
            return path.name


def analyze_file_smells(
    file_path: Path,
    root_path: Path,
) -> Tuple[List[DetectedSmell], Dict[str, Any]]:
    """Analyze a single Python file for AST smells and return detected smells and stats."""
    smells: List[DetectedSmell] = []
    file_stats: Dict[str, Any] = {
        "rel_path": safe_rel_path(file_path, root_path),
        "lines": 0,
        "ast_parsed": True,
        "error": None,
        "functions": [],
    }

    try:
        source = file_path.read_text(encoding="utf-8")
    except Exception as e:
        logger.error("Could not read file %s: %s", file_path, e)
        file_stats["ast_parsed"] = False
        file_stats["error"] = str(e)
        return smells, file_stats

    file_stats["lines"] = len(source.splitlines())

    try:
        tree = ast.parse(source, filename=str(file_path))
    except SyntaxError as e:
        logger.error("Syntax error parsing %s at line %s: %s", file_path, e.lineno, e.msg)
        file_stats["ast_parsed"] = False
        file_stats["error"] = f"SyntaxError at line {e.lineno}: {e.msg}"
        return smells, file_stats
    except Exception as e:
        logger.error("Error parsing AST for %s: %s", file_path, e)
        file_stats["ast_parsed"] = False
        file_stats["error"] = str(e)
        return smells, file_stats

    # Radon complexity per function/block
    radon_map: Dict[str, int] = {}
    try:
        blocks = radon_cc.cc_visit(source)
        for b in blocks:
            radon_map[b.name] = b.complexity
    except Exception as e:
        logger.debug("Radon complexity failed for %s: %s", file_path, e)

    rel_path_str = file_stats["rel_path"]

    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue

        func_name = node.name
        start_line = node.lineno
        end_line = getattr(node, "end_lineno", start_line)
        line_count = end_line - start_line + 1

        # Complexity
        complexity = radon_map.get(func_name, 1)

        # Record function details for duplicate analysis and metrics
        norm_dump = normalize_function_ast(node)
        file_stats["functions"].append({
            "name": func_name,
            "file": rel_path_str,
            "line_start": start_line,
            "line_end": end_line,
            "line_count": line_count,
            "complexity": complexity,
            "norm_dump": norm_dump,
        })

        # 1. Long Function
        lf_thresh = CONFIG["long_function_threshold"]
        if line_count > lf_thresh:
            diff = line_count - lf_thresh
            severity = Severity.HIGH if diff > 40 else (Severity.MEDIUM if diff > 15 else Severity.LOW)
            smells.append(DetectedSmell(
                file_path=rel_path_str,
                function_name=func_name,
                line_start=start_line,
                line_end=end_line,
                smell_type=SmellType.LONG_FUNCTION,
                severity=severity,
                description=(
                    f"Function '{func_name}' has {line_count} lines (threshold: {lf_thresh}). "
                    f"Decompose into smaller helper functions."
                ),
            ))

        # 2. High Complexity
        cc_thresh = CONFIG["high_complexity_threshold"]
        if complexity > cc_thresh:
            diff = complexity - cc_thresh
            severity = Severity.HIGH if diff > 10 else (Severity.MEDIUM if diff > 4 else Severity.LOW)
            smells.append(DetectedSmell(
                file_path=rel_path_str,
                function_name=func_name,
                line_start=start_line,
                line_end=end_line,
                smell_type=SmellType.HIGH_COMPLEXITY,
                severity=severity,
                description=(
                    f"Function '{func_name}' has cyclomatic complexity of {complexity} (threshold: {cc_thresh}). "
                    f"Simplify conditional branching and use guard clauses."
                ),
            ))

        # 3. Too Many Parameters
        param_count = count_function_parameters(node)
        param_thresh = CONFIG["too_many_parameters_threshold"]
        if param_count > param_thresh:
            diff = param_count - param_thresh
            severity = Severity.HIGH if diff > 4 else (Severity.MEDIUM if diff > 2 else Severity.LOW)
            smells.append(DetectedSmell(
                file_path=rel_path_str,
                function_name=func_name,
                line_start=start_line,
                line_end=end_line,
                smell_type=SmellType.TOO_MANY_PARAMETERS,
                severity=severity,
                description=(
                    f"Function '{func_name}' accepts {param_count} parameters (threshold: {param_thresh}). "
                    f"Group related arguments into parameter objects."
                ),
            ))

        # 4. Deep Nesting
        nesting_depth = calculate_deep_nesting(node)
        nesting_thresh = CONFIG["deep_nesting_threshold"]
        if nesting_depth > nesting_thresh:
            diff = nesting_depth - nesting_thresh
            severity = Severity.HIGH if diff > 2 else (Severity.MEDIUM if diff > 1 else Severity.LOW)
            smells.append(DetectedSmell(
                file_path=rel_path_str,
                function_name=func_name,
                line_start=start_line,
                line_end=end_line,
                smell_type=SmellType.DEEP_NESTING,
                severity=severity,
                description=(
                    f"Function '{func_name}' has control nesting depth of {nesting_depth} (threshold: {nesting_thresh}). "
                    f"Flatten deeply nested logic using early returns."
                ),
            ))

    return smells, file_stats


def detect_duplicates(all_functions: List[Dict[str, Any]]) -> Tuple[List[DetectedSmell], int]:
    """Group functions by normalized AST dump and identify duplicate code smells."""
    duplicate_smells: List[DetectedSmell] = []
    groups: Dict[str, List[Dict[str, Any]]] = {}
    min_lines = CONFIG["min_duplicate_lines"]

    for fn in all_functions:
        dump_str = fn.get("norm_dump")
        if dump_str and fn["line_count"] >= min_lines:
            groups.setdefault(dump_str, []).append(fn)

    duplicate_line_count = 0

    for dump_str, group in groups.items():
        if len(group) < 2:
            continue

        locs = [f"{g['file']}:{g['name']} (L{g['line_start']}-L{g['line_end']})" for g in group]
        locations_summary = ", ".join(locs)

        # Count duplicate lines (all copies past the first)
        lines_per_copy = group[0]["line_count"]
        duplicate_line_count += lines_per_copy * (len(group) - 1)

        diff = lines_per_copy
        severity = Severity.HIGH if diff > 25 else (Severity.MEDIUM if diff > 10 else Severity.LOW)

        for member in group:
            duplicate_smells.append(DetectedSmell(
                file_path=member["file"],
                function_name=member["name"],
                line_start=member["line_start"],
                line_end=member["line_end"],
                smell_type=SmellType.DUPLICATE_CODE,
                severity=severity,
                description=(
                    f"Function '{member['name']}' has identical structure with {len(group) - 1} other function(s): "
                    f"{locations_summary}. Extract shared logic into a common helper."
                ),
            ))

    return duplicate_smells, duplicate_line_count


def analyze_project(
    project_id: int,
    folder_path: Union[str, Path],
    session: Optional[Session] = None,
) -> Dict[str, Any]:
    """
    Perform complete AST smell analysis on a project folder.

    Records source files and smells in the database, computes baseline metrics,
    and returns a summary dictionary.
    """
    root = Path(folder_path).resolve()
    py_files = find_python_files(root)

    def _execute(sess: Session) -> Dict[str, Any]:
        all_smells: List[DetectedSmell] = []
        all_functions: List[Dict[str, Any]] = []
        total_complexity = 0
        total_functions = 0
        long_function_count = 0

        for file_path in py_files:
            file_smells, stats = analyze_file_smells(file_path, root)
            rel_path = stats["rel_path"]

            # Save source file record
            add_source_file(
                session=sess,
                run_id=project_id,
                file_path=rel_path,
                lines_of_code=stats["lines"],
                ast_parsed=stats["ast_parsed"],
                error_message=stats["error"],
            )

            all_smells.extend(file_smells)
            for fn in stats["functions"]:
                all_functions.append(fn)
                total_complexity += fn["complexity"]
                total_functions += 1
                if fn["line_count"] > CONFIG["long_function_threshold"]:
                    long_function_count += 1

        # Duplicate code detection
        dup_smells, duplicate_line_count = detect_duplicates(all_functions)
        all_smells.extend(dup_smells)

        # Baseline metrics computation
        avg_complexity = round(total_complexity / total_functions, 2) if total_functions > 0 else 0.0

        # Save baseline metrics
        save_metrics(
            session=sess,
            run_id=project_id,
            avg_complexity_before=avg_complexity,
            avg_complexity_after=0.0,
            duplicate_lines_before=duplicate_line_count,
            duplicate_lines_after=0,
            long_functions_before=long_function_count,
            long_functions_after=0,
            tests_total=0,
            tests_passing=0,
        )

        # Save all smells in database
        saved_smells = []
        for smell in all_smells:
            saved = add_smell(
                session=sess,
                run_id=project_id,
                file_path=smell.file_path,
                function_name=smell.function_name,
                line_start=smell.line_start,
                line_end=smell.line_end,
                smell_type=smell.smell_type,
                severity=smell.severity,
                description=smell.description,
                status=SmellStatus.DETECTED,
            )
            saved_smells.append(saved)

        return {
            "project_id": project_id,
            "folder_path": str(root),
            "files_scanned": len(py_files),
            "smells_detected": len(all_smells),
            "smells": [s.to_dict() for s in saved_smells],
            "baseline_metrics": {
                "avg_complexity": avg_complexity,
                "duplicate_lines": duplicate_line_count,
                "long_functions": long_function_count,
                "total_functions": total_functions,
            },
        }

    if session is not None:
        return _execute(session)
    else:
        with get_session() as sess:
            return _execute(sess)
