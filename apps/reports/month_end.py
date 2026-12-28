"""Ay sonu: raporu paylaşmadan ya da ayı kapatmadan önce tamamlanması gereken işler."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from django.db.models import F, Q
from django.urls import reverse

from apps.expenses.models import Bill
from apps.heating.models import HeatingPeriod
from apps.heating.services import waiting_count
from domain.calendar import add_months
from domain.money import format_try

from . import charts
from .figures import dues_missing


@dataclass(frozen=True)
class Gap:
    title: str
    detail: str
    url: str
    action: str


def month_gaps(site, month: date, *, can_bill: bool) -> list[Gap]:
    """Kesilmemiş aidat, onaylanmamış yakıt taslağı ve son ödeme günü ay içinde kalan ödenmemiş fatura.

    Önceki aylardan kalan taslak ve faturalar da sayılır. Son ödeme günü sonraki ayda olan fatura eksik değildir."""
    end = add_months(month, 1)
    gaps = []
    if dues_missing([site.pk], month):
        gaps.append(
            Gap(
                f"{charts.month_name(month)} aidatı borçlandırılmadı",
                "Borçlandırılmazsa raporda bu ayın aidat geliri görünmez.",
                reverse("billing:batch_create" if can_bill else "billing:batch_list", args=[site.pk]),
                "Borçlandır" if can_bill else "Borçlandırmaları aç",
            )
        )
    drafts = HeatingPeriod.objects.filter(site=site, batch__isnull=True, period__lt=end)
    for period in drafts.select_related("bill", "block", "site").order_by("period", "id"):
        missing = waiting_count(period)
        gaps.append(
            Gap(
                f"{period} taslağı onaylanmadı",
                f"{missing} dairenin okuması eksik." if missing else "Onaylanana kadar kimse borçlandırılmaz.",
                reverse("heating:period_detail", args=[site.pk, period.pk]),
                "Yakıtı aç",
            )
        )
    bills = Bill.objects.filter(
        Q(due_date__lt=end) | Q(due_date__isnull=True),
        site=site,
        date__lt=end,
        status=Bill.Status.VALID,
        paid_amount__lt=F("amount"),
    )
    for bill in bills.order_by("due_date", "id"):
        due = f"Son ödeme {bill.due_date:%d.%m.%Y}, kalan" if bill.due_date else "Kalan"
        gaps.append(
            Gap(
                f"{bill.description} faturası ödenmedi",
                f"{due} {format_try(bill.remaining)}",
                reverse("expenses:bill_detail", args=[site.pk, bill.pk]),
                "Faturayı aç",
            )
        )
    return gaps
