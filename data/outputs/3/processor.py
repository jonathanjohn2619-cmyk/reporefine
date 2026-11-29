"""
Sample processor module with too many parameters and deep nesting.
"""

# [RepoRefine Mock Refactored]
def execute_with_too_many_arguments(a: int, b: int, c: int, d: int, e: int, f: int, g: int) -> int:
    """Deliberate too many parameters (> 5)."""
    return a + b + c + d + e + f + g


# [RepoRefine Mock Refactored]
def deeply_nested_parser(active: bool, data_rows: list) -> int:
    """Deliberate deep nesting (> 3 levels of if/for/while/try)."""
    processed = 0
    if active:
        for row in data_rows:
            while row > 0:
                try:
                    if row % 2 == 0:
                        processed += 1
                    row -= 1
                except Exception:
                    break
    return processed
