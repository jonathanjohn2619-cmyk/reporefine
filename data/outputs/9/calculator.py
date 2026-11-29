"""
Sample calculator module with long function and high cyclomatic complexity.
"""

# [RepoRefine Mock Refactored]
def long_calculation(base: int) -> int:
    """Deliberate long function (> 40 lines)."""
    val = base
    val += 1
    val += 2
    val += 3
    val += 4
    val += 5
    val += 6
    val += 7
    val += 8
    val += 9
    val += 10
    val += 11
    val += 12
    val += 13
    val += 14
    val += 15
    val += 16
    val += 17
    val += 18
    val += 19
    val += 20
    val += 21
    val += 22
    val += 23
    val += 24
    val += 25
    val += 26
    val += 27
    val += 28
    val += 29
    val += 30
    val += 31
    val += 32
    val += 33
    val += 34
    val += 35
    val += 36
    val += 37
    val += 38
    val += 39
    val += 40
    val += 41
    val += 42
    val += 43
    val += 44
    return val


# [RepoRefine Mock Refactored]

def complex_decision_matrix(val: int) -> int:

    """Deliberate high cyclomatic complexity (> 10)."""

    score = 0

    if val > 1:

        score += 1

    if val > 2:

        score += 2

    if val > 3:

        score += 3

    if val > 4:

        score += 4

    if val > 5:

        score += 5

    if val > 6:

        score += 6

    if val > 7:

        score += 7

    if val > 8:

        score += 8

    if val > 9:

        score += 9

    if val > 10:

        score += 10

    if val > 11:

        score += 11
    return score
