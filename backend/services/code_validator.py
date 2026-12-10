"""AST-based safe code validation service (zero arbitrary code execution)."""

import ast
import builtins
import symtable
from typing import Dict, List, Optional, Set, Tuple

from backend.core.config import MAX_CODE_LENGTH_CHARS, MAX_CODE_LINES, SUPPORTED_LANGUAGES, normalize_language
from backend.core.exceptions import InputTooLargeError, UnsupportedLanguageError
from backend.schemas.responses import (
    RefactoringVerification,
    ValidateResponse,
    ValidationIssue,
)
from backend.services.metrics import compute_code_metrics

BUILTIN_NAMES: Set[str] = set(dir(builtins))


def _extract_public_signatures(tree: ast.Module) -> Dict[str, Dict[str, object]]:
    """Extract top-level public functions and classes with their parameter signatures."""
    symbols: Dict[str, Dict[str, object]] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
            symbols[f"def:{node.name}"] = {
                "kind": "function",
                "name": node.name,
                "posonly": [a.arg for a in node.args.posonlyargs],
                "args": [a.arg for a in node.args.args],
                "kwonly": [a.arg for a in node.args.kwonlyargs],
                "vararg": node.args.vararg.arg if node.args.vararg else None,
                "kwarg": node.args.kwarg.arg if node.args.kwarg else None,
                "defaults_count": len(node.args.defaults),
            }
        elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            methods: Dict[str, Dict[str, object]] = {}
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and (
                    not item.name.startswith("_") or item.name == "__init__"
                ):
                    methods[item.name] = {
                        "posonly": [a.arg for a in item.args.posonlyargs],
                        "args": [a.arg for a in item.args.args],
                        "kwonly": [a.arg for a in item.args.kwonlyargs],
                        "vararg": item.args.vararg.arg if item.args.vararg else None,
                        "kwarg": item.args.kwarg.arg if item.args.kwarg else None,
                        "defaults_count": len(item.args.defaults),
                    }
            symbols[f"class:{node.name}"] = {
                "kind": "class",
                "name": node.name,
                "methods": methods,
            }
    return symbols


def _collect_defined_module_names(tree: ast.Module) -> Set[str]:
    """Collect names bound at module scope."""
    defined: Set[str] = set(BUILTIN_NAMES) | {"__name__", "__file__", "__doc__", "__package__", "__all__"}

    def _collect_target(target: ast.AST) -> None:
        if isinstance(target, ast.Name):
            defined.add(target.id)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for elt in target.elts:
                _collect_target(elt)
        elif isinstance(target, ast.Starred):
            _collect_target(target.value)

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined.add(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                if alias.name != "*":
                    defined.add(alias.asname if alias.asname else alias.name.split(".")[0])
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                _collect_target(t)
        elif isinstance(node, ast.AnnAssign):
            _collect_target(node.target)
        elif isinstance(node, ast.AugAssign):
            _collect_target(node.target)
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            _collect_target(node.target)
        elif isinstance(node, ast.withitem) and node.optional_vars is not None:
            _collect_target(node.optional_vars)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            defined.add(node.name)
        elif isinstance(node, ast.NamedExpr):
            defined.add(node.target.id)
    return defined


def _has_wildcard_import(tree: ast.Module) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and any(a.name == "*" for a in node.names):
            return True
    return False


def _inspect_symbol_table(source_code: str, file_name: str, tree: ast.Module) -> List[ValidationIssue]:
    """Use Python's compile-time symtable (non-executing) to check unresolved symbols."""
    warnings: List[ValidationIssue] = []
    if _has_wildcard_import(tree):
        return warnings

    try:
        st = symtable.symtable(source_code, file_name, "exec")
    except Exception:
        return warnings

    module_defined = _collect_defined_module_names(tree)

    def _walk_table(table: symtable.SymbolTable) -> None:
        for sym in table.get_symbols():
            name = sym.get_name()
            if sym.is_global() and not sym.is_assigned() and name not in module_defined:
                warnings.append(
                    ValidationIssue(
                        type="unresolved_symbol",
                        severity="warning",
                        message=f"Symbol '{name}' referenced in scope '{table.get_name()}' is not defined in module or builtins.",
                    )
                )
        for child in table.get_children():
            _walk_table(child)

    _walk_table(st)
    return warnings


def validate_python_code(
    refactored_code: str,
    original_code: Optional[str] = None,
    file_name: str = "snippet.py",
    language: str = "python",
) -> ValidateResponse:
    """
    Validate Python source code syntax, symbol integrity, and structural preservation
    without executing untrusted code.
    """
    if len(refactored_code) > MAX_CODE_LENGTH_CHARS:
        raise InputTooLargeError(
            f"Refactored code length ({len(refactored_code)}) exceeds limit of {MAX_CODE_LENGTH_CHARS} chars."
        )
    if len(refactored_code.splitlines()) > MAX_CODE_LINES:
        raise InputTooLargeError(
            f"Refactored code line count exceeds limit of {MAX_CODE_LINES} lines."
        )
    if original_code is not None and len(original_code) > MAX_CODE_LENGTH_CHARS:
        raise InputTooLargeError(
            f"Original code length ({len(original_code)}) exceeds limit of {MAX_CODE_LENGTH_CHARS} chars."
        )

    norm_lang = normalize_language(language, file_name)
    if norm_lang not in SUPPORTED_LANGUAGES:
        raise UnsupportedLanguageError(norm_lang, list(SUPPORTED_LANGUAGES.keys()))

    errors: List[ValidationIssue] = []
    warnings: List[ValidationIssue] = []

    try:
        ref_tree = ast.parse(refactored_code, filename=file_name)
        syntax_valid = True
    except SyntaxError as exc:
        syntax_valid = False
        errors.append(
            ValidationIssue(
                type="syntax_error",
                severity="error",
                message=f"SyntaxError: {exc.msg}",
                line=exc.lineno or 1,
                column=exc.offset,
            )
        )
        verification = None
        if original_code is not None:
            try:
                ast.parse(original_code, filename=file_name)
                orig_ok = True
            except SyntaxError:
                orig_ok = False
            verification = RefactoringVerification(
                ast_parsed_original=orig_ok,
                ast_parsed_refactored=False,
                public_symbols_preserved=False,
                code_changed=(refactored_code != original_code),
            )
        return ValidateResponse(
            status="invalid",
            is_valid=False,
            syntax_valid=False,
            file_name=file_name,
            language=norm_lang,
            errors=errors,
            warnings=warnings,
            verification=verification,
            summary=f"Validation failed: syntax error in '{file_name}' at line {exc.lineno or 1}: {exc.msg}.",
        )

    # Non-executing static symbol table analysis
    warnings.extend(_inspect_symbol_table(refactored_code, file_name, ref_tree))

    # Structural comparison if original_code is provided
    verification: Optional[RefactoringVerification] = None
    if original_code is not None:
        try:
            orig_tree = ast.parse(original_code, filename=file_name)
            orig_ok = True
        except SyntaxError as exc:
            orig_ok = False
            warnings.append(
                ValidationIssue(
                    type="original_syntax_error",
                    severity="warning",
                    message=f"Original code could not be parsed for comparison: {exc.msg}",
                    line=exc.lineno or 1,
                    column=exc.offset,
                )
            )
            verification = RefactoringVerification(
                ast_parsed_original=False,
                ast_parsed_refactored=True,
                public_symbols_preserved=True,
                code_changed=(refactored_code != original_code),
            )

        if orig_ok:
            orig_syms = _extract_public_signatures(orig_tree)
            ref_syms = _extract_public_signatures(ref_tree)

            missing_symbols: List[str] = []
            signature_changes: List[str] = []

            for key, orig_meta in orig_syms.items():
                if key not in ref_syms:
                    missing_symbols.append(str(orig_meta["name"]))
                    errors.append(
                        ValidationIssue(
                            type="missing_public_symbol",
                            severity="error",
                            message=f"Public {orig_meta['kind']} '{orig_meta['name']}' from original code is missing in refactored code.",
                        )
                    )
                    continue

                ref_meta = ref_syms[key]
                if orig_meta["kind"] == "function":
                    sig_keys = ("posonly", "args", "kwonly", "vararg", "kwarg")
                    if any(orig_meta[k] != ref_meta[k] for k in sig_keys):
                        signature_changes.append(str(orig_meta["name"]))
                        errors.append(
                            ValidationIssue(
                                type="signature_changed",
                                severity="error",
                                message=f"Signature of public function '{orig_meta['name']}' changed during refactoring.",
                            )
                        )
                elif orig_meta["kind"] == "class":
                    orig_methods = orig_meta["methods"]  # type: ignore[assignment]
                    ref_methods = ref_meta["methods"]  # type: ignore[assignment]
                    for m_name, m_sig in orig_methods.items():  # type: ignore[attr-defined]
                        if m_name not in ref_methods:  # type: ignore[operator]
                            missing_symbols.append(f"{orig_meta['name']}.{m_name}")
                            errors.append(
                                ValidationIssue(
                                    type="missing_public_method",
                                    severity="error",
                                    message=f"Public method '{orig_meta['name']}.{m_name}' is missing in refactored code.",
                                )
                            )
                        elif m_sig != ref_methods[m_name]:  # type: ignore[index]
                            # Allow defaults_count to match while keeping parameter names identical
                            sig_keys = ("posonly", "args", "kwonly", "vararg", "kwarg")
                            if any(m_sig[k] != ref_methods[m_name][k] for k in sig_keys):  # type: ignore[index]
                                signature_changes.append(f"{orig_meta['name']}.{m_name}")
                                errors.append(
                                    ValidationIssue(
                                        type="signature_changed",
                                        severity="error",
                                        message=f"Signature of method '{orig_meta['name']}.{m_name}' changed.",
                                    )
                                )

            added_symbols = [
                str(meta["name"]) for k, meta in ref_syms.items() if k not in orig_syms
            ]
            m_before = compute_code_metrics(original_code, tree=orig_tree)
            m_after = compute_code_metrics(refactored_code, tree=ref_tree)

            verification = RefactoringVerification(
                ast_parsed_original=True,
                ast_parsed_refactored=True,
                public_symbols_preserved=(len(missing_symbols) == 0 and len(signature_changes) == 0),
                missing_public_symbols=missing_symbols,
                added_symbols=added_symbols,
                signature_changes=signature_changes,
                complexity_before=m_before.avg_complexity,
                complexity_after=m_after.avg_complexity,
                loc_before=m_before.lines_of_code,
                loc_after=m_after.lines_of_code,
                code_changed=(refactored_code != original_code),
            )

    is_valid = syntax_valid and len(errors) == 0
    if not is_valid:
        status = "invalid"
        summary = f"Validation failed for '{file_name}' with {len(errors)} error(s) and {len(warnings)} warning(s)."
    elif warnings:
        status = "valid_with_warnings"
        summary = f"Syntax and structure valid for '{file_name}', with {len(warnings)} warning(s)."
    else:
        status = "valid"
        summary = f"Validation passed for '{file_name}': syntax valid and structural checks succeeded."

    return ValidateResponse(
        status=status,
        is_valid=is_valid,
        syntax_valid=syntax_valid,
        file_name=file_name,
        language=norm_lang,
        errors=errors,
        warnings=warnings,
        verification=verification,
        summary=summary,
    )
