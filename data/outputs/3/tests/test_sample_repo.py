"""
Regression test suite for sample_repo.
All tests pass against original implementations.
"""

import sys
from pathlib import Path

# Add sample_repo root to sys.path so modules import seamlessly
SAMPLE_REPO_DIR = Path(__file__).resolve().parent.parent
if str(SAMPLE_REPO_DIR) not in sys.path:
    sys.path.insert(0, str(SAMPLE_REPO_DIR))

from calculator import long_calculation, complex_decision_matrix
from processor import execute_with_too_many_arguments, deeply_nested_parser
from duplicate_module_a import filter_and_scale_metrics
from duplicate_module_b import filter_and_scale_data


def test_long_calculation():
    # Sum of 1 to 44 is 44 * 45 / 2 = 990
    assert long_calculation(10) == 1000


def test_complex_decision_matrix():
    assert complex_decision_matrix(5) == 10
    assert complex_decision_matrix(12) == 66


def test_execute_with_too_many_arguments():
    assert execute_with_too_many_arguments(1, 2, 3, 4, 5, 6, 7) == 28


def test_deeply_nested_parser():
    assert deeply_nested_parser(active=True, data_rows=[2, 4]) == 3
    assert deeply_nested_parser(active=False, data_rows=[2, 4]) == 0


def test_duplicate_operations():
    data = [-1, 2, 3]
    assert filter_and_scale_metrics(data) == [20, 30]
    assert filter_and_scale_data(data) == [20, 30]
