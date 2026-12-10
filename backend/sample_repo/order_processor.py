"""Order processor module with duplicate_code smell."""

def process_retail_order(base_price: float, quantity: int) -> float:
    """Retail order calculator."""
    subtotal = base_price * quantity
    tax = subtotal * 0.08
    fee = 2.50
    final_amount = subtotal + tax + fee
    return round(final_amount, 2)


def process_wholesale_order(unit_cost: float, count: int) -> float:
    """Wholesale order calculator with identical normalized AST structure."""
    subtotal = unit_cost * count
    tax = subtotal * 0.08
    fee = 2.50
    final_amount = subtotal + tax + fee
    return round(final_amount, 2)
