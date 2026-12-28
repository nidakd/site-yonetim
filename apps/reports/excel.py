"""Rapor Excel dosyalarının ortak parçası."""

from __future__ import annotations

from collections.abc import Collection
from decimal import Decimal

from openpyxl.styles import Font
from openpyxl.utils import get_column_letter


def money(kurus: int) -> Decimal:
    return Decimal(kurus) / 100


def add_sheet(book, title: str, rows: list[list], *, bold: Collection[int] = (1,), first: bool = False):
    ws = book.active if first else book.create_sheet()
    ws.title = title
    for n, row in enumerate(rows, 1):
        for col, value in enumerate(row, 1):
            cell = ws.cell(n, col)
            cell.value = value
            if isinstance(value, str):
                cell.data_type = "s"  # "=" ile başlayan ad formül sayılmasın
            elif isinstance(value, Decimal):
                cell.number_format = "#,##0.00"
            if n in bold:
                cell.font = Font(bold=True)
    for col in range(1, max(len(r) for r in rows) + 1):
        width = max((len(str(r[col - 1])) for r in rows if len(r) >= col), default=8)
        ws.column_dimensions[get_column_letter(col)].width = min(max(width + 3, 12), 48)
    return ws
