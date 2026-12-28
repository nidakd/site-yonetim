"""Bina raporu, kişi bazlı borç ve mesaj: rakamlar defterle tutar, kişisel bilgi yanlış yere çıkmaz."""

from datetime import date
from io import BytesIO

import pypdfium2
import pytest
from django.urls import reverse
from hypothesis import given
from hypothesis import strategies as st
from openpyxl import load_workbook
from PIL import Image

from apps.billing import opening
from apps.billing import services as billing
from apps.billing.models import ChargeBatch, ChargeType
from apps.core.context import tenant_context
from apps.payments import services as payments
from apps.people.models import Occupancy, Person
from apps.reports import documents
from apps.reports.debts import Debt, building_report, debt_report
from apps.reports.monthly import monthly_report
from apps.reports.services import debtors, unit_balances
from apps.tenancy.models import Role
from domain.allocation import OpenItem
from domain.debts import split_net

from .conftest import add_member, make_user, panel_client
from .test_overview import build, dues, pay

TODAY = date(2026, 12, 20)
NOV, DEC = date(2026, 11, 1), date(2026, 12, 1)


def charge(site, name, month, amount, unit=None):
    batch = ChargeBatch.objects.create(
        site=site,
        charge_type=ChargeType.objects.get(site=site, name=name),
        period=month,
        due_date=month.replace(day=10),
        method="per_unit",
        amount=amount,
        unit=unit,
        description=f"{month:%m.%Y} {name}",
    )
    return billing.approve(batch, None)


def live(unit, first, last="Örnek", **kw):
    person = Person.objects.create(first_name=first, last_name=last, phone=kw.pop("phone", ""))
    kw = {"relation": "owner", "start_date": date(2020, 1, 1), **kw}
    return Occupancy.objects.create(unit=unit, person=person, **kw)


def by_unit(report):
    return {r.unit.pk: r.debt for r in report.rows}


@pytest.fixture
def world(org_a, site_a):
    with tenant_context(org_a.pk):
        yield site_a, build(site_a) + build(site_a, 3, "B Blok")


# --- dağılım ----------------------------------------------------------------------------------


@given(st.integers(-500, 5000), st.lists(st.integers(1, 1000), max_size=8))
def test_split_always_adds_up_to_the_net(net, amounts):
    items = [OpenItem(n, date(2026, 1 + n, 1), 10, a, n) for n, a in enumerate(amounts)]
    left, unmatched = split_net(net, items)
    assert sum(left.values()) + unmatched == max(net, 0)
    assert all(0 < v <= amounts[k] for k, v in left.items()) and unmatched >= 0


def test_advance_closes_the_oldest_debt_first():
    items = [OpenItem("yeni", date(2026, 5, 1), 10, 300), OpenItem("eski", date(2026, 1, 1), 10, 300)]
    assert split_net(200, items) == ({"yeni": 200}, 0)


# --- rakamlar ---------------------------------------------------------------------------------


@pytest.mark.django_db
def test_debt_is_split_by_type_and_age(world):
    site, units = world
    u = units[0]
    opening.post_opening(
        site, day=date(2025, 1, 1), debts=[opening.OpeningDebt(u, date(2024, 12, 1), 700)], advances=[], user=None
    )
    charge(site, "Aidat", date(2025, 12, 1), 1000)
    charge(site, "Yakıt", date(2026, 3, 1), 2000)
    charge(site, "Aidat", NOV, 4000)
    charge(site, "Yakıt", NOV, 8000, unit=u)
    charge(site, "Özel toplama", NOV, 16000, unit=u)
    report = debt_report(site, NOV, today=TODAY)
    assert by_unit(report)[u.pk] == Debt(fuel_old=2000, fuel_new=8000, dues_old=1000, dues_new=4000, other=16700)
    assert report.rows[0].unit == u and report.season == date(2026, 10, 1)
    totals = [r.debt.total for r in report.rows]
    assert totals == sorted(totals, reverse=True)


@pytest.mark.django_db
def test_totals_match_ledger_monthly_report_and_debtors(world):
    site, units = world
    dues(site, NOV)
    fuel = charge(site, "Yakıt", NOV, 50000)
    dues(site, DEC)
    pay(site, units[0], 100000, date(2026, 11, 5))
    pay(site, units[1], 30000, date(2026, 12, 5))
    pay(site, units[2], 900000, date(2026, 12, 6))  # fazlası avans
    billing.cancel(fuel, None, "Yanlış tutar", day=date(2026, 12, 8))
    for month in (date(2026, 10, 1), NOV, DEC):
        report, monthly = debt_report(site, month, today=TODAY), monthly_report(site, month)
        building = building_report(site, month, today=TODAY)
        assert report.total.total == monthly["receivable"] == building.total.total
        assert len(report.rows) == monthly["debtors"]
        assert building.rate.percent == monthly["flow"].rate
        assert sum((b.debt for b in building.blocks), Debt()) == building.total
        assert report.total.other == 0
    assert {r.unit.pk: r.debt.total for r in report.rows} == {pk: b for pk, b in unit_balances(site).items() if b > 0}
    assert {r.unit.pk: r.debt.total for r in report.rows} == {r["unit"].pk: r["balance"] for r in debtors(site)}


@pytest.mark.django_db
def test_past_month_does_not_change_afterwards(world):
    site, units = world
    november = dues(site, NOV)
    payment = pay(site, units[0], 40000, date(2026, 11, 20))
    before = by_unit(debt_report(site, NOV, today=TODAY))
    assert before[units[0].pk] == Debt(dues_new=60000)
    dues(site, DEC)
    pay(site, units[1], 100000, date(2026, 12, 3))
    payments.cancel_payment(payment, None, "Yanlış daire", day=date(2026, 12, 4))
    billing.cancel(november, None, "Hatalı", day=date(2026, 12, 5))
    assert by_unit(debt_report(site, NOV, today=TODAY)) == before
    assert by_unit(debt_report(site, DEC, today=TODAY))[units[0].pk] == Debt(dues_new=100000)


@pytest.mark.django_db
def test_advance_reduces_only_its_own_unit(world):
    site, units = world
    pay(site, units[0], 150000, date(2026, 10, 5))
    dues(site, NOV)
    report = debt_report(site, NOV, today=TODAY)
    assert units[0].pk not in by_unit(report)
    assert report.total == Debt(dues_new=600000)  # 50.000 avans başka dairenin borcunu azaltmaz


# --- bina raporu ------------------------------------------------------------------------------


@pytest.mark.django_db
def test_small_blocks_never_reveal_a_single_unit(world):
    site, units = world
    build(site, 1, "C Blok")
    dues(site, NOV)
    assert building_report(site, NOV).blocks == []  # C tek daire: site toplamından çıkarılıp bulunamasın
    build(site, 2, "D Blok")
    dues(site, DEC)
    report = building_report(site, DEC)
    assert [b.name for b in report.blocks] == ["A Blok", "B Blok", "Diğer"]
    assert sum((b.debt for b in report.blocks), Debt()) == report.total


# --- kişiler ----------------------------------------------------------------------------------


@pytest.mark.django_db
def test_names_are_the_liable_people_of_that_month(world):
    site, units = world
    live(units[0], "Malik", is_liable=False)
    live(units[0], "Eski", relation="tenant", end_date=date(2026, 11, 30))
    live(units[0], "Yeni", relation="tenant", start_date=date(2026, 12, 1))
    live(units[1], "Sorumsuz", is_liable=False)
    dues(site, NOV)
    names = lambda month: {r.unit.pk: r.names for r in debt_report(site, month, today=TODAY).rows}  # noqa: E731
    assert names(NOV)[units[0].pk] == "Eski Örnek" and names(DEC)[units[0].pk] == "Yeni Örnek"
    assert names(NOV)[units[1].pk] == "Sorumsuz Örnek" and names(NOV)[units[2].pk] == ""


# --- sayfalar ve dosyalar ---------------------------------------------------------------------


@pytest.fixture
def web(client, admin_a, org_a, world):
    panel_client(client, admin_a, org_a)

    def get(name, query="?ay=2026-11"):
        response = client.get(reverse(name, args=[world[0].pk]) + query)
        assert response.status_code == 200, name
        return response

    return get


def pdf_text(content: bytes) -> str:
    pdf = pypdfium2.PdfDocument(content)
    try:
        return "\n".join(page.get_textpage().get_text_bounded() for page in pdf)
    finally:
        pdf.close()


@pytest.mark.django_db
def test_building_report_files_have_no_personal_data(web, world):
    site, units = world
    live(units[0], "Gizlenen", phone="05550000032")
    dues(site, NOV)
    charge(site, "Yakıt", NOV, 34567, unit=units[0])  # tek dairenin borcu: ancak blok toplamının içinde görünür
    page = web("reports:building").content.decode()
    pdf = web("reports:building_pdf")
    assert 'filename="bina-raporu-2026-11.pdf"' in pdf["Content-Disposition"]
    text = pdf_text(pdf.content)
    for body in (page, text):
        assert "Gizlenen" not in body and "0555" not in body
        assert all(u.label not in body and f"No {u.number}" not in body for u in units)
        assert "1.345,67" not in body  # dairenin kendi borcu
        assert "4.345,67 ₺" in body and "3.000,00 ₺" in body and "7.345,67 ₺" in body
    image = Image.open(BytesIO(web("reports:building_png").content))
    assert image.format == "PNG" and image.width == documents.IMAGE_WIDTH * documents.IMAGE_SCALE


@pytest.mark.django_db
def test_building_image_stays_in_one_piece_with_many_blocks(site_a, org_a):
    with tenant_context(org_a.pk):
        for n in range(40):
            build(site_a, 3, f"Uzun adlı blok {n:02}")
        dues(site_a, NOV)
        image = Image.open(BytesIO(documents.building_png(site_a, building_report(site_a, NOV))))
    assert image.height > image.width


@pytest.mark.django_db
def test_debt_page_pdf_and_excel_show_the_same_numbers(web, world):
    site, units = world
    live(units[0], "=1+1", "Deneme")
    dues(site, NOV)
    charge(site, "Yakıt", NOV, 34567, unit=units[0])
    page = web("reports:debts").content.decode()
    text = pdf_text(web("reports:debts_pdf").content)
    for body in (page, text):
        assert "=1+1 Deneme" in body and "345,67 ₺" in body and "1.345,67 ₺" in body and "7.345,67 ₺" in body
        assert "Devreden" not in body  # böyle borç yoksa sütunu da yok
    response = web("reports:debts_excel")
    assert 'filename="kisi-bazli-borc-2026-11.xlsx"' in response["Content-Disposition"]
    rows = list(load_workbook(BytesIO(response.content)).active.iter_rows(min_row=5))
    assert [c.value for c in rows[1]] == ["A Blok · 1", "=1+1 Deneme", 0, 345.67, 0, 1000, 1345.67]
    assert rows[1][1].data_type == "s"
    assert rows[-1][-1].value == 7345.67


@pytest.mark.django_db
def test_reminder_text_for_chosen_units_only(client, web, world):
    site, units = world
    live(units[0], "Ada")
    live(units[0], "Bora", relation="tenant")
    dues(site, NOV)
    charge(site, "Yakıt", NOV, 34567, unit=units[0])
    url = reverse("reports:reminders", args=[site.pk])
    response = client.post(url, {"ay": "2026-11", "daire": [units[0].pk, "x", "999999"]})
    (item,) = response.context["reminders"]
    assert item["text"] == (
        "Sayın Ada Örnek ve Bora Örnek,\n\n"
        "A Blok · 1 için 30.11.2026 itibarıyla ödenmemiş borcunuz:\n\n"
        "Yakıt (2026–2027 sezonu): 345,67 ₺\n"
        "Aidat 2026: 1.000,00 ₺\n"
        "Toplam: 1.345,67 ₺\n\n"
        "Ödemenizi bu tarihten sonra yaptıysanız bu mesajı dikkate almayınız.\n\n"
        "A Sitesi Yönetimi"
    )
    unnamed = client.post(url, {"ay": "2026-11", "daire": units[1].pk}).context["reminders"][0]["text"]
    assert unnamed.startswith("Merhaba,") and "345,67" not in unnamed
    back = reverse("reports:debts", args=[site.pk]) + "?ay=2026-11"
    assert client.post(url, {"ay": "2026-11"}).url == back  # seçim yok
    assert client.get(url).status_code == 302


@pytest.mark.django_db
def test_reminders_need_finance_permission(client, org_a, org_b, admin_b, world):
    site, units = world
    dues(site, NOV)
    url, data = reverse("reports:reminders", args=[site.pk]), {"ay": "2026-11", "daire": units[0].pk}
    staff = make_user("saha-mesaj@example.test")
    add_member(staff, org_a, Role.FIELD_STAFF)
    panel_client(client, staff, org_a)
    assert client.post(url, data).status_code == 403
    panel_client(client, admin_b, org_b)
    assert client.post(url, data).status_code == 404
