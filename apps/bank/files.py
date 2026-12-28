"""Ekstre dosyasını satır-sütun tablosuna çevirir. İçerik güvenilmezdir: boyut ve satır sınırı vardır."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, datetime
from itertools import islice

from apps.imports.xlsx import MAX_BYTES, MAX_ROWS, SheetError, open_workbook

MAX_COLUMNS = 40
XLS_MAGIC = b"\xd0\xcf\x11\xe0"

Grid = list[list[object]]


def read_grids(data: bytes) -> list[Grid]:
    """Dolu sayfalar, dosyadaki sırayla. Tarihler ISO metne çevrilir; tablo JSON olarak saklanabilir."""
    if len(data) > MAX_BYTES:
        raise SheetError("Dosya 5 MB'tan büyük olamaz.")
    if data.startswith(b"PK"):
        sheets = _xlsx(data)
    elif data.startswith(XLS_MAGIC):
        sheets = _xls(data)
    else:
        raise SheetError("Dosya Excel biçiminde değil. Excel'de açıp 'Farklı kaydet → Excel Çalışma Kitabı' seçin.")
    grids = []
    for rows in sheets:
        grid = [[_simple(v) for v in row[:MAX_COLUMNS]] for row in islice(rows, MAX_ROWS + 1)]
        if len(grid) > MAX_ROWS:
            raise SheetError(f"Dosyada en fazla {MAX_ROWS} satır olabilir; daha kısa bir tarih aralığı indirin.")
        while grid and not any(grid[-1]):
            grid.pop()
        if grid:
            grids.append(grid)
    if not grids:
        raise SheetError("Dosya boş.")
    return grids


def _simple(value: object) -> object:
    if isinstance(value, datetime | date):
        return value.isoformat(sep=" ") if isinstance(value, datetime) else value.isoformat()
    if value is None or isinstance(value, int | float):
        return value
    return str(value)[:1000].replace("\x00", "")


def _xlsx(data: bytes) -> Iterator[Iterator[list]]:
    book = open_workbook(data)
    for sheet in book.worksheets:
        sheet.reset_dimensions()  # bazı bankalar sayfa boyutunu yanlış yazar; satırlar eksik okunmasın
        yield (list(row) for row in sheet.iter_rows(values_only=True))


def _xls(data: bytes) -> Iterator[Iterator[list]]:
    import xlrd

    try:
        book = xlrd.open_workbook(file_contents=data)
    except Exception as exc:  # bozuk dosyada xlrd çok farklı hatalar verir
        raise SheetError("Excel dosyası açılamadı. Excel'de açıp .xlsx olarak kaydedin.") from exc

    def value(cell):
        if cell.ctype == xlrd.XL_CELL_DATE:
            try:
                return xlrd.xldate_as_datetime(cell.value, book.datemode)
            except (ValueError, OverflowError, xlrd.XLDateError):
                return None
        if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK, xlrd.XL_CELL_ERROR):
            return None
        return cell.value

    for sheet in book.sheets():
        yield ([value(c) for c in sheet.row(i)] for i in range(sheet.nrows))
