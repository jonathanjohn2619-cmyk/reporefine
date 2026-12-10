"""Code metrics calculation service using AST and Radon."""

import ast
import logging
from typing import Dict, List, Optional, Tuple

import radon.complexity as radon_cc
import radon.metrics as radon_metrics
import radon.raw as radon_raw

from backend.analyzer import calculate_deep_nesting
from backend.schemas.responses import CodeMetrics

logger = logging.getLogger(__name__)


def compute_raw_line_counts(source_code: str) -> Tuple[int, int, int, int]:
    """Return (loc, sloc, blank_lines, comment_lines) using radon.raw with safe fallback."""
    lines = source_code.splitlines()
    total_lines = len(lines)
    try:
        raw = radon_raw.analyze(source_code)
        return raw.loc, raw.sloc, raw.blank, raw.comments
    except Exception:
        blank = sum(1 for ln in lines if not ln.strip())
        comments = sum(1 for ln in lines if ln.strip().startswith("#"))
        sloc = max(0, total_lines - blank - comments)
        return total_lines, sloc, blank, comments


def compute_complexity_map(source_code: str) -> Dict[Tuple[str, int], int]:
    """Compute cyclomatic complexity keyed by (function_name, start_line)."""
    comp_map: Dict[Tuple[str, int], int] = {}
    try:
        blocks = radon_cc.cc_visit(source_code)
        for block in blocks:
            comp_map[(block.name, block.lineno)] = int(block.complexity)
    except Exception as exc:
        logger.debug("Radon cc_visit failed: %s", exc)
    return comp_map


def compute_maintainability_index(source_code: str) -> Optional[float]:
    """Compute Radon Maintainability Index (0-100 scale)."""
    try:
        mi = radon_metrics.mi_visit(source_code, multi=True)
        return round(float(mi), 2)
    except Exception:
        return None


def compute_code_metrics(
    source_code: str,
    tree: Optional[ast.Module] = None,
    duplicate_lines: int = 0,
) -> CodeMetrics:
    """Compute comprehensive static metrics for Python source code."""
    loc, sloc, blank_lines, comment_lines = compute_raw_line_counts(source_code)

    if tree is None:
        try:
            tree = ast.parse(source_code)
        except SyntaxError:
            return CodeMetrics(
                lines_of_code=loc,
                sloc=sloc,
                blank_lines=blank_lines,
                comment_lines=comment_lines,
            )

    comp_map = compute_complexity_map(source_code)
    complexities: List[int] = []
    max_nesting = 0
    function_count = 0
    class_count = 0
    import_count = 0

    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            import_count += len(node.names)
        elif isinstance(node, ast.ClassDef):
            class_count += 1
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            function_count += 1
            cc = comp_map.get((node.name, node.lineno), 1)
            complexities.append(cc)
            nesting = calculate_deep_nesting(node)
            if nesting > max_nesting:
                max_nesting = nesting

    avg_cc = round(sum(complexities) / len(complexities), 2) if complexities else 0.0
    max_cc = max(complexities) if complexities else 0
    mi = compute_maintainability_index(source_code)

    return CodeMetrics(
        lines_of_code=loc,
        sloc=sloc,
        blank_lines=blank_lines,
        comment_lines=comment_lines,
        function_count=function_count,
        class_count=class_count,
        import_count=import_count,
        avg_complexity=avg_cc,
        max_complexity=max_cc,
        maintainability_index=mi,
        max_nesting_depth=max_nesting,
        duplicate_lines=duplicate_lines,
    )
