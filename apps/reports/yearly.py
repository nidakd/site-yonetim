"""Yıl sonu raporu: on iki ayın geliri ve gideri, kasa, tahsilat oranı, devreden borçlar. Kişi adı içermez."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from functools import partial
from io import BytesIO

from django.utils import timezone

from apps.ledger.models import Account
from domain.calendar import add_months

from . import analysis, charts
from .analysis import MonthFlow
from .debts import BuildingReport, building_report
from .excel import add_sheet, money
from .figures import Rate, rate_until
from .monthly import cash_movement, open_balances


@dataclass
class YearReport:
    year: int
    as_of: date  # yılın son günü, devam eden yılda bugün
    flow: list[MonthFlow]
    rate: Rate  # vadesi yıl içinde gelen borcun dönem sonuna kadar ödenen kısmı
    income: list[dict]
    expense: list[dict]
    cash: list[dict]
    cash_total: dict
    balances: dict
    carried: BuildingReport  # dönem sonundaki borçlar, blok blok

    @property
    def finished(self) -> bool:
        return self.as_of == date(self.year, 12, 31)

    @property
    def title(self) -> str:
        return f"{self.year} yıl sonu raporu" if self.finished else f"{self.year} yılı, bugüne kadar"

    @property
    def carried_title(self) -> str:
        return f"{self.year + 1} yılına devreden borçlar" if self.finished else "Bugünkü borçlar"

    @property
    def totals(self) -> MonthFlow:
        keys = ("income", "expense", "received")
        return MonthFlow(date(self.year, 1, 1), **{k: sum(getattr(m, k) for m in self.flow) for k in keys})


def yearly_report(site, year: int, *, today: date | None = None) -> YearReport:
    """Devam eden yılda içinde bulunulan ayla biter."""
    today = today or timezone.localdate()
    start = date(year, 1, 1)
    last = min(date(year, 12, 1), max(today.replace(day=1), start))
    end = add_months(last, 1)
    cash, cash_total = cash_movement(site, start, end)
    return YearReport(
        year=year,
        as_of=min(end - timedelta(days=1), max(today, start)),
        flow=analysis.monthly_flow(site, last=last, months=last.month),
        rate=rate_until(site, start, end),
        income=analysis.account_totals(site, Account.Kind.INCOME, start, end),
        expense=analysis.account_totals(site, Account.Kind.EXPENSE, start, end),
        cash=cash,
        cash_total=cash_total,
        balances=open_balances(site, end),
        carried=building_report(site, last, today=today),
    )


def yearly_workbook(site, report: YearReport) -> bytes:
    from openpyxl import Workbook

    book, total = Workbook(), report.totals
    sheet = partial(add_sheet, book)
    sheet(
        "Özet",
        [
            [site.name],
            [report.title],
            [f"{report.as_of:%d.%m.%Y} itibarıyla"],
            [],
            ["Kalem", "Tutar (TL)"],
            ["Gelir", money(total.income)],
            ["Gider", money(total.expense)],
            ["Fark", money(total.net)],
            ["Gelen toplam ödeme", money(total.received)],
            ["Vadesi bu yıl gelen borç", money(report.rate.due)],
            ["Bunun ödenen kısmı", money(report.rate.paid)],
            ["Tahsilat oranı (%)", report.rate.percent if report.rate.percent is not None else "—"],
            ["Kasa ve banka açılış", money(report.cash_total["opening"])],
            ["Kasa ve banka kapanış", money(report.cash_total["closing"])],
            [report.carried_title, money(report.balances["receivable"])],
            ["Borçlu daire sayısı", report.balances["debtors"]],
            ["Sakinlerin fazla ödemesi", money(report.balances["advance"])],
            ["Ödenmemiş fatura", money(report.balances["payable"])],
        ],
        bold=(1, 2, 5),
        first=True,
    )
    months = [["Ay", "Gelir", "Gider", "Fark", "Gelen ödeme"]]
    months += [
        [charts.month_name(m.month), money(m.income), money(m.expense), money(m.net), money(m.received)]
        for m in report.flow
    ]
    months.append(["Toplam", money(total.income), money(total.expense), money(total.net), money(total.received)])
    sheet("Aylar", months, bold=(1, len(months)))
    lines = [["Tür", "Kod", "Hesap", "Tutar (TL)"]]
    lines += [["Gelir", r["code"], r["name"], money(r["amount"])] for r in report.income]
    lines += [["Gider", r["code"], r["name"], money(r["amount"])] for r in report.expense]
    sheet("Gelir ve gider", lines)
    keys = ("opening", "into", "out", "closing")
    cash = [["Hesap", "Açılış", "Giren", "Çıkan", "Kapanış"]]
    cash += [[c["name"], *(money(c[k]) for k in keys)] for c in report.cash]
    cash.append(["Toplam", *(money(report.cash_total[k]) for k in keys)])
    sheet("Kasa ve banka", cash, bold=(1, len(cash)))
    debts = [["Blok", "Yakıt", "Aidat", "Devreden ve diğer", "Toplam"]]
    named = [(b.name, b.debt) for b in report.carried.blocks] + [("Toplam", report.carried.total)]
    debts += [[name, money(d.fuel), money(d.dues), money(d.other), money(d.total)] for name, d in named]
    sheet("Borçlar", debts, bold=(1, len(debts)))
    out = BytesIO()
    book.save(out)
    return out.getvalue()
