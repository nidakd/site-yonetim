"""Raporlar ve uzun listeler: rakamlar defterle tutar, süzgeçler doğru satırı getirir, bozuk adres hata vermez."""

from datetime import date
from io import BytesIO

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from openpyxl import load_workbook

from apps.core.context import tenant_context
from apps.expenses import services as expenses
from apps.ledger.models import Account
from apps.people.models import Occupancy, Person
from apps.reports.monthly import monthly_report
from apps.tenancy.models import Role

from .conftest import add_member, make_site, make_user, panel_client
from .test_overview import bill, build, dues, pay

NOV, DEC = date(2026, 11, 1), date(2026, 12, 1)
LISTS = [
    "property:unit_list",
    "people:person_list",
    "billing:batch_list",
    "payments:payment_list",
    "expenses:expense_list",
    "expenses:bill_list",
    "reports:debtors",
    "reports:aging",
]
REPORTS = [
    "reports:index",
    "reports:collection",
    "reports:income",
    "reports:month_end",
    "reports:yearly",
    "reports:yearly_pdf",
    "reports:yearly_excel",
    "reports:monthly",
    "reports:monthly_excel",
    "reports:building",
    "reports:building_pdf",
    "reports:building_png",
    "reports:debts",
    "reports:debts_pdf",
    "reports:debts_excel",
]


@pytest.fixture
def world(org_a, site_a):
    with tenant_context(org_a.pk):
        yield site_a, build(site_a) + build(site_a, 2, "B Blok")


@pytest.fixture
def panel(client, admin_a, org_a, world):
    panel_client(client, admin_a, org_a)

    def get(name, query=""):
        response = client.get(reverse(name, args=[world[0].pk]) + query)
        assert response.status_code == 200, (name, query)
        return response

    return get


def spend(site, amount, day, text="Boya"):
    return expenses.create_expense(
        site,
        day=day,
        category=Account.objects.get(site=site, code="770.05"),
        paid_from=Account.objects.get(site=site, code="102.01"),
        amount=amount,
        description=text,
        user=None,
    )


@pytest.mark.django_db
@pytest.mark.parametrize("name", LISTS + REPORTS)
def test_pages_open_empty_and_with_broken_parameters(panel, world, name):
    panel(name)
    dues(world[0], NOV)
    panel(name, "?sayfa=999&sirala=--yok&blok=x&durum=x&gecikme=9&ay=2026-99&yil=20x6&kalem=99999999999999&q=%00'%25")
    panel(name, "?ay=0001-01&yil=9999&sayfa=x&sirala=-")


@pytest.mark.django_db
def test_every_record_is_reachable_through_the_pager(panel, world):
    site, _ = world
    for n in range(53):
        spend(site, 1000 + n, DEC, f"Harcama {n:02}")
    first, second = panel("expenses:expense_list"), panel("expenses:expense_list", "?sayfa=2")
    assert first.content.decode().count("Harcama") == 50 and second.content.decode().count("Harcama") == 3
    assert "sayfa=2" in first.content.decode() and "53 kayıt" in first.content.decode()
    for n in range(52):
        bill(site, 1000 + n, DEC, DEC)
    page = panel("expenses:bill_list", "?q=Elektrik&sirala=-tutar").content.decode()
    assert "q=Elektrik&amp;sirala=-tutar&amp;sayfa=2" in page  # süzgeç sayfa değişince korunur


@pytest.mark.django_db
def test_filters_and_sorting(panel, world):
    site, units = world
    person = Person.objects.create(first_name="Deneme", last_name="Sakin", phone="05550000031")
    Occupancy.objects.create(unit=units[4], person=person, relation="owner", start_date=date(2020, 1, 1))
    dues(site, NOV)
    first = pay(site, units[0], 100000, NOV)
    second = pay(site, units[4], 30000, DEC)

    def debt_units(query):
        return [r["unit"].label for r in panel("reports:debtors", query).context["listing"].page]

    a, b = "A Blok", "B Blok"
    assert debt_units("?sirala=bakiye")[0] == f"{b} · 1"
    assert debt_units("?sirala=daire") == [f"{a} · 2", f"{a} · 3", f"{a} · 4", f"{b} · 1", f"{b} · 2"]
    assert debt_units("?q=deneme sakin") == [f"{b} · 1"] == debt_units("?q=b-1") == debt_units("?q=B Blok 1")
    assert debt_units(f"?blok={units[4].block_id}&sirala=daire") == [f"{b} · 1", f"{b} · 2"]

    def receipts(query):
        return [p.pk for p in panel("payments:payment_list", query).context["listing"].page]

    assert receipts("") == [second.pk, first.pk] and receipts("?sirala=tarih") == [first.pk, second.pk]
    assert receipts("?durum=cancelled") == [] and receipts("?q=deneme") == [second.pk]
    assert receipts(f"?q={first.receipt_no}") == [first.pk]
    balances = [u.balance for u in panel("property:unit_list", "?bakiye=borclu&sirala=-bakiye").context["listing"].page]
    assert balances == [100000, 100000, 100000, 100000, 70000]
    page = panel("reports:debtors", "?q=yokboyle").content.decode()
    assert "Aramaya uyan borçlu daire yok." in page


@pytest.mark.django_db
def test_bill_filters(panel, world):
    site, _ = world
    late = bill(site, 5000, NOV, NOV)
    paid = bill(site, 7000, NOV, NOV)
    bank = Account.objects.get(site=site, code="102.01")
    expenses.pay_bill(paid, day=NOV, paid_from=bank, amount=7000, user=None)

    def ids(query):
        return [b.pk for b in panel("expenses:bill_list", query).context["listing"].page]

    today = date.today()
    assert ids("") == [late.pk] and sorted(ids("?goster=tumu")) == [late.pk, paid.pk]
    assert ids("?goster=geciken") == ([late.pk] if NOV < today else [])


@pytest.mark.django_db
def test_monthly_report_numbers(world):
    site, units = world
    dues(site, NOV)  # 6 × 1.000
    dues(site, DEC)
    pay(site, units[0], 100000, date(2026, 11, 5))
    pay(site, units[1], 100000, date(2026, 12, 5))  # Kasım raporunu değiştirmez
    spend(site, 30000, date(2026, 11, 9))
    bill(site, 20000, date(2026, 11, 20), DEC)
    r = monthly_report(site, NOV)
    assert (r["flow"].due, r["flow"].due_paid, r["flow"].received) == (600000, 100000, 100000)
    assert (r["flow"].income, r["flow"].expense, r["flow"].net) == (600000, 50000, 550000)
    assert r["cash_total"] == {"opening": 0, "into": 100000, "out": 30000, "closing": 70000}
    assert (r["receivable"], r["debtors"], r["payable"]) == (500000, 5, 20000)
    assert sum(x["amount"] for x in r["expense"]) == r["flow"].expense
    assert [b["rate"].percent for b in r["blocks"]] == [25, 0]
    following = monthly_report(site, DEC)
    assert following["cash_total"]["opening"] == 70000 and following["cash_total"]["closing"] == 170000


@pytest.mark.django_db
def test_monthly_excel(panel, world):
    site, units = world
    account = Account.objects.get(site=site, code="770.05")
    account.name = "=2+3"
    account.save()
    dues(site, NOV)
    spend(site, 12345, date(2026, 11, 9))
    response = panel("reports:monthly_excel", "?ay=2026-11")
    assert 'filename="yonetim-raporu-2026-11.xlsx"' in response["Content-Disposition"]
    book = load_workbook(BytesIO(response.content))
    assert book.sheetnames == ["Özet", "Gelir ve gider", "Kasa ve banka", "Bloklar"]
    summary = {r[0]: r[1] for r in book["Özet"].iter_rows(values_only=True) if len(r) > 1}
    assert summary["Gelir"] == 6000 and summary["Gider"] == 123.45
    cell = next(r[2] for r in book["Gelir ve gider"].iter_rows() if r[2].value == "=2+3")
    assert cell.data_type == "s"  # hesap adı formül olarak çalışmaz


@pytest.mark.django_db
def test_monthly_report_has_no_personal_data(panel, world):
    site, units = world
    person = Person.objects.create(first_name="Gizlenen", last_name="Kişi", phone="05550000032")
    Occupancy.objects.create(unit=units[0], person=person, relation="owner", start_date=date(2020, 1, 1))
    dues(site, NOV)
    page = panel("reports:monthly", "?ay=2026-11").content.decode()
    assert "Gizlenen" not in page and "A Blok · 1" not in page


@pytest.mark.django_db
def test_field_staff_cannot_open_reports_or_see_balances(client, org_a, world):
    site, units = world
    dues(site, NOV, amount=123400)
    staff = make_user("saha3@example.test")
    add_member(staff, org_a, Role.FIELD_STAFF)
    panel_client(client, staff, org_a)
    for name in ["reports:debtors", "reports:aging", *REPORTS]:
        assert client.get(reverse(name, args=[site.pk])).status_code == 403, name
    page = client.get(reverse("property:unit_list", args=[site.pk]) + "?bakiye=borclu&sirala=bakiye").content.decode()
    assert "A Blok · 1" in page and "1.234,00" not in page and "Bakiye" not in page


@pytest.mark.django_db
def test_other_organization_gets_404(client, admin_b, world):
    panel_client(client, admin_b, admin_b.memberships.get().organization)
    for name in LISTS + REPORTS:
        assert client.get(reverse(name, args=[world[0].pk])).status_code == 404, name


@pytest.mark.django_db
def test_query_counts_do_not_grow(client, admin_a, org_a):
    panel_client(client, admin_a, org_a)
    counts = []
    for size in (2, 12):
        site = make_site(org_a, f"Site {size}")
        with tenant_context(org_a.pk):
            units = build(site, size)
            for month in (NOV, DEC):
                dues(site, month)
            for n, unit in enumerate(units):
                person = Person.objects.create(first_name="Ad", last_name=str(n), phone=f"0555{size:03}{n:04}")
                Occupancy.objects.create(unit=unit, person=person, relation="owner", start_date=date(2020, 1, 1))
                pay(site, unit, 50000, DEC)
                spend(site, 1000, DEC)
                bill(site, 1000, DEC, DEC)
        row = {}
        for name in LISTS + REPORTS:
            url = reverse(name, args=[site.pk])
            client.get(url)
            with CaptureQueriesContext(connection) as ctx:
                assert client.get(url).status_code == 200
            row[name] = len(ctx)
        counts.append(row)
    assert counts[0] == counts[1]


@pytest.mark.django_db
def test_charge_wizard_opens_with_dues_not_carried_debt(panel, world):
    from apps.billing import opening

    site, _ = world
    opening.opening_charge_type(site)
    assert panel("billing:batch_create").context["form"]["charge_type"].initial.name == "Aidat"
