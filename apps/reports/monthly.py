"""Aylık yönetim raporu: tek sayfa döküm ve Excel dosyası. Kişi ya da daire adı içermez."""

from __future__ import annotations

from datetime import date, timedelta
from functools import partial
from io import BytesIO

from django.db.models import F, Q

from apps.ledger.models import Account, JournalLine
from apps.ledger.services import cash_accounts
from domain.calendar import add_months

from . import analysis, charts
from .excel import add_sheet, money
from .figures import total


def monthly_report(site, month: date) -> dict:
    """`month` ayının kapanış rakamları; devam eden ayda bugüne kadar olan kayıtlar."""
    end = add_months(month, 1)
    flow = analysis.monthly_flow(site, last=month, months=1)[0]
    before, inside = Q(entry__date__lt=month), Q(entry__date__gte=month)
    net = F("debit") - F("credit")
    lines = JournalLine.objects.filter(account__site=site, entry__date__lt=end)
    sums = {
        r["account_id"]: r
        for r in lines.filter(account__cash_kind__isnull=False)
        .values("account_id")
        .annotate(
            opening=total(net, filter=before), into=total("debit", filter=inside), out=total("credit", filter=inside)
        )
        .order_by()
    }
    cash = []
    for account in cash_accounts(site, active_only=False):
        r = sums.get(account.pk, {"opening": 0, "into": 0, "out": 0})
        if account.is_active or any(r[k] for k in ("opening", "into", "out")):
            closing = r["opening"] + r["into"] - r["out"]
            cash.append(
                {"name": account.name, "opening": r["opening"], "into": r["into"], "out": r["out"], "closing": closing}
            )
    units = [
        r["s"]
        for r in lines.filter(account__role__in=[Account.Role.RECEIVABLES, Account.Role.ADVANCES], unit__isnull=False)
        .values("unit_id")
        .annotate(s=total(net))
        .order_by()
    ]
    return {
        "month": month,
        "name": charts.month_name(month),
        "last_day": end - timedelta(days=1),
        "flow": flow,
        "income": analysis.account_totals(site, Account.Kind.INCOME, month, end),
        "expense": analysis.account_totals(site, Account.Kind.EXPENSE, month, end),
        "cash": cash,
        "cash_total": {k: sum(c[k] for c in cash) for k in ("opening", "into", "out", "closing")},
        "receivable": sum(s for s in units if s > 0),
        "advance": -sum(s for s in units if s < 0),
        "debtors": sum(s > 0 for s in units),
        "payable": -(lines.filter(account__role=Account.Role.PAYABLES).aggregate(s=total(net))["s"]),
        "blocks": analysis.block_rates(site, month),
    }


def monthly_workbook(site, report: dict) -> bytes:
    from openpyxl import Workbook

    book = Workbook()
    flow = report["flow"]
    sheet = partial(add_sheet, book)

    sheet(
        "Özet",
        [
            [site.name],
            [f"{report['name']} yönetim raporu"],
            [],
            ["Kalem", "Tutar (TL)"],
            ["Vadesi bu ay gelen borç", money(flow.due)],
            ["Bunun ay içinde ödenen kısmı", money(flow.due_paid)],
            ["Tahsilat oranı (%)", flow.rate if flow.rate is not None else "—"],
            ["Ay içinde gelen toplam ödeme", money(flow.received)],
            ["Gelir", money(flow.income)],
            ["Gider", money(flow.expense)],
            ["Fark", money(flow.net)],
            ["Ay sonu kasa ve banka", money(report["cash_total"]["closing"])],
            ["Ay sonu açık alacak", money(report["receivable"])],
            ["Borçlu daire sayısı", report["debtors"]],
            ["Ay sonu bekleyen fatura", money(report["payable"])],
        ],
        bold=(1, 2, 4),
        first=True,
    )
    lines = [["Tür", "Kod", "Hesap", "Tutar (TL)"]]
    lines += [["Gelir", r["code"], r["name"], money(r["amount"])] for r in report["income"]]
    lines += [["Gider", r["code"], r["name"], money(r["amount"])] for r in report["expense"]]
    sheet("Gelir ve gider", lines)
    cash = [["Hesap", "Ay başı", "Giren", "Çıkan", "Ay sonu"]]
    cash += [[c["name"], *(money(c[k]) for k in ("opening", "into", "out", "closing"))] for c in report["cash"]]
    cash.append(["Toplam", *(money(report["cash_total"][k]) for k in ("opening", "into", "out", "closing"))])
    sheet("Kasa ve banka", cash, bold=(1, len(cash)))
    blocks = [["Blok", "Vadesi gelen", "Ödenen", "Oran (%)"]]
    blocks += [[b["name"], money(b["rate"].due), money(b["rate"].paid), b["rate"].percent] for b in report["blocks"]]
    sheet("Bloklar", blocks)
    out = BytesIO()
    book.save(out)
    return out.getvalue()
