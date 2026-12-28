"""Ay sonu ve yıl sonu: eksik işler doğru sayılır, kapatılan ayın raporu değişmez, yıl rakamları defterle tutar."""

from datetime import date
from io import BytesIO

import pytest
from django.db import connection, transaction
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from apps.audit.models import AuditEvent
from apps.billing import services as billing
from apps.core.context import tenant_context
from apps.expenses import services as expenses
from apps.heating import services as heating
from apps.heating.models import HeatingPeriod
from apps.ledger import services as ledger
from apps.ledger.models import Account
from apps.payments import services as payments
from apps.reports.closing import ClosingError, building_for, close_month, monthly_for
from apps.reports.debts import building_report
from apps.reports.models import MonthClose
from apps.reports.month_end import month_gaps
from apps.reports.monthly import monthly_report
from apps.reports.overview import site_overview
from apps.tenancy.models import Role

from .conftest import add_member, make_user, panel_client
from .test_overview import bill, build, dues, pay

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


def month_page(client, site, name="reports:month_end", query="?ay=2026-11"):
    response = client.get(reverse(name, args=[site.pk]) + query)
    assert response.status_code == 200, name
    return response


@pytest.mark.django_db
def test_closed_month_keeps_its_reports_and_locks_the_period(world, client, admin_a, org_a):
    site, units = world
    november = dues(site, NOV)
    paid = pay(site, units[0], 60000, date(2026, 11, 20))
    bill(site, 30000, NOV, date(2026, 11, 20))
    monthly, building = monthly_report(site, NOV), building_report(site, NOV)
    assert monthly_for(site, NOV) == (monthly, None)
    panel_client(client, admin_a, org_a)
    url = reverse("reports:month_close", args=[site.pk])
    confirm = month_page(client, site, "reports:month_close").content.decode()
    assert "geri alınamaz" in confirm and "30.11.2026 ve öncesindeki bütün aylar kilitlenir" in confirm
    assert "1 eksik iş var" in confirm and not MonthClose.objects.exists()  # bakmak kapatmaz
    before = {n: month_page(client, site, n).content for n in ("reports:building_png", "reports:monthly_excel")}
    assert client.post(url, {"ay": "2026-11"}).status_code == 302
    assert ledger.locked_until(site) == date(2026, 11, 30)
    assert AuditEvent.objects.filter(action="month.closed", site_id=site.pk).count() == 1

    # Sonradan girilen iptaller canlı hesabı değiştirir, saklanan raporu değiştirmez.
    payments.cancel_payment(paid, None, "Yanlış daire", day=date(2026, 12, 4))
    billing.cancel(november, None, "Hatalı", day=date(2026, 12, 5))
    assert monthly_report(site, NOV)["flow"].due == 0
    assert monthly_for(site, NOV)[0] == monthly and building_for(site, NOV)[0] == building
    assert month_page(client, site, "reports:building_png").content == before["reports:building_png"]
    stored = load_workbook(BytesIO(month_page(client, site, "reports:monthly_excel").content))
    original = load_workbook(BytesIO(before["reports:monthly_excel"]))
    assert [list(s.values) for s in stored] == [list(s.values) for s in original]
    for name in ("reports:monthly", "reports:building", "reports:month_end"):
        assert "Ayşe Yönetici tarafından kapatıldı" in month_page(client, site, name).content.decode()
    assert "?ay=2026-11" in month_page(client, site, query="?ay=2026-12").content.decode()

    with pytest.raises(payments.PaymentError, match="kilitli"):
        pay(site, units[1], 1000, date(2026, 11, 30))
    pay(site, units[1], 1000, DEC)
    with pytest.raises(ClosingError, match="zaten kapatılmış"):
        close_month(site, NOV, admin_a)


@pytest.mark.django_db
def test_earlier_month_can_be_closed_without_moving_the_lock_back(world, admin_a):
    site, _ = world
    dues(site, OCT)
    dues(site, NOV)
    close_month(site, NOV, admin_a)
    close_month(site, OCT, admin_a)
    assert ledger.locked_until(site) == date(2026, 11, 30)
    assert monthly_for(site, OCT)[0]["flow"].due == 700000


@pytest.mark.django_db
def test_unfinished_month_cannot_be_closed(world, admin_a):
    site, _ = world
    with pytest.raises(ClosingError, match="daha bitmedi"):
        close_month(site, timezone.localdate().replace(day=1), admin_a)
    assert ledger.locked_until(site) is None and not MonthClose.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("statement", ["UPDATE reports_monthclose SET data = '{}'", "DELETE FROM reports_monthclose"])
def test_stored_report_is_immutable(world, admin_a, statement):
    site, _ = world
    close_month(site, NOV, admin_a)
    with pytest.raises(Exception, match="değiştirilemez"), transaction.atomic(), connection.cursor() as cur:
        cur.execute(statement)


@pytest.mark.django_db
def test_only_lock_permission_can_close(world, client, org_a, admin_b):
    site, _ = world
    url = reverse("reports:month_close", args=[site.pk])
    for n, role in enumerate((Role.SITE_ADMIN, Role.AUDITOR, Role.FIELD_STAFF)):
        user = make_user(f"kapat{n}@example.test")
        add_member(user, org_a, role)
        panel_client(client, user, org_a)
        assert client.get(url).status_code == 403 == client.post(url, {"ay": "2026-11"}).status_code
        if role != Role.FIELD_STAFF:
            page = month_page(client, site).content.decode()
            assert "ay-sonu/kapat/" not in page and "kuruluş yöneticisi ya da muhasebeci" in page
    panel_client(client, admin_b, admin_b.memberships.get().organization)
    assert client.post(url, {"ay": "2026-11"}).status_code == 404
    assert not MonthClose.objects.exists()


@pytest.mark.django_db
def test_overview_reminds_until_closed_or_mid_month(world, admin_a):
    site, _ = world

    def reminder(day):
        found = [t for t in site_overview(site, today=day, can_bill=True)["todos"] if t.action == "Ay sonunu aç"]
        return found[0].title if found else None

    dues(site, DEC)
    assert reminder(date(2026, 12, 3)) is None  # Kasım'da kayıt yok
    dues(site, NOV)
    assert reminder(date(2026, 12, 1)) == "Kasım 2026 raporu hazır" == reminder(date(2026, 12, 15))
    assert reminder(date(2026, 12, 16)) is None and reminder(date(2026, 11, 30)) is None
    bill(site, 30000, NOV, date(2026, 11, 20))
    assert reminder(date(2026, 12, 3)) == "Kasım 2026 için 1 eksik iş var"
    close_month(site, NOV, admin_a)
    assert reminder(date(2026, 12, 3)) is None
