import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
from calc import compute_score
def test_score():
    assert compute_score(1, 2, 3, 4, 5, 6, 7) == 28
