"""Site rakamları: tek site özeti ve kuruluş ana sayfası aynı hesabı kullanır.

Sorgular site kimliklerine göre gruplanır; site ya da daire sayısı arttıkça sorgu sayısı artmaz.

- **Tahsilat oranı**: vadesi o ay gelen borçların ne kadarı ödendi. Açılış borçları ve hiç borçlandırılmayan
  (muaf) daireler paydada yoktur. Yakıt gibi sonradan kesilen borç, son ödeme tarihinin ayına girer.
- **Açık alacak, kasa+banka, bekleyen fatura**: defter bakiyeleri. Karşılaştırma geçen ayın son günüyledir.
"""

from __future__ import annotations

from calendar import monthrange
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta

from django.db.models import BigIntegerField, Count, F, Q, Sum, Value
from django.db.models.functions import Coalesce, TruncMonth

from apps.billing.models import Charge, ChargeBatch
from apps.expenses.models import Bill
from apps.heating.models import HeatingPeriod
from apps.ledger.models import Account, JournalLine
from apps.payments.models import Allocation
from domain.calendar import add_months

OLD_DEBT_DAYS = 60
BILL_SOON_DAYS = 7
TREND_MONTHS = 6

NOT_OPENING = ~Q(batch__method=ChargeBatch.Method.OPENING)


def total(expression, **kwargs):
    return Coalesce(Sum(expression, **kwargs), Value(0), output_field=BigIntegerField())


@dataclass(frozen=True)
class Rate:
    """Vadesi bir ayda gelen borç ve bunun ödenen kısmı."""

    due: int = 0
    paid: int = 0

    @property
    def percent(self) -> int | None:
        return 100 * self.paid // self.due if self.due else None

    def __add__(self, other: Rate) -> Rate:
        return Rate(self.due + other.due, self.paid + other.paid)


@dataclass
class SiteFigures:
    month: date
    rate: Rate = Rate()
    rate_before: Rate = Rate()  # geçen ay, ayın aynı gününde
    trend: list[int | None] = field(default_factory=list)  # son altı ayın ay sonu oranları
    receivable: int = 0
    receivable_before: int = 0
    advance: int = 0
    debtors: int = 0
    cash: int = 0
    cash_before: int = 0
    payable: int = 0
    payable_before: int = 0
    overdue_bills: list[Bill] = field(default_factory=list)
    soon_bills: list[Bill] = field(default_factory=list)
    open_bill_count: int = 0
    old_debt: int = 0
    old_debt_units: int = 0
    fuel_drafts: int = 0
    uncharged: bool = False  # aidat düzenli kesiliyor ama bu ay kesilmemiş

    @property
    def rate_change(self) -> int | None:
        if self.rate.percent is None or self.rate_before.percent is None:
            return None
        return self.rate.percent - self.rate_before.percent

    @property
    def receivable_change(self) -> int:
        return self.receivable - self.receivable_before

    @property
    def cash_change(self) -> int:
        return self.cash - self.cash_before

    @property
    def payable_change(self) -> int:
        return self.payable - self.payable_before

    @property
    def overdue_bill_total(self) -> int:
        return sum(b.remaining for b in self.overdue_bills)

    @property
    def soon_bill_total(self) -> int:
        return sum(b.remaining for b in self.soon_bills)


def due_rates(site_ids: Iterable[int], start: date, *, group: str = "site_id") -> dict[tuple, Rate]:
    """(grup, ay) → vadesi o ay gelen borç ve o ayın sonuna kadar ödenen kısmı."""
    charges = Charge.objects.filter(NOT_OPENING, site__in=site_ids, is_cancelled=False, due_date__gte=start)
    due = {
        (r[group], r["month"]): r["s"]
        for r in charges.annotate(month=TruncMonth("due_date"))
        .values(group, "month")
        .annotate(s=Sum("amount"))
        .order_by()
    }
    paid: dict[tuple, int] = defaultdict(int)
    allocations = (
        Allocation.objects.filter(
            ~Q(charge__batch__method=ChargeBatch.Method.OPENING),
            charge__site__in=site_ids,
            charge__due_date__gte=start,
            charge__is_cancelled=False,
            is_active=True,
        )
        .annotate(month=TruncMonth("charge__due_date"), paid_in=TruncMonth("payment__date"))
        .values(f"charge__{group}", "month", "paid_in")
        .annotate(s=Sum("amount"))
        .order_by()
    )
    for r in allocations:
        if r["paid_in"] <= r["month"]:
            paid[r[f"charge__{group}"], r["month"]] += r["s"]
    return {key: Rate(amount, paid[key]) for key, amount in due.items()}


def _paid_until(site_ids, month: date, day: date) -> dict[int, int]:
    """Vadesi `month` ayında olan borçların `day` gününe kadar ödenen kısmı."""
    rows = (
        Allocation.objects.filter(
            ~Q(charge__batch__method=ChargeBatch.Method.OPENING),
            charge__site__in=site_ids,
            charge__due_date__gte=month,
            charge__due_date__lt=add_months(month, 1),
            charge__is_cancelled=False,
            is_active=True,
            payment__date__lte=day,
        )
        .values("charge__site_id")
        .annotate(s=Sum("amount"))
        .order_by()
    )
    return {r["charge__site_id"]: r["s"] for r in rows}


def rate_until(site, start: date, end: date) -> Rate:
    """Vadesi [start, end) döneminde gelen borç ve bunun dönem sonuna kadar ödenen kısmı (geç ödemeler dahil)."""
    charges = Charge.objects.filter(NOT_OPENING, site=site, is_cancelled=False, due_date__gte=start, due_date__lt=end)
    paid = Allocation.objects.filter(charge__in=charges, is_active=True, payment__date__lt=end)
    return Rate(charges.aggregate(s=total("amount"))["s"], paid.aggregate(s=total("amount"))["s"])


def open_debts(site_ids: Iterable[int]) -> list[dict]:
    """Kalanı olan borçlar (sözlük); toplama veritabanında yapılır."""
    return list(
        Charge.objects.filter(site__in=site_ids, is_cancelled=False)
        .annotate(paid=total("allocations__amount", filter=Q(allocations__is_active=True)))
        .filter(amount__gt=F("paid"))
        .annotate(remaining=F("amount") - F("paid"))
        .order_by()
        .values("site_id", "unit_id", "unit__block_id", "due_date", "remaining")
    )


def dues_missing(site_ids: Iterable[int], month: date) -> set[int]:
    """Son üç ayda aidat kesen ama `month` ayında kesmemiş siteler."""
    rows = (
        Charge.objects.filter(
            NOT_OPENING,
            site__in=site_ids,
            is_cancelled=False,
            charge_type__apply_agreements=True,
            period__gte=add_months(month, -3),
            period__lt=add_months(month, 1),
        )
        .values_list("site_id", "period")
        .distinct()
        .order_by()
    )
    periods = defaultdict(set)
    for pk, period in rows:
        periods[pk].add(period.replace(day=1))
    return {pk for pk, months in periods.items() if month not in months}


def site_figures(sites: Iterable, *, today: date) -> dict[int, SiteFigures]:
    ids = [s.pk for s in sites]
    month = today.replace(day=1)
    last_month, month_end = add_months(month, -1), month - timedelta(days=1)
    out = {pk: SiteFigures(month) for pk in ids}
    if not ids:
        return out

    rates = due_rates(ids, add_months(month, 1 - TREND_MONTHS))
    same_day = last_month.replace(day=min(today.day, monthrange(last_month.year, last_month.month)[1]))
    paid_before = _paid_until(ids, last_month, same_day)
    for pk, f in out.items():
        f.rate = rates.get((pk, month), Rate())
        f.rate_before = Rate(rates.get((pk, last_month), Rate()).due, paid_before.get(pk, 0))
        f.trend = [rates.get((pk, add_months(month, -n)), Rate()).percent for n in reversed(range(TREND_MONTHS))]

    before = Q(entry__date__lte=month_end)
    net = F("debit") - F("credit")
    units = (
        JournalLine.objects.filter(
            account__role__in=[Account.Role.RECEIVABLES, Account.Role.ADVANCES],
            account__site__in=ids,
            unit__isnull=False,
        )
        .values("account__site_id", "unit_id")
        .annotate(now=total(net), then=total(net, filter=before))
        .order_by()
    )
    for r in units:
        f = out[r["account__site_id"]]
        f.receivable += max(r["now"], 0)
        f.receivable_before += max(r["then"], 0)
        f.advance += max(-r["now"], 0)
        f.debtors += r["now"] > 0
    accounts = (
        JournalLine.objects.filter(
            Q(account__role=Account.Role.PAYABLES) | Q(account__cash_kind__isnull=False), account__site__in=ids
        )
        .values("account__site_id", "account__role")
        .annotate(now=total(net), then=total(net, filter=before))
        .order_by()
    )
    for r in accounts:
        f = out[r["account__site_id"]]
        if r["account__role"] == Account.Role.PAYABLES:
            f.payable, f.payable_before = -r["now"], -r["then"]
        else:
            f.cash, f.cash_before = f.cash + r["now"], f.cash_before + r["then"]

    bills = Bill.objects.filter(site__in=ids, status=Bill.Status.VALID, paid_amount__lt=F("amount"))
    for bill in bills.order_by("due_date", "id"):
        f = out[bill.site_id]
        f.open_bill_count += 1
        if bill.due_date and bill.due_date < today:
            f.overdue_bills.append(bill)
        elif bill.due_date and bill.due_date <= today + timedelta(days=BILL_SOON_DAYS):
            f.soon_bills.append(bill)

    old_units = set()
    for d in open_debts(ids):
        if (today - d["due_date"]).days > OLD_DEBT_DAYS:
            out[d["site_id"]].old_debt += d["remaining"]
            old_units.add((d["site_id"], d["unit_id"]))
    for pk, _ in old_units:
        out[pk].old_debt_units += 1

    drafts = HeatingPeriod.objects.filter(site__in=ids, batch__isnull=True)
    for r in drafts.values("site_id").annotate(n=Count("id")).order_by():
        out[r["site_id"]].fuel_drafts = r["n"]

    missing = dues_missing(ids, month)
    for pk, f in out.items():
        f.uncharged = pk in missing
    return out
