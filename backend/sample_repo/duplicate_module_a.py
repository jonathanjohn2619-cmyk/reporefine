"""
Module A containing duplicate code.
"""

def filter_and_scale_metrics(input_list: list) -> list:
    """Computes filtered and scaled numbers."""
    scaled_items = []
    for num in input_list:
        if num > 0:
            transformed = num * 10
            scaled_items.append(transformed)
    return scaled_items
