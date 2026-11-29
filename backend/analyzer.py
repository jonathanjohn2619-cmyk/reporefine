"""
RepoRefine - Code Analyzer Module (Module 1)
Walks Python files, skips ignorable folders/tests, parses AST,
calculates cyclomatic complexity with radon, identifies code smells,
computes baseline metrics, and saves results into the database.
"""

import ast
import copy
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import radon.complexity as cc_mod
from sqlalchemy.orm import Session

# Safe imports for database, models, and CRUD
try:
    from backend.database import SessionLocal
    from backend.models import Project, SourceFile, AnalysisResult
    from backend import crud
except ImportError:
    from database import SessionLocal
    from models import Project, SourceFile, AnalysisResult
    import crud

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Threshold Configuration
# ---------------------------------------------------------------------------
CONFIG = {
    "long_function_threshold": 40,       # Lines of function body (end_lineno - lineno)
    "complexity_threshold": 10,          # Cyclomatic complexity
    "parameter_count_threshold": 5,      # Parameter count
    "nesting_depth_threshold": 3,        # Max nested control blocks
    "min_duplicate_lines": 3,            # Ignore 1-2 line trivial functions for duplicates
}

# Folders to skip during recursive directory walk
SKIP_DIRS = {
    ".venv", "venv", "env", "__pycache__", ".git",
    "node_modules", "build", "dist", "tests", "test", ".pytest_cache"
}


# ---------------------------------------------------------------------------
# File Collection
# ---------------------------------------------------------------------------
def is_test_file(path: Path) -> bool:
    """Check if file matches test patterns or resides in test folders."""
    name = path.name.lower()
    if name.startswith("test_") or name.endswith("_test.py"):
        return True
    for part in path.parts:
        if part.lower() in ("test", "tests"):
            return True
    return False


def collect_python_files(folder_path: str | Path) -> List[Path]:
    """
    Recursively collect all .py files in folder_path,
    skipping virtualenvs, caches, builds, and test files.
    """
    root = Path(folder_path).resolve()
    if not root.exists():
        raise FileNotFoundError(f"Folder path does not exist: {folder_path}")

    py_files: List[Path] = []

    for path in root.rglob("*.py"):
        # Check if any parent folder is in SKIP_DIRS
        parts = [p.lower() for p in path.relative_to(root).parts[:-1]]
        if any(skip in parts for skip in SKIP_DIRS):
            continue
        if is_test_file(path):
            continue
        py_files.append(path)

    return sorted(py_files)


# ---------------------------------------------------------------------------
# AST Normalization for Duplicate Code Detection
# ---------------------------------------------------------------------------
class ASTNormalizer(ast.NodeTransformer):
    """
    Normalizes variable names and constants to detect structurally identical logic.
    """
    def __init__(self):
        super().__init__()
        self.var_map: Dict[str, str] = {}
        self.var_count = 0

    def visit_Name(self, node: ast.Name) -> ast.AST:
        # Keep built-ins, normalize local identifiers
        if node.id not in ("self", "cls", "True", "False", "None", "print", "len", "range"):
            if node.id not in self.var_map:
                self.var_map[node.id] = f"var_{self.var_count}"
                self.var_count += 1
            node.id = self.var_map[node.id]
        return self.generic_visit(node)


def normalize_function_ast(func_node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    """
    Produces a normalized AST string ignoring function name, docstrings, comments,
    and variable naming conventions.
    """
    clone = copy.deepcopy(func_node)
    clone.name = "normalized_function"

    # Remove docstring if present
    if (
        clone.body
        and isinstance(clone.body[0], ast.Expr)
        and isinstance(clone.body[0].value, ast.Constant)
        and isinstance(clone.body[0].value.value, str)
    ):
        clone.body = clone.body[1:]

    # Strip argument names
    for i, arg in enumerate(clone.args.args):
        if arg.arg not in ("self", "cls"):
            arg.arg = f"param_{i}"

    # Normalize variable identifiers
    normalizer = ASTNormalizer()
    normalized_tree = normalizer.visit(clone)

    # Dump structural AST representation without location attributes
    return ast.dump(normalized_tree, include_attributes=False)


# ---------------------------------------------------------------------------
# Control Flow Nesting Depth Calculator
# ---------------------------------------------------------------------------
NESTING_NODES = (
    ast.If, ast.For, ast.AsyncFor, ast.While,
    ast.Try, ast.With, ast.AsyncWith
)


def calculate_max_nesting_depth(func_node: ast.AST) -> int:
    """
    Calculates the maximum nesting depth of control flow blocks inside a function.
    """
    max_depth = 0

    def walk(node: ast.AST, current_depth: int):
        nonlocal max_depth
        if current_depth > max_depth:
            max_depth = current_depth

        for child in ast.iter_child_nodes(node):
            if isinstance(child, NESTING_NODES):
                walk(child, current_depth + 1)
            else:
                walk(child, current_depth)

    # Start walking function body with initial depth 0
    for child in ast.iter_child_nodes(func_node):
        if isinstance(child, NESTING_NODES):
            walk(child, 1)
        else:
            walk(child, 0)

    return max_depth


# ---------------------------------------------------------------------------
# Smell Detectors
# ---------------------------------------------------------------------------
def compute_severity(ratio: float) -> str:
    """Classifies severity based on how far a metric exceeds its threshold."""
    if ratio < 1.5:
        return "low"
    elif ratio < 2.5:
        return "medium"
    return "high"


def analyze_file_ast(
    file_path: Path,
    source_code: str
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Parses a single file's AST and runs smell detectors.
    Returns:
        (smells, file_metrics)
    """
    smells: List[Dict[str, Any]] = []
    file_metrics = {
        "function_count": 0,
        "complexities": [],
        "functions_for_duplicate_check": [],
    }

    try:
        tree = ast.parse(source_code, filename=str(file_path))
    except SyntaxError as err:
        logger.warning(f"Syntax error in {file_path}: {err}")
        smells.append({
            "smell_type": "syntax_error",
            "function_name": None,
            "line_number": err.lineno or 1,
            "end_line_number": err.end_lineno or err.lineno or 1,
            "severity": "high",
            "description": f"SyntaxError: {err.msg} at line {err.lineno}",
        })
        return smells, file_metrics

    # Compute cyclomatic complexities with radon
    cc_map: Dict[Tuple[str, int], int] = {}
    try:
        radon_blocks = cc_mod.cc_visit(source_code)
        for block in radon_blocks:
            if hasattr(block, "name") and hasattr(block, "complexity"):
                cc_map[(block.name, block.lineno)] = block.complexity
                file_metrics["complexities"].append(block.complexity)
    except Exception as e:
        logger.warning(f"Radon complexity check failed for {file_path}: {e}")

    # Inspect all function definitions
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue

        file_metrics["function_count"] += 1
        fn_name = node.name
        start_line = node.lineno
        end_line = getattr(node, "end_lineno", start_line)
        line_count = end_line - start_line

        # Save function for duplicate check
        normalized_str = normalize_function_ast(node)
        file_metrics["functions_for_duplicate_check"].append({
            "name": fn_name,
            "start_line": start_line,
            "end_line": end_line,
            "line_count": line_count,
            "normalized_ast": normalized_str,
        })

        # 1. Long function
        if line_count > CONFIG["long_function_threshold"]:
            ratio = line_count / CONFIG["long_function_threshold"]
            smells.append({
                "smell_type": "long_function",
                "function_name": fn_name,
                "line_number": start_line,
                "end_line_number": end_line,
                "severity": compute_severity(ratio),
                "description": f"Function '{fn_name}' is {line_count} lines long (threshold: {CONFIG['long_function_threshold']}).",
            })

        # 2. High complexity
        complexity = cc_map.get((fn_name, start_line), 1)
        if complexity > CONFIG["complexity_threshold"]:
            ratio = complexity / CONFIG["complexity_threshold"]
            smells.append({
                "smell_type": "high_complexity",
                "function_name": fn_name,
                "line_number": start_line,
                "end_line_number": end_line,
                "severity": compute_severity(ratio),
                "description": f"Function '{fn_name}' has cyclomatic complexity of {complexity} (threshold: {CONFIG['complexity_threshold']}).",
            })

        # 3. Too many parameters
        # Count parameters, excluding 'self' and 'cls'
        args = [a.arg for a in node.args.args if a.arg not in ("self", "cls")]
        args += [a.arg for a in getattr(node.args, "posonlyargs", []) if a.arg not in ("self", "cls")]
        args += [a.arg for a in getattr(node.args, "kwonlyargs", [])]
        if node.args.vararg:
            args.append(node.args.vararg.arg)
        if node.args.kwarg:
            args.append(node.args.kwarg.arg)
        param_count = len(args)

        if param_count > CONFIG["parameter_count_threshold"]:
            ratio = param_count / CONFIG["parameter_count_threshold"]
            smells.append({
                "smell_type": "too_many_parameters",
                "function_name": fn_name,
                "line_number": start_line,
                "end_line_number": end_line,
                "severity": compute_severity(ratio),
                "description": f"Function '{fn_name}' accepts {param_count} parameters (threshold: {CONFIG['parameter_count_threshold']}).",
            })

        # 4. Deep nesting
        nesting_depth = calculate_max_nesting_depth(node)
        if nesting_depth > CONFIG["nesting_depth_threshold"]:
            ratio = nesting_depth / CONFIG["nesting_depth_threshold"]
            smells.append({
                "smell_type": "deep_nesting",
                "function_name": fn_name,
                "line_number": start_line,
                "end_line_number": end_line,
                "severity": compute_severity(ratio),
                "description": f"Function '{fn_name}' has nesting depth of {nesting_depth} (threshold: {CONFIG['nesting_depth_threshold']}).",
            })

    return smells, file_metrics


# ---------------------------------------------------------------------------
# Project Analyzer Main Entry Point
# ---------------------------------------------------------------------------
def analyze_project(
    project_id: int,
    folder_path: str | Path,
    db: Optional[Session] = None
) -> Dict[str, Any]:
    """
    Walks the target repository folder, saves source files to the database,
    detects code smells, finds duplicate functions across the repository,
    computes baseline metrics, and stores all findings.
    """
    root_path = Path(folder_path).resolve()
    py_files = collect_python_files(root_path)

    should_close_session = False
    if db is None:
        db = SessionLocal()
        should_close_session = True

    try:
        all_smells: List[Dict[str, Any]] = []
        all_complexities: List[int] = []
        functions_by_ast: Dict[str, List[Dict[str, Any]]] = {}
        file_records_map: Dict[str, SourceFile] = {}

        # 1. Ingest files & detect per-file smells
        for file_path in py_files:
            rel_path = file_path.relative_to(root_path).as_posix()
            try:
                code = file_path.read_text(encoding="utf-8", errors="replace")
            except Exception as e:
                logger.error(f"Failed to read file {file_path}: {e}")
                continue

            # Save in database source_files table
            source_file = crud.add_source_file(
                db=db,
                project_id=project_id,
                file_name=file_path.name,
                file_path=rel_path,
                original_code=code,
                language="python",
            )
            file_records_map[rel_path] = source_file

            # Detect smells in file
            file_smells, metrics = analyze_file_ast(file_path, code)
            all_complexities.extend(metrics["complexities"])

            # Map smells with file reference
            for smell in file_smells:
                smell["file_path"] = rel_path
                smell["file_id"] = source_file.file_id
                all_smells.append(smell)

            # Collect functions for project-wide duplicate code analysis
            for fn in metrics["functions_for_duplicate_check"]:
                fn["file_path"] = rel_path
                fn["file_id"] = source_file.file_id
                ast_repr = fn["normalized_ast"]
                functions_by_ast.setdefault(ast_repr, []).append(fn)

        # 2. Project-wide duplicate code detection
        duplicate_line_count = 0
        for ast_key, group in functions_by_ast.items():
            if len(group) >= 2:
                # Filter out trivial 1-2 line stubs
                sample_lines = group[0]["line_count"]
                if sample_lines < CONFIG["min_duplicate_lines"]:
                    continue

                locations = [f"{g['file_path']}:{g['start_line']} ({g['name']})" for g in group]
                loc_summary = ", ".join(locations)
                duplicate_line_count += sample_lines * (len(group) - 1)

                for item in group:
                    all_smells.append({
                        "file_path": item["file_path"],
                        "file_id": item["file_id"],
                        "smell_type": "duplicate_code",
                        "function_name": item["name"],
                        "line_number": item["start_line"],
                        "end_line_number": item["end_line"],
                        "severity": "medium" if sample_lines <= 20 else "high",
                        "description": f"Duplicate function logic ({sample_lines} lines). Identical to: {loc_summary}",
                    })

        # 3. Store all analysis results in database
        for smell in all_smells:
            crud.save_analysis_result(
                db=db,
                file_id=smell["file_id"],
                smell_type=smell["smell_type"],
                description=smell["description"],
                severity=smell["severity"],
                line_number=smell["line_number"],
                end_line_number=smell["end_line_number"],
                function_name=smell["function_name"],
            )

        # 4. Compute baseline metrics
        avg_complexity = (
            round(sum(all_complexities) / len(all_complexities), 2)
            if all_complexities else 1.0
        )
        long_func_count = sum(1 for s in all_smells if s["smell_type"] == "long_function")

        baseline_metrics = {
            "average_complexity": avg_complexity,
            "duplicate_line_count": duplicate_line_count,
            "long_function_count": long_func_count,
            "total_smells": len(all_smells),
        }

        # 5. Update Project record with status and baseline metrics
        crud.update_project(
            db=db,
            project_id=project_id,
            status="analysed",
            repo_path=str(root_path),
            baseline_metrics=json.dumps(baseline_metrics),
        )

        # Build summary dict
        smells_by_type: Dict[str, int] = {}
        smells_by_severity: Dict[str, int] = {}
        for s in all_smells:
            smells_by_type[s["smell_type"]] = smells_by_type.get(s["smell_type"], 0) + 1
            smells_by_severity[s["severity"]] = smells_by_severity.get(s["severity"], 0) + 1

        summary = {
            "project_id": project_id,
            "folder_path": str(root_path),
            "total_files": len(py_files),
            "total_smells": len(all_smells),
            "smells_by_type": smells_by_type,
            "smells_by_severity": smells_by_severity,
            "baseline_metrics": baseline_metrics,
            "smells": all_smells,
        }

        return summary

    finally:
        if should_close_session:
            db.close()
