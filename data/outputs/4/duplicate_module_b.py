"""
Module B containing structurally duplicate logic with different variable names and docstring.
"""

# [RepoRefine Mock Refactored]
def filter_and_scale_data(source_values: list) -> list:
    """Alternative implementation with identical normalized AST."""
    output_values = []
    for element in source_values:
        if element > 0:
            result_val = element * 10
            output_values.append(result_val)
    return output_values
