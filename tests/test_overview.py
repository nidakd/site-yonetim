"""Site özeti ve kuruluş ana sayfası: rakamlar defterle tutar, yetkisiz sitenin rakamı hiçbir yerde görünmez."""

from datetime import date

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.billing import opening
from apps.billing import services as billing
from apps.billing.models import ChargeBatch, ChargeType, DuesAgreement
from apps.core.context import tenant_context
from apps.core.templatetags.ui import tl
from apps.expenses import services as expenses
from apps.heating import services as heating
from apps.heating.models import HeatingPeriod
from apps.ledger.models import Account
from apps.payments import services as payments
from apps.property.models import Block, Unit
from apps.reports import analysis
from apps.reports.figures import Rate, site_figures
from apps.reports.overview import organization_overview, site_overview
from apps.reports.services import unit_balances
from apps.tenancy.models import Role

from .conftest import add_member, make_site, make_user, panel_client

TODAY = date(2026, 12, 20)
OCT, NOV, DEC = date(2026, 10, 1), date(2026, 11, 1), date(2026, 12, 1)


def build(site, count=4, block="A Blok"):
    billing.setup_site(site)
    block = Block.objects.create(site=site, name=block)
    return [Unit.objects.create(site=site, block=block, number=str(n + 1), gross_area=100) for n in range(count)]


def dues(site, month, amount=100000, due_day=10):
    batch = ChargeBatch.objects.create(
        site=site,
        charge_type=ChargeType.objects.get(site=site, name="Aidat"),
        period=month,
        due_date=month.replace(day=due_day),
        method="per_unit",
        amount=amount,
        description=f"{month:%m.%Y} aidat",
    )
    return billing.approve(batch, None)


def pay(site, unit, amount, day):
    bank = Account.objects.get(site=site, code="102.01")
    return payments.create_payment(site, unit, amount=amount, day=day, channel="transfer", account=bank, user=None)


def bill(site, amount, day, due):
    return expenses.create_bill(
        site,
        day=day,
        category=Account.objects.get(site=site, code="770.01"),
        amount=amount,
        description="Elektrik",
        due_date=due,
        user=None,
    )


@pytest.fixture
def world(org_a, site_a):
    with tenant_context(org_a.pk):
        yield site_a, build(site_a)


def figures(site, today=TODAY):
    return site_figures([site], today=today)[site.pk]


@pytest.mark.django_db
def test_exempt_units_are_not_in_the_denominator(world):
    site, units = world
    DuesAgreement.objects.create(unit=units[3], kind="exempt", valid_from=date(2020, 1, 1))
    dues(site, DEC)
    pay(site, units[0], 100000, date(2026, 12, 5))
    assert figures(site).rate == Rate(300000, 100000) and figures(site).rate.percent == 33


@pytest.mark.django_db
def test_rate_compares_the_same_day_of_last_month(world):
    site, units = world
    dues(site, NOV)
    dues(site, DEC)
    pay(site, units[0], 100000, date(2026, 11, 8))
    pay(site, units[1], 100000, date(2026, 11, 25))  # geçen ay bugün henüz ödenmemişti
    pay(site, units[0], 100000, date(2026, 12, 8))
    pay(site, units[1], 100000, date(2026, 12, 9))
    f = figures(site)
    assert (f.rate.percent, f.rate_before.percent, f.rate_change) == (50, 25, 25)
    assert f.trend[-2:] == [50, 50] and f.trend[0] is None


@pytest.mark.django_db
def test_late_payment_does_not_repair_the_old_month(world):
    site, units = world
    dues(site, NOV)
    pay(site, units[0], 100000, date(2026, 12, 3))
    assert figures(site).trend[-2] == 0
    flow = {m.month: m for m in analysis.monthly_flow(site, last=DEC)}
    assert (flow[NOV].due, flow[NOV].received, flow[DEC].received) == (400000, 0, 100000)


@pytest.mark.django_db
def test_opening_debts_are_receivable_but_not_in_the_rate(world):
    site, units = world
    debt = opening.OpeningDebt(units[0], OCT, 50000, "Devreden")
    opening.post_opening(site, day=date(2026, 12, 1), debts=[debt], advances=[], user=None)
    assert figures(site).rate.due == 0 and figures(site).receivable == 50000


@pytest.mark.django_db
def test_figures_match_the_ledger(world):
    site, units = world
    dues(site, NOV)
    dues(site, DEC)
    pay(site, units[0], 250000, date(2026, 11, 5))  # 50.000 avans kalır
    wrong = pay(site, units[1], 70000, date(2026, 12, 2))
    payments.cancel_payment(wrong, None, "yanlış", day=date(2026, 12, 3))
    bill(site, 30000, date(2026, 11, 20), date(2026, 12, 15))
    b = bill(site, 40000, date(2026, 12, 1), date(2026, 12, 24))
    bank = Account.objects.get(site=site, code="102.01")
    expenses.pay_bill(b, amount=10000, day=date(2026, 12, 4), paid_from=bank, user=None)
    f = figures(site)
    assert f.receivable == sum(v for v in unit_balances(site).values() if v > 0) == 600000
    assert f.advance == 50000 and f.debtors == 3
    assert f.receivable_before == 300000
    assert (f.cash, f.cash_before) == (240000, 250000)
    assert f.payable == 60000 == sum(x.remaining for x in expenses.open_bills(site)) and f.payable_before == 30000
    assert [x.amount for x in f.overdue_bills] == [30000] and [x.amount for x in f.soon_bills] == [40000]
    flow = {m.month: m for m in analysis.monthly_flow(site, last=DEC)}
    assert (flow[NOV].income, flow[NOV].expense, flow[DEC].expense) == (400000, 30000, 40000)
    assert flow[DEC].received == 0 and flow[NOV].received == 250000
    parts = analysis.account_totals(site, Account.Kind.EXPENSE, NOV, date(2027, 1, 1))
    assert [(p["code"], p["amount"]) for p in parts] == [("770.01", 70000)]


@pytest.mark.django_db
def test_aging_buckets(world):
    site, units = world
    for month in (date(2026, 8, 1), date(2026, 9, 1), OCT, NOV, DEC):
        dues(site, month, due_day=20)
    for unit in units[1:]:
        pay(site, unit, 500000, date(2026, 8, 5))
    result = analysis.aging(site, today=date(2026, 12, 20))
    # 122, 91, 61, 30 ve 0 gün
    assert result.buckets == [200000, 0, 100000, 200000] and result.not_due == 0
    assert result.counts == [1, 0, 1, 1] and result.total == 500000 and result.rows[0].unit == units[0]
    assert analysis.aging(site, today=date(2026, 12, 19)).not_due == 100000


@pytest.mark.django_db
def test_todos_in_order_and_calm_when_empty(world, client, admin_a, org_a):
    site, units = world
    assert site_overview(site, today=TODAY, can_bill=True)["todos"] == []
    dues(site, date(2026, 9, 1))
    bill(site, 30000, date(2026, 12, 1), date(2026, 12, 19))
    bill(site, 30000, date(2026, 12, 1), date(2026, 12, 27))
    period = HeatingPeriod(site=site, period=NOV, due_date=DEC, method="meter", amount=50000)
    heating.save_period(period, user=None)
    todos = site_overview(site, today=TODAY, can_bill=True)["todos"]
    assert [t.title for t in todos] == [
        "1 faturanın son ödeme günü geçti",
        "Aralık 2026 aidatı daha borçlandırılmadı",
        "Kasım 2026 yakıt: 4 dairenin okuması eksik",
        "1 faturanın son ödemesi 7 gün içinde",
        "4 dairenin borcu 60 günü geçti",
    ]
    assert [t.urgent for t in todos] == [True, True, True, False, False]
    panel_client(client, admin_a, org_a)
    for t in todos:
        assert client.get(t.url).status_code == 200, t.url
    dues(site, DEC)
    assert not figures(site).uncharged


@pytest.mark.django_db
def test_pages_new_site_and_active_site(client, admin_a, org_a, world):
    site, units = world
    panel_client(client, admin_a, org_a)
    page = client.get(reverse("tenancy:site_detail", args=[site.pk])).content.decode()
    assert "Siteyi kurmaya başlayın" in page and "Bugün yapılacaklar" not in page and "<figure" not in page
    dues(site, date.today().replace(day=1))
    page = client.get(reverse("tenancy:site_detail", args=[site.pk])).content.decode()
    assert "Siteyi kurmaya başlayın" not in page and page.count("<figure") == 4
    assert "Bugün bekleyen iş yok." in page and tl(400000) in page
    home = client.get(reverse("tenancy:dashboard")).content.decode()
    assert tl(400000) in home and "Toplanacak borç" in home


@pytest.mark.django_db
def test_figures_of_forbidden_sites_never_appear(client, org_a, world):
    site, _ = world
    dues(site, DEC, amount=111100)
    other = make_site(org_a, "Gizli Site")
    with tenant_context(org_a.pk):
        build(other)
        dues(other, DEC, amount=222200)
    both = make_user("iki@example.test")  # bir sitede muhasebe, diğerinde saha görevlisi
    add_member(both, org_a, Role.ACCOUNTANT, site=site)
    add_member(both, org_a, Role.FIELD_STAFF, site=other)
    panel_client(client, both, org_a)
    page = client.get(reverse("tenancy:dashboard")).content.decode()
    assert "Gizli Site" in page and tl(444400) in page
    assert tl(888800) not in page and tl(444400 + 888800) not in page
    assert "yalnızca mali bilgisini görebildiğiniz" in page
    page = client.get(reverse("tenancy:site_detail", args=[other.pk])).content.decode()
    assert "mali bilgileri görme yetkiniz yok" in page and tl(888800) not in page

    staff = make_user("saha2@example.test")
    add_member(staff, org_a, Role.FIELD_STAFF)
    panel_client(client, staff, org_a)
    page = client.get(reverse("tenancy:dashboard")).content.decode()
    assert "Toplanacak borç" not in page and "₺" not in page


@pytest.mark.django_db
def test_organization_totals_are_the_sum_of_sites(org_a, world):
    site, units = world
    dues(site, DEC)
    pay(site, units[0], 100000, DEC)
    other = make_site(org_a, "İkinci")
    with tenant_context(org_a.pk):
        build(other, 2)
        dues(other, DEC, amount=50000)
        result = organization_overview([site, other], {site.pk, other.pk}, today=TODAY)
        assert result["totals"]["rate"] == Rate(500000, 100000)
        assert result["totals"]["receivable"] == 400000 and result["totals"]["cash"] == 100000
        only = organization_overview([site, other], {other.pk}, today=TODAY)
        assert only["totals"]["receivable"] == 100000 and only["cards"][0]["f"] is None


@pytest.mark.django_db
def test_query_counts_do_not_grow(client, admin_a, org_a):
    def count(url):
        with CaptureQueriesContext(connection) as ctx:
            assert client.get(url).status_code == 200
        return len(ctx)

    panel_client(client, admin_a, org_a)
    home, detail = [], []
    for size in (2, 12):
        site = make_site(org_a, f"Site {size}")
        with tenant_context(org_a.pk):
            units = build(site, size)
            for month in (NOV, DEC):
                dues(site, month)
            for unit in units:
                pay(site, unit, 150000, DEC)
            bill(site, 1000, DEC, DEC)
        client.get(reverse("tenancy:dashboard"))
        home.append(count(reverse("tenancy:dashboard")))
        detail.append(count(reverse("tenancy:site_detail", args=[site.pk])))
    assert home[0] == home[1] and detail[0] == detail[1]
    assert home[0] < 30 and detail[0] < 50
