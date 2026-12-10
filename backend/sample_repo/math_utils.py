"""Sample math utilities containing long_function, high_complexity, and deep_nesting smells."""

def complex_classifier(a: int, b: int, c: int) -> str:
    """Deliberately high cyclomatic complexity and deep nesting."""
    result = "unknown"
    if a > 0:
        for i in range(3):
            while b > 0:
                try:
                    if c == 1:
                        result = "c1"
                    elif c == 2:
                        result = "c2"
                    elif c == 3:
                        result = "c3"
                    elif c == 4:
                        result = "c4"
                    elif c == 5:
                        result = "c5"
                    elif c == 6:
                        result = "c6"
                    else:
                        result = "other"
                    b -= 1
                except Exception:
                    b = 0
    return result


def process_numbers(values: list[int]) -> int:
    """Deliberately long function (> 40 lines)."""
    val_0 = 0
    val_1 = 1
    val_2 = 2
    val_3 = 3
    val_4 = 4
    val_5 = 5
    val_6 = 6
    val_7 = 7
    val_8 = 8
    val_9 = 9
    val_10 = 10
    val_11 = 11
    val_12 = 12
    val_13 = 13
    val_14 = 14
    val_15 = 15
    val_16 = 16
    val_17 = 17
    val_18 = 18
    val_19 = 19
    val_20 = 20
    val_21 = 21
    val_22 = 22
    val_23 = 23
    val_24 = 24
    val_25 = 25
    val_26 = 26
    val_27 = 27
    val_28 = 28
    val_29 = 29
    val_30 = 30
    val_31 = 31
    val_32 = 32
    val_33 = 33
    val_34 = 34
    val_35 = 35
    val_36 = 36
    val_37 = 37
    val_38 = 38
    val_39 = 39
    val_40 = 40
    total = sum(values) + val_0
    return total
