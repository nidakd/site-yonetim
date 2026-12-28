"""Raporların PDF ve resim dosyaları.

Resim, aynı çizimin tek sayfalık PDF'inden üretilir; böylece ikisi hep aynı rakamı ve aynı görünümü taşır.
"""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from threading import Lock
from xml.sax.saxutils import escape

from django.utils import timezone
from reportlab.lib.colors import HexColor
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import CondPageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from domain.money import format_try

from . import charts
from .debts import BuildingReport, Debt, DebtReport
from .excel import add_sheet, money
from .yearly import YearReport

FONTS = Path(__file__).parent / "fonts"
INK, MUTED, LINE, HEAD = HexColor("#1d2433"), HexColor("#5b6475"), HexColor("#e4e7ec"), HexColor("#f3f4f6")
MARGIN = 34
IMAGE_WIDTH = 460  # punto; telefonda yazı okunur kalsın diye A4'ten dar
IMAGE_SCALE = 3
_pdfium = Lock()  # PDFium aynı anda birden çok iş parçacığından kullanılamaz


@lru_cache(maxsize=1)
def _styles() -> dict[str, ParagraphStyle]:
    pdfmetrics.registerFont(TTFont("Rapor", FONTS / "DejaVuSans.ttf"))
    pdfmetrics.registerFont(TTFont("Rapor-Kalin", FONTS / "DejaVuSans-Bold.ttf"))

    def style(name, size, *, bold=False, color=INK, **kw):
        font = "Rapor-Kalin" if bold else "Rapor"
        return ParagraphStyle(name, fontName=font, fontSize=size, leading=size * 1.35, textColor=color, **kw)

    return {
        "title": style("title", 16, bold=True),
        "sub": style("sub", 9.5, color=MUTED),
        "big": style("big", 20, bold=True),
        "cell": style("cell", 9),
        "num": style("num", 9, alignment=TA_RIGHT),
        "cell_bold": style("cell_bold", 9, bold=True),
        "num_bold": style("num_bold", 9, bold=True, alignment=TA_RIGHT),
        "head": style("head", 8, bold=True, color=MUTED),
        "num_head": style("num_head", 8, bold=True, color=MUTED, alignment=TA_RIGHT),
    }


def _text(value: str, style: str) -> Paragraph:
    return Paragraph(escape(value), _styles()[style])


def _table(head: list[str], rows: list[list[str]], foot: list[str], widths: list[float], *, texts: int = 1) -> Table:
    """İlk `texts` sütun yazı, kalanı tutar. Başlık her sayfada yinelenir."""

    def line(cells, cell, num):
        return [_text(c, cell if n < texts else num) for n, c in enumerate(cells)]

    data = [
        line(head, "head", "num_head"),
        *(line(r, "cell", "num") for r in rows),
        line(foot, "cell_bold", "num_bold"),
    ]
    table = Table(data, colWidths=widths, repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), HEAD),
                ("LINEBELOW", (0, 0), (-1, -2), 0.5, LINE),
                ("LINEABOVE", (0, -1), (-1, -1), 1, INK),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    return table


def _pdf(story: list, pagesize: tuple[float, float], title: str) -> bytes:
    out = BytesIO()

    def page_number(canvas, doc):
        if doc.page > 1:
            canvas.setFont("Rapor", 8)
            canvas.setFillColor(MUTED)
            canvas.drawRightString(pagesize[0] - MARGIN, 18, f"Sayfa {doc.page}")

    doc = SimpleDocTemplate(
        out,
        pagesize=pagesize,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=MARGIN,
        bottomMargin=MARGIN,
        title=title,
        author="",
    )
    doc.build(story, onFirstPage=page_number, onLaterPages=page_number)
    return out.getvalue()


def _day(day: date) -> str:
    return day.strftime("%d.%m.%Y")


# --- bina raporu ------------------------------------------------------------------------------


def _building_story(site, report: BuildingReport, width: float) -> list:
    percent = report.rate.percent
    rate = "Bu ay vadesi gelen borç yok" if percent is None else f"%{percent}"
    story = [
        _text(site.name, "sub"),
        _text(f"{report.name} borç durumu", "title"),
        Spacer(1, 3),
        _text(f"{_day(report.as_of)} itibarıyla", "sub"),
        Spacer(1, 16),
        _text("Ayın tahsilat oranı", "sub"),
        _text(rate, "cell_bold" if percent is None else "big"),
    ]
    if percent is not None:
        story.append(
            _text(
                f"Vadesi bu ay gelen {format_try(report.rate.due)} borcun {format_try(report.rate.paid)} kısmı ödendi.",
                "sub",
            )
        )
    story.append(Spacer(1, 16))
    other = bool(report.total.other)

    def cells(name: str, debt: Debt) -> list[str]:
        amounts = [debt.fuel, debt.dues, *([debt.other] if other else []), debt.total]
        return [name, *(format_try(a) for a in amounts)]

    head = ["Blok", "Yakıt", "Aidat", *(["Devreden ve diğer"] if other else []), "Toplam borç"]
    first = 0.22 if other else 0.28
    amounts = len(head) - 1
    widths = [width * first, *([width * (1 - first) / amounts] * amounts)]
    rows = [cells(b.name, b.debt) for b in report.blocks]
    story += [
        _table(head, rows, cells("Toplam", report.total), widths),
        Spacer(1, 10),
        _text("Tutarlar ödenmemiş borçlardır; fazla ödemeler düşülmüştür.", "sub"),
    ]
    return story


def building_pdf(site, report: BuildingReport) -> bytes:
    title = f"{report.name} borç durumu"
    return _pdf(_building_story(site, report, A4[0] - 2 * MARGIN), A4, title)


def building_png(site, report: BuildingReport) -> bytes:
    """Tek parça resim: içerik kadar uzun."""
    import pypdfium2

    width = IMAGE_WIDTH - 2 * MARGIN
    height = 2 * MARGIN + 12 + sum(f.wrap(width, 10**6)[1] for f in _building_story(site, report, width))
    data = _pdf(_building_story(site, report, width), (IMAGE_WIDTH, height), report.name)
    with _pdfium:
        pdf = pypdfium2.PdfDocument(data)
        try:
            if len(pdf) != 1:
                raise ValueError("Resim tek sayfaya sığmadı.")
            image = pdf[0].render(scale=IMAGE_SCALE).to_pil().convert("RGB")
        finally:
            pdf.close()
    out = BytesIO()
    image.save(out, "PNG", optimize=True)
    return out.getvalue()


# --- kişi bazlı borç --------------------------------------------------------------------------


def debt_columns(report: DebtReport) -> list[tuple[str, str]]:
    """(alan, başlık): "devreden ve diğer" yalnızca böyle borç varsa görünür."""
    return [(k, label) for k, label in report.labels.items() if k != "other" or report.total.other]


def debt_pdf(site, report: DebtReport) -> bytes:
    columns, page = debt_columns(report), landscape(A4)
    width = page[0] - 2 * MARGIN

    def amounts(debt: Debt) -> list[str]:
        return [format_try(getattr(debt, k)) if getattr(debt, k) else "–" for k, _ in columns] + [
            format_try(debt.total)
        ]

    each = 0.62 / (len(columns) + 1)
    story = [
        _text(site.name, "sub"),
        _text(f"{report.name} kişi bazlı borç raporu", "title"),
        Spacer(1, 3),
        _text(
            f"{_day(report.as_of)} itibarıyla, hazırlanma {_day(timezone.localdate())}. "
            "Yalnızca yönetim içindir; sakinlerle paylaşılmaz.",
            "sub",
        ),
        Spacer(1, 14),
        _table(
            ["Daire", "Ad", *(label for _, label in columns), "Toplam"],
            [[r.unit.label, r.names or "–", *amounts(r.debt)] for r in report.rows],
            [f"{len(report.rows)} daire", "", *amounts(report.total)],
            [width * 0.15, width * 0.23, *([width * each] * (len(columns) + 1))],
            texts=2,
        ),
    ]
    return _pdf(story, page, f"{report.name} kişi bazlı borç raporu")


def debt_workbook(site, report: DebtReport) -> bytes:
    from openpyxl import Workbook

    columns = debt_columns(report)

    def amounts(debt: Debt) -> list:
        return [money(getattr(debt, k)) for k, _ in columns] + [money(debt.total)]

    rows = [
        [site.name],
        [f"{report.name} kişi bazlı borç raporu"],
        [f"{_day(report.as_of)} itibarıyla. Yalnızca yönetim içindir."],
        [],
        ["Daire", "Ad", *(f"{label} (TL)" for _, label in columns), "Toplam (TL)"],
        *([r.unit.label, r.names, *amounts(r.debt)] for r in report.rows),
        [f"{len(report.rows)} daire", "", *amounts(report.total)],
    ]
    book = Workbook()
    add_sheet(book, "Borçlar", rows, bold=(1, 2, 5, len(rows)), first=True).freeze_panes = "C6"
    out = BytesIO()
    book.save(out)
    return out.getvalue()


# --- yıl sonu ---------------------------------------------------------------------------------


def yearly_pdf(site, report: YearReport) -> bytes:
    width = A4[0] - 2 * MARGIN
    flow, balances = report.totals, report.balances
    percent = report.rate.percent

    def section(title: str, table: Table) -> list:
        # Başlık, tablosunun ilk satırlarından ayrı sayfada kalmasın.
        return [CondPageBreak(110), Spacer(1, 16), _text(title, "cell_bold"), Spacer(1, 5), table]

    def accounts(title: str, rows: list[dict], amount: int) -> list:
        lines = [[r["name"], format_try(r["amount"])] for r in rows]
        return section(
            title, _table(["Hesap", "Tutar"], lines, ["Toplam", format_try(amount)], [width * 0.7, width * 0.3])
        )

    def months(m) -> list[str]:
        return [format_try(m.income), format_try(m.expense), format_try(m.net), format_try(m.received)]

    def cash(row: dict) -> list[str]:
        return [format_try(row[k]) for k in ("opening", "into", "out", "closing")]

    other = bool(report.carried.total.other)

    def debts(debt: Debt) -> list[str]:
        amounts = [debt.fuel, debt.dues, *([debt.other] if other else []), debt.total]
        return [format_try(a) for a in amounts]

    head = ["Blok", "Yakıt", "Aidat", *(["Devreden ve diğer"] if other else []), "Toplam borç"]
    story = [
        _text(site.name, "sub"),
        _text(report.title, "title"),
        Spacer(1, 3),
        _text(f"{_day(report.as_of)} itibarıyla, hazırlanma {_day(timezone.localdate())}", "sub"),
        Spacer(1, 14),
        _text("Yılın tahsilat oranı", "sub"),
        _text("Vadesi gelen borç yok" if percent is None else f"%{percent}", "cell_bold" if percent is None else "big"),
    ]
    if percent is not None:
        text = f"Vadesi bu yıl gelen {format_try(report.rate.due)} borcun {format_try(report.rate.paid)} kısmı ödendi."
        story.append(_text(text, "sub"))
    story += section(
        "Aylar",
        _table(
            ["Ay", "Gelir", "Gider", "Fark", "Gelen ödeme"],
            [[charts.month_name(m.month), *months(m)] for m in report.flow],
            ["Toplam", *months(flow)],
            [width * 0.2, *([width * 0.2] * 4)],
        ),
    )
    story += section(
        "Kasa ve banka",
        _table(
            ["Hesap", "Açılış", "Giren", "Çıkan", "Kapanış"],
            [[c["name"], *cash(c)] for c in report.cash],
            ["Toplam", *cash(report.cash_total)],
            [width * 0.2, *([width * 0.2] * 4)],
        ),
    )
    story += accounts("Gelir", report.income, flow.income)
    story += accounts("Gider", report.expense, flow.expense)
    first = 0.22 if other else 0.28
    story += section(
        report.carried_title,
        _table(
            head,
            [[b.name, *debts(b.debt)] for b in report.carried.blocks],
            ["Toplam", *debts(report.carried.total)],
            [width * first, *([width * (1 - first) / (len(head) - 1)] * (len(head) - 1))],
        ),
    )
    story += [
        Spacer(1, 10),
        _text(
            f"{balances['debtors']} dairenin borcu var. Sakinlerin fazla ödemesi {format_try(balances['advance'])}, "
            f"ödenmemiş fatura {format_try(balances['payable'])}.",
            "sub",
        ),
    ]
    return _pdf(story, A4, report.title)
