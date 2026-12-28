"""Dönem dökümleri: aylık borç/tahsilat, gelir/gider, gider dağılımı, borç yaşlandırma, son kayıtlar."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from django.db.models import F, Sum
from django.db.models.functions import TruncMonth
from django.urls import reverse

from apps.billing.models import Charge
from apps.ledger.models import Account, JournalEntry, JournalLine
from apps.payments.models import Payment
from apps.property.models import Block, Unit
from domain.calendar import add_months

from .figures import NOT_OPENING, Rate, due_rates, open_debts, total

AGING = (("0–30 gün", 0, 30), ("31–60 gün", 31, 60), ("61–90 gün", 61, 90), ("90 günden eski", 91, None))


@dataclass
class MonthFlow:
    month: date
    due: int = 0
    received: int = 0
    income: int = 0
    expense: int = 0
    due_paid: int = 0  # vadesi bu ay gelen borcun ay sonuna kadar ödenen kısmı

    @property
    def net(self) -> int:
        return self.income - self.expense

    @property
    def rate(self) -> int | None:
        return Rate(self.due, self.due_paid).percent


def monthly_flow(site, *, last: date, months: int = 12) -> list[MonthFlow]:
    """`last` ayıyla biten aylar. Gelir ve gider defterden, tahsilat geçerli ödemelerden gelir."""
    start, end = add_months(last, 1 - months), add_months(last, 1)
    rows = {m: MonthFlow(m) for m in (add_months(start, n) for n in range(months))}
    for (_, month), rate in due_rates([site.pk], start).items():
        if month in rows:
            rows[month].due, rows[month].due_paid = rate.due, rate.paid
    payments = (
        Payment.objects.filter(site=site, status=Payment.Status.VALID, date__gte=start, date__lt=end)
        .exclude(channel=Payment.Channel.OPENING)
        .annotate(month=TruncMonth("date"))
    )
    for r in payments.values("month").annotate(s=Sum("amount")).order_by():
        rows[r["month"]].received = r["s"]
    lines = JournalLine.objects.filter(
        account__site=site,
        account__kind__in=[Account.Kind.INCOME, Account.Kind.EXPENSE],
        entry__date__gte=start,
        entry__date__lt=end,
    ).annotate(month=TruncMonth("entry__date"))
    for r in lines.values("month", "account__kind").annotate(s=total(F("debit") - F("credit"))).order_by():
        if r["account__kind"] == Account.Kind.INCOME:
            rows[r["month"]].income = -r["s"]
        else:
            rows[r["month"]].expense = r["s"]
    return list(rows.values())


def account_totals(site, kind: str, start: date, end: date) -> list[dict]:
    """Gelir ya da gider hesaplarının [start, end) dönemindeki tutarları, büyükten küçüğe."""
    sign = -1 if kind == Account.Kind.INCOME else 1
    lines = JournalLine.objects.filter(account__site=site, account__kind=kind)
    lines = lines.filter(entry__date__gte=start, entry__date__lt=end)
    rows = [
        {"account_id": r["account_id"], "code": r["account__code"], "name": r["account__name"], "amount": sign * r["s"]}
        for r in lines.values("account_id", "account__code", "account__name")
        .annotate(s=total(F("debit") - F("credit")))
        .order_by()
    ]
    return sorted((r for r in rows if r["amount"]), key=lambda r: (-r["amount"], r["code"]))


@dataclass
class AgingRow:
    unit: Unit
    not_due: int = 0
    buckets: list[int] = None
    oldest_days: int = 0

    @property
    def total(self) -> int:
        return self.not_due + sum(self.buckets)


@dataclass
class Aging:
    rows: list[AgingRow]

    @property
    def not_due(self) -> int:
        return sum(r.not_due for r in self.rows)

    @property
    def buckets(self) -> list[int]:
        return [sum(r.buckets[i] for r in self.rows) for i in range(len(AGING))]

    @property
    def counts(self) -> list[int]:
        return [sum(r.buckets[i] > 0 for r in self.rows) for i in range(len(AGING))]

    @property
    def total(self) -> int:
        return sum(r.total for r in self.rows)


def aging(site, *, today: date) -> Aging:
    """Açık borçların gecikme gününe göre dağılımı; avanslar düşülmez, vadesi gelmeyen ayrı durur."""
    debts = open_debts([site.pk])
    units = Unit.objects.select_related("block").in_bulk({d["unit_id"] for d in debts})
    rows: dict[int, AgingRow] = {}
    for d in debts:
        row = rows.setdefault(d["unit_id"], AgingRow(units[d["unit_id"]], buckets=[0] * len(AGING)))
        days = (today - d["due_date"]).days
        if days < 0:
            row.not_due += d["remaining"]
            continue
        row.oldest_days = max(row.oldest_days, days)
        index = next(i for i, (_, low, high) in enumerate(AGING) if high is None or days <= high)
        row.buckets[index] += d["remaining"]
    return Aging(sorted(rows.values(), key=lambda r: (-r.oldest_days, -r.total)))


def block_rates(site, month: date) -> list[dict]:
    """Vadesi `month` ayında gelen borçların blok bazında tahsilat oranı."""
    rates = due_rates([site.pk], month, group="unit__block_id")
    names = {b.pk: b for b in Block.objects.filter(site=site)}
    rows = [
        {"name": names[pk].name if pk else "Bloksuz", "order": names[pk].order if pk else 10**6, "rate": rate}
        for (pk, due_month), rate in rates.items()
        if due_month == month
    ]
    return sorted(rows, key=lambda r: (r["order"], r["name"]))


SOURCES = {
    "payment": ("payments:payment_detail", True),
    "charge_batch": ("billing:batch_detail", True),
    "bill": ("expenses:bill_detail", True),
    "advance": ("property:unit_detail", True),
    "expense": ("expenses:expense_list", False),
    "bill_payment": ("expenses:bill_list", False),
    "transfer": ("expenses:cash_bank", False),
}


def recent_entries(site, limit: int = 8) -> list[dict]:
    rows = []
    entries = JournalEntry.objects.filter(site=site).annotate(amount=Sum("lines__debit"))
    for e in entries.order_by("-date", "-id")[:limit]:
        name, with_id = SOURCES.get(e.source_type, ("ledger:journal", False))
        args = [site.pk, e.source_id] if with_id and e.source_id else [site.pk]
        rows.append(
            {
                "date": e.date,
                "text": e.description,
                "amount": e.amount,
                "reversal": e.reverses_id is not None,
                "url": reverse(name if args[1:] or not with_id else "ledger:journal", args=args),
            }
        )
    return rows


def has_charges(site) -> bool:
    return Charge.objects.filter(NOT_OPENING, site=site).exists()
