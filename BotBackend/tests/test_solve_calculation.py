"""Plain sums are answered exactly, without a model."""

import pytest

from app.utils.text_checks import solve_calculation


@pytest.mark.parametrize(
    ("asked", "result"),
    [
        ("15 * 15", "225"), ("what is 12 times 12?", "144"), ("1,250 + 750", "2,000"), ("(2 + 3) x 4 =", "20"),
        ("15% of 200", "30"), ("10 / 4", "2.5"), ("0.1 + 0.2", "0.3"), ("2 ^ 10", "1,024"), ("100 - 1", "99"),
    ],
)
def test_sums(asked, result):
    assert solve_calculation(asked).endswith(f"= {result}")


@pytest.mark.parametrize(
    "text", ["2026-12-18", "12/05/2026", "98765-43210", "hello", "open notepad", "9**9**9**9", "2 +", "__import__('os')"]
)
def test_not_a_sum(text):
    assert solve_calculation(text) is None


def test_divide_by_zero_is_said_plainly():
    assert "zero" in solve_calculation("5 / 0").lower()
