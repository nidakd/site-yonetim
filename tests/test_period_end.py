"""Ay sonu ve yıl sonu: eksik işler doğru sayılır, kapatılan ayın raporu değişmez, yıl rakamları defterle tutar."""

from datetime import date

import pytest
from django.urls import reverse

from apps.core.context import tenant_context
from apps.expenses import services as expenses
from apps.heating import services as heating
from apps.heating.models import HeatingPeriod
from apps.ledger.models import Account
from apps.reports.month_end import month_gaps

from .conftest import panel_client
from .test_overview import bill, build, dues

OCT, NOV, DEC, JAN = date(2026, 10, 1), date(2026, 11, 1), date(2026, 12, 1), date(2027, 1, 1)


@pytest.fixture
def world(org_a, site_a):
    with tenant_context(org_a.pk):
        yield site_a, build(site_a) + build(site_a, 3, "B Blok")


def titles(site, month):
    return [g.title for g in month_gaps(site, month, can_bill=True)]


@pytest.mark.django_db
def test_gaps_of_a_month(world, client, admin_a, org_a):
    site, _ = world
    assert titles(site, NOV) == []  # yeni sitede uyarı çıkmaz
    dues(site, OCT)
    draft = HeatingPeriod(site=site, period=NOV, due_date=DEC, method="meter", amount=50000)
    heating.save_period(draft, user=None)
    late = bill(site, 30000, NOV, date(2026, 11, 20))
    bill(site, 40000, NOV, date(2026, 12, 15))  # günü gelmedi, Kasım'ın eksiği değil
    assert titles(site, NOV) == [
        "Kasım 2026 aidatı borçlandırılmadı",
        "Kasım 2026 yakıt taslağı onaylanmadı",
        "Elektrik faturası ödenmedi",
    ]
    assert titles(site, OCT) == []
    panel_client(client, admin_a, org_a)
    for gap in month_gaps(site, NOV, can_bill=True):
        assert client.get(gap.url).status_code == 200, gap.url
    page = client.get(reverse("reports:month_end", args=[site.pk]) + "?ay=2026-11").content.decode()
    assert "Kasım 2026 aidatı borçlandırılmadı" in page and "raporlar/bina/?ay=2026-11" in page

    dues(site, NOV)
    bank = Account.objects.get(site=site, code="102.01")
    expenses.pay_bill(late, day=date(2026, 12, 2), paid_from=bank, amount=30000, user=None)
    heating.delete_draft(draft)
    assert titles(site, NOV) == []
    assert titles(site, DEC) == ["Aralık 2026 aidatı borçlandırılmadı", "Elektrik faturası ödenmedi"]
