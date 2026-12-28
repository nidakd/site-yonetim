"""Gösterim verisi: servislerle kurulur, mizan dengededir, demo olmayan veritabanında çalışmaz."""

from dataclasses import replace
from datetime import date

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.db.models import Sum

from apps.billing.management.commands import seed_showcase as showcase
from apps.billing.models import Charge, ChargeBatch
from apps.core.context import tenant_context
from apps.expenses.models import Bill, Expense
from apps.heating.models import HeatingPeriod
from apps.ledger.services import account_balances
from apps.payments.models import Payment
from apps.reports.services import unit_balances

TODAY = date(2026, 12, 28)
SMALL = replace(showcase.SITES[0], blocks=(("A Blok", 12),), months=6)


def fingerprint(site):
    return (
        list(Payment.objects.filter(site=site).order_by("id").values_list("date", "amount", "unit__number", "status")),
        list(Bill.objects.filter(site=site).order_by("id").values_list("date", "amount", "paid_amount")),
        list(ChargeBatch.objects.filter(site=site).order_by("id").values_list("period", "total", "status")),
    )


@pytest.mark.django_db
def test_showcase_is_balanced_and_repeatable(org_a, org_b):
    prints = []
    for org in (org_a, org_b):
        with tenant_context(org.pk):
            site = showcase.build_site(SMALL, None, today=TODAY, seed=7, phone_base=1000)
            assert sum(account_balances(site).values()) == 0
            open_debt = Charge.objects.filter(site=site, is_cancelled=False).aggregate(s=Sum("amount"))["s"]
            paid = (
                Payment.objects.filter(site=site, status="valid", allocations__is_active=True).aggregate(
                    s=Sum("allocations__amount")
                )["s"]
                or 0
            )
            assert sum(b for b in unit_balances(site).values() if b > 0) == open_debt - paid
            assert Payment.objects.filter(site=site, status="cancelled").exists()
            assert Expense.objects.filter(site=site, status="cancelled").exists()
            assert ChargeBatch.objects.filter(site=site, status="cancelled").exists()
            assert any(b.is_open for b in Bill.objects.filter(site=site))
            assert not Payment.objects.filter(site=site, date__gt=TODAY).exists()
            prints.append(fingerprint(site))
    assert prints[0] == prints[1]


@pytest.mark.django_db
@pytest.mark.parametrize("method", ["meter", "area", "equal"])
def test_showcase_fuel_methods(org_a, method):
    with tenant_context(org_a.pk):
        spec = replace(SMALL, fuel_method=method, months=4)
        site = showcase.build_site(spec, None, today=TODAY, seed=7, phone_base=1000)
        periods = list(HeatingPeriod.objects.filter(site=site).select_related("batch").order_by("period"))
        assert [p.is_draft for p in periods] == [False, method == "meter"]
        assert all(p.batch.total == p.amount for p in periods if p.batch)
        assert sum(account_balances(site).values()) == 0


@pytest.mark.django_db
def test_showcase_refuses_other_databases(monkeypatch):
    monkeypatch.setitem(connection.settings_dict, "NAME", "site_yonetim")
    with pytest.raises(CommandError, match="demo veritabanı değil"):
        call_command("seed_showcase")


@pytest.mark.django_db
def test_showcase_credentials_stay_in_ignored_folder():
    with pytest.raises(CommandError, match="docs/"):
        call_command("seed_showcase", credentials="giris.md")
