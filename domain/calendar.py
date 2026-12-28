"""Ay hesabı."""

from datetime import date


def add_months(day: date, n: int) -> date:
    """`n` ay sonrasının ilk günü."""
    index = day.year * 12 + day.month - 1 + n
    return date(index // 12, index % 12 + 1, 1)
