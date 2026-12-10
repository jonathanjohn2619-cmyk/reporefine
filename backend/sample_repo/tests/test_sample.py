"""Test suite for sample repository functions."""

from pathlib import Path
import sys

# Ensure repository root is on path
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from math_utils import complex_classifier, process_numbers
from user_service import create_user_profile
from order_processor import process_retail_order, process_wholesale_order


def test_complex_classifier():
    assert complex_classifier(1, 1, 1) == "c1"
    assert complex_classifier(0, 0, 0) == "unknown"


def test_process_numbers():
    assert process_numbers([10, 20, 30]) == 60


def test_create_user_profile():
    profile = create_user_profile(
        first_name="Alice",
        last_name="Smith",
        email="alice@example.com",
        phone="555-0199",
        address="123 Main St",
        city="Metropolis",
        zip_code="10001",
    )
    assert profile["name"] == "Alice Smith"
    assert profile["email"] == "alice@example.com"


def test_orders():
    assert process_retail_order(10.0, 2) == 24.10
    assert process_wholesale_order(10.0, 2) == 24.10
