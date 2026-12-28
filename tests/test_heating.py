"""Yakıt sayfası: taslak → önizleme → onay → iptal; fatura bir kez gider olur; rakamlar defterle tutar."""

from datetime import date
from decimal import Decimal

import pytest
from django.db import connection
from django.db.models import Sum
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.billing import services as billing
from apps.billing.models import Charge, ChargeBatch
from apps.core.context import tenant_context
from apps.expenses import services as expenses
from apps.expenses.models import Bill
from apps.heating import season as seasons
from apps.heating import services
from apps.heating.models import HeatingPeriod
from apps.ledger.models import Account, JournalLine
from apps.ledger.services import account_balances, lock_period
from apps.payments import services as payments
from apps.people.models import Occupancy, Person
from apps.property.models import Block, Unit
from apps.tenancy.models import Role

from .conftest import add_member, make_site, make_user, panel_client
from .test_residents import login as resident_login

NOV, DEC = date(2026, 11, 1), date(2026, 12, 1)
PHONE_1, PHONE_2 = "05550000021", "05550000022"


def build(site, count=4):
    billing.setup_site(site)
    block = Block.objects.create(site=site, name="A Blok")
    return [
        Unit.objects.create(site=site, block=block, number=str(n), gross_area=Decimal(80 + 10 * n))
        for n in range(1, count + 1)
    ]


@pytest.fixture
def world(org_a, site_a):
    with tenant_context(org_a.pk):
        units = build(site_a)
        for unit, phone in zip(units, (PHONE_1, PHONE_2), strict=False):
            person = Person.objects.create(first_name="Sakin", last_name=f"No{unit.number}", phone=phone)
            Occupancy.objects.create(unit=unit, person=person, relation="owner", start_date=date(2020, 1, 1))
        yield {"site": site_a, "units": units, "org": org_a}


def draft(site, method="manual", *, month=NOV, amount=100001, bill=None, user=None, block=None, new_bill=None):
    period = HeatingPeriod(
        site=site, period=month, due_date=date(2027, 1, 10), method=method, amount=amount, bill=bill, block=block
    )
    return services.save_period(period, user=user, new_bill=new_bill)


def approve(period, **kwargs):
    return services.approve(period, None, digest=services.distribute(period).digest, **kwargs)


def readings(period, pairs):
    units = services.scope_units(period)
    services.save_rows(
        period,
        {
            u.pk: {"first_value": Decimal(a) if a is not None else None, "last_value": Decimal(b) if b else None}
            for u, (a, b) in zip(units, pairs, strict=True)
        },
    )


def balanced(site):
    return sum(account_balances(site).values()) == 0


def account_total(site, code):
    totals = JournalLine.objects.filter(account__site=site, account__code=code).aggregate(
        d=Sum("debit"), c=Sum("credit")
    )
    return (totals["d"] or 0) - (totals["c"] or 0)


# --- dağıtım ve onay --------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("method", ["equal", "area"])
def test_simple_methods_charge_exactly_the_bill(world, method):
    site = world["site"]
    period = approve(draft(site, method))
    assert period.status == "approved" and period.batch.total == 100001 and period.batch.method == "list"
    assert Charge.objects.filter(site=site).aggregate(s=Sum("amount"))["s"] == 100001
    assert account_total(site, "601") == -100001 and balanced(site)
    amounts = list(Charge.objects.order_by("unit__sort_key").values_list("amount", flat=True))
    assert amounts == sorted(amounts) if method == "area" else max(amounts) - min(amounts) == 1


@pytest.mark.django_db
def test_manual_list_needs_consent_when_it_differs_from_the_bill(world):
    site, units = world["site"], world["units"]
    period = draft(site, amount=100000)
    assert "Henüz tutar girilmedi." in services.distribute(period).errors
    services.save_rows(period, {units[0].pk: {"amount": 60000}, units[1].pk: {"amount": 30000}})
    result = services.distribute(period)
    assert result.difference == 10000 and not result.errors and len(result.warnings) == 2
    with pytest.raises(services.HeatingError, match="farkı kabul"):
        approve(period)
    assert not ChargeBatch.objects.exists()
    period = approve(period, accept_difference=True)
    assert period.batch.unit_count == 2 and period.batch.total == 90000 and balanced(site)


@pytest.mark.django_db
def test_approval_refuses_stale_preview(world):
    period = draft(world["site"], "equal")
    digest = services.distribute(period).digest
    period.amount = 200000
    period.save()
    with pytest.raises(services.HeatingError, match="rakamlar değişti"):
        services.approve(period, None, digest=digest)
    with pytest.raises(services.HeatingError):
        services.approve(approve(period), None, digest=digest)


@pytest.mark.django_db
def test_metered_flow_and_carry_over(world):
    site, units = world["site"], world["units"]
    period = draft(site, "meter", amount=1000000)
    readings(period, [(0, 100), (0, 50), (0, 25), (0, 25)])
    approve(period)
    rows = {r.unit_id: r for r in period.rows.all()}
    assert sum(r.fixed_amount for r in rows.values()) == 300000
    assert rows[units[0].pk].variable_amount == 350000 and rows[units[0].pk].consumption == 100
    assert sum(r.amount for r in rows.values()) == 1000000
    following = draft(site, "meter", month=DEC, amount=1000000)
    assert [r.first_value for r in following.rows.order_by("unit__sort_key")] == [100, 50, 25, 25]


@pytest.mark.django_db
def test_missing_reading_is_never_zero(world):
    site, units = world["site"], world["units"]
    first = draft(site, "meter", amount=1000000)
    readings(first, [(0, 40), (0, 40), (0, 40), (0, 40)])
    approve(first)
    period = draft(site, "meter", month=DEC, amount=1000000)
    readings(period, [(40, 80), (40, 80), (40, None), (40, 30)])
    result = services.distribute(period)
    assert [r.unresolved for r in result.rows] == [False, False, True, True]
    assert "ne yapılacağı seçilmemiş" in result.errors[0] and services.waiting_count(period) == 2
    with pytest.raises(services.HeatingError):
        approve(period)

    services.save_rows(period, {units[2].pk: {"resolution": "average"}, units[3].pk: {"resolution": "wait"}})
    result = services.distribute(period)
    assert result.rows[2].consumption == 40 and result.rows[2].basis == "own"
    assert any("bekletiliyor" in e for e in result.errors)

    services.save_rows(period, {units[3].pk: {"resolution": "manual", "manual_consumption": Decimal("12.5")}})
    period = approve(period)
    rows = list(period.rows.order_by("unit__sort_key"))
    assert [r.is_estimated for r in rows] == [False, False, True, True]
    assert rows[3].consumption == Decimal("12.5") and period.batch.total == 1000000
    # Tahmini tüketim sonraki tahminin dayanağı olmaz.
    later = services.previous_readings(draft(site, "meter", month=date(2027, 1, 1)))
    assert later[units[2].pk].history == [40]


@pytest.mark.django_db
def test_average_without_history_uses_similar_units(world):
    site, units = world["site"], world["units"]
    period = draft(site, "meter", amount=100000)
    readings(period, [(0, 90), (0, 100), (0, 110), (None, None)])
    services.save_rows(period, {units[3].pk: {"resolution": "average"}})
    row = services.distribute(period).rows[3]
    assert (row.consumption, row.basis) == (Decimal("120.000"), "similar")  # m² başına 1 × 120 m²


@pytest.mark.django_db
def test_area_methods_require_area(world):
    unit = world["units"][0]
    unit.gross_area = None
    unit.save()
    assert "m² bilgisi" in services.distribute(draft(world["site"], "area")).errors[0]


# --- fatura -----------------------------------------------------------------------------------


@pytest.mark.django_db
def test_new_bill_is_expensed_once(world):
    site = world["site"]
    bill_data = {"day": date(2026, 12, 5), "due_date": date(2026, 12, 20), "vendor": None, "document_number": "D1"}
    period = draft(site, "equal", new_bill=bill_data)
    assert Bill.objects.count() == 1 and account_total(site, "770.03") == 100001
    approve(period)
    assert Bill.objects.count() == 1 and account_total(site, "770.03") == 100001  # onay gider yazmaz
    with pytest.raises(services.HeatingError, match="zaten kayıtlı"):
        draft(site, "equal", month=DEC, new_bill=bill_data)
    assert Bill.objects.count() == 1 and HeatingPeriod.objects.count() == 1
    bank = Account.objects.get(site=site, code="102.01")
    expenses.create_expense(
        site,
        day=date(2026, 12, 6),
        category=services.fuel_account(site),
        paid_from=bank,
        amount=555,
        description="Peşin ödenen fatura",
        user=None,
    )
    with pytest.raises(services.HeatingError, match="ikinci kez"):
        draft(site, "equal", month=DEC, amount=555, new_bill=bill_data)


@pytest.mark.django_db
def test_bill_cannot_be_distributed_twice(world):
    site = world["site"]
    other = Block.objects.create(site=site, name="B Blok")
    Unit.objects.create(site=site, block=other, number="1", gross_area=100)
    bill = expenses.create_bill(
        site, day=date(2026, 12, 5), category=services.fuel_account(site), amount=100000, description="Gaz", user=None
    )
    first = draft(site, "equal", bill=bill, amount=60000, block=Block.objects.get(name="A Blok"))
    second = draft(site, "equal", bill=bill, amount=0, block=other)
    assert second.amount == 40000 and services.linkable_bills(site) == []
    with pytest.raises(services.HeatingError, match="dağıtılmamış"):
        draft(site, "equal", bill=bill, amount=1, month=DEC)
    with pytest.raises(services.HeatingError, match="zaten bir yakıt"):
        draft(site, "equal", block=other)
    approve(first)
    expenses.cancel_bill(bill, None, "yanlış")
    second = HeatingPeriod.objects.get(pk=second.pk)
    assert any("iptal edilmiş" in e for e in services.distribute(second).errors)
    with pytest.raises(services.HeatingError, match="iptal edilmiş"):
        approve(second)


@pytest.mark.django_db
def test_already_charged_month_is_blocked(world):
    site = world["site"]
    batch = ChargeBatch.objects.create(
        site=site,
        charge_type=services.fuel_charge_type(site),
        period=NOV,
        due_date=NOV,
        method="equal",
        amount=1000,
        description="Elle yakıt",
    )
    billing.approve(batch, None)
    with pytest.raises(services.HeatingError, match="zaten borçlandırılmış"):
        approve(draft(site, "equal"))


@pytest.mark.django_db
def test_locked_period_blocks_approval_and_rolls_back(world):
    period = draft(world["site"], "equal")
    lock_period(world["site"], date(2026, 11, 30), None)
    with pytest.raises(services.HeatingError, match="kilitli"):
        approve(period)
    assert HeatingPeriod.objects.get().is_draft and not ChargeBatch.objects.exists()


# --- iptal ve sezon ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_cancel_reverses_and_can_be_reopened(world):
    site, units = world["site"], world["units"]
    bill_data = {"day": date(2026, 12, 5), "due_date": None, "vendor": None, "document_number": ""}
    period = draft(site, "meter", amount=1000000, new_bill=bill_data)
    readings(period, [(0, 10), (0, 10), (0, 10), (0, 10)])
    period = approve(period)
    charge = Charge.objects.get(unit=units[0])
    bank = Account.objects.get(site=site, code="102.01")
    payments.create_payment(
        site, units[0], amount=charge.amount, day=date(2026, 12, 8), channel="transfer", account=bank, user=None
    )
    summary = seasons.season_summary(site, date(2026, 10, 1))
    assert (summary.cost, summary.charged, summary.collected) == (1000000, 1000000, charge.amount)
    assert [m.month for m in summary.months if m.cost] == [NOV]  # Aralık faturası Kasım'a yazılır
    assert len(summary.debtors) == 3 and summary.blocks[0]["remaining"] == summary.remaining

    services.cancel(period, None, "Yanlış okuma", day=date(2026, 12, 9))
    period.refresh_from_db()
    summary = seasons.season_summary(site, date(2026, 10, 1))
    assert period.status == "cancelled" and summary.charged == 0 and summary.cost == 1000000
    assert [m.month for m in summary.months if m.cost] == [NOV]  # iptal faturanın ayını kaydırmaz
    assert payments.advance_balance(units[0]) == charge.amount and balanced(site)

    again = services.copy_cancelled(period, None)
    assert again.is_draft and again.bill_id == period.bill_id
    assert [r.last_value for r in again.rows.all()] == [10] * 4
    again = approve(again)
    assert Bill.objects.count() == 1 and payments.advance_balance(units[0]) == 0
    assert seasons.season_summary(site, date(2026, 10, 1)).collected == charge.amount
    # Borçlandırma sayfasından iptal de yakıt sayfasına yansır.
    billing.cancel(again.batch, None, "Karar")
    assert HeatingPeriod.objects.get(pk=again.pk).status == "cancelled"


@pytest.mark.django_db
def test_cancelled_bill_leaves_season_cost_zero(world):
    site = world["site"]
    bill = expenses.create_bill(
        site, day=date(2026, 11, 28), category=services.fuel_account(site), amount=5000, description="Gaz", user=None
    )
    expenses.cancel_bill(bill, None, "yanlış", day=date(2026, 12, 3))
    assert {m: v for m, v in seasons.fuel_costs(site).items() if v} == {}


@pytest.mark.django_db
def test_season_comparison_uses_shared_months_only(world):
    site = world["site"]
    for day, amount in ((date(2025, 11, 5), 1000), (date(2026, 1, 5), 9000), (date(2026, 11, 5), 1500)):
        expenses.create_bill(
            site, day=day, category=services.fuel_account(site), amount=amount, description="Gaz", user=None
        )
    now, before = (seasons.season_summary(site, date(y, 10, 1)) for y in (2026, 2025))
    result = seasons.compare(now, before, until=DEC)
    assert (result["percent"], result["months"]) == (50, 1)


# --- ekranlar ---------------------------------------------------------------------------------


def url(name, site, *args):
    return reverse(f"heating:{name}", args=[site.pk, *args])


@pytest.mark.django_db
def test_pages_full_flow(client, admin_a, world):
    site, units, org = world["site"], world["units"], world["org"]
    panel_client(client, admin_a, org)
    assert "Yakıt" in client.get(url("season", site)).content.decode()
    assert client.get(url("period_create", site)).status_code == 200
    data = {
        "period": "2026-11",
        "due_date": "2026-12-25",
        "method": "manual",
        "fixed_percent": "30",
        "bill_mode": "new",
        "bill_date": "2026-12-04",
        "bill_due": "2026-12-20",
        "amount": "1.000,00",
        "consumption_m3": "123,5",
    }
    bad = client.post(url("period_create", site), {**data, "amount": "", "bill_date": ""}).content.decode()
    assert "Fatura tutarını girin." in bad and "Fatura tarihini girin." in bad
    response = client.post(url("period_create", site), data)
    assert response.status_code == 302
    with tenant_context(org.pk):
        period = HeatingPeriod.objects.get()
        assert period.unit_price == 810 and period.bill.due_date == date(2026, 12, 20)

    detail = url("period_detail", site, period.pk)
    page = client.post(detail, {f"amount_{units[0].pk}": "abc", f"amount_{units[1].pk}": "5"}).content.decode()
    assert "okunamadı" in page and 'value="abc"' in page  # yazılan kaybolmaz
    with tenant_context(org.pk):
        assert not period.rows.filter(amount__isnull=False).exists()
    client.post(url("period_paste", site, period.pk), {"liste": "A-1\t400\nA-9\t5"})
    with tenant_context(org.pk):
        assert not period.rows.filter(amount__isnull=False).exists()  # tek hata bile varsa hiçbiri
    client.post(url("period_paste", site, period.pk), {"liste": "A-1\t400\nA-2\t600"})
    response = client.post(detail, {f"amount_{units[2].pk}": "0", "onizle": "1"})
    assert response.url == url("period_preview", site, period.pk)
    page = client.get(response.url).content.decode()
    assert "Dağıtılan toplam faturaya eşit" in page and "Sakin No1" in page
    digest = page.split('name="ozet" value="')[1].split('"')[0]
    assert client.get(url("period_approve", site, period.pk)).status_code == 405
    response = client.post(url("period_approve", site, period.pk), {"ozet": digest}, follow=True)
    assert "2 daire borçlandırıldı" in response.content.decode()

    page = client.get(url("season", site)).content.decode()
    assert "1.000,00 ₺" in page and "<svg" in page and "Tablo olarak göster" in page
    unit_page = client.get(reverse("property:unit_detail", args=[site.pk, units[0].pk])).content.decode()
    assert "Yakıt geçmişi" in unit_page
    response = client.post(url("period_cancel", site, period.pk), {"reason": "Deneme"}, follow=True)
    assert "iptal edildi" in response.content.decode()
    response = client.post(url("period_copy", site, period.pk), follow=True)
    assert "yeni taslağa kopyalandı" in response.content.decode()
    with tenant_context(org.pk):
        new = HeatingPeriod.objects.get(batch__isnull=True)
    assert client.get(url("period_update", site, new.pk)).status_code == 200
    client.post(url("period_delete", site, new.pk))
    with tenant_context(org.pk):
        assert HeatingPeriod.objects.count() == 1 and balanced(site)
    assert client.post(url("settings", site), {"fixed_percent": "101", "season_month": "10"}).status_code == 200
    assert client.post(url("settings", site), {"fixed_percent": "40", "season_month": "9"}).status_code == 302
    with tenant_context(org.pk):
        assert services.settings_for(site).fixed_percent == 40


@pytest.mark.django_db
def test_meter_page_offers_choices_for_missing_readings(client, admin_a, world):
    site, units, org = world["site"], world["units"], world["org"]
    period = draft(site, "meter")
    panel_client(client, admin_a, org)
    detail = url("period_detail", site, period.pk)
    page = client.get(detail).content.decode()
    assert "eksik okuma sıfır sayılmaz" in page and "Okumayı bekle" in page
    page = client.post(detail, {f"resolution_{units[0].pk}": "manual"}).content.decode()
    assert "tüketim yazılmadı" in page
    client.post(detail, {f"first_value_{units[0].pk}": "0", f"last_value_{units[0].pk}": "1.250,5"})
    with tenant_context(org.pk):
        assert period.rows.get(unit=units[0]).last_value == Decimal("1250.5")


@pytest.mark.django_db
def test_permissions_and_tenant_border(client, admin_b, world):
    site, org = world["site"], world["org"]
    period = draft(site, "equal")
    auditor = make_user("denetci@example.test")
    add_member(auditor, org, Role.AUDITOR)
    panel_client(client, auditor, org)
    assert client.get(url("season", site)).status_code == 200
    assert client.get(url("period_preview", site, period.pk)).status_code == 200
    for name in ("period_approve", "period_delete", "period_cancel", "period_paste", "period_copy"):
        assert client.post(url(name, site, period.pk)).status_code == 403, name
    assert client.get(url("period_create", site)).status_code == 403
    manual = draft(site, "manual", month=DEC)
    assert client.post(url("period_detail", site, manual.pk), {}).status_code == 403
    staff = make_user("saha@example.test")
    add_member(staff, org, Role.FIELD_STAFF)
    panel_client(client, staff, org)
    assert client.get(url("season", site)).status_code == 403
    panel_client(client, admin_b, admin_b.memberships.get().organization)
    assert client.get(url("season", site)).status_code == 404
    assert client.get(url("period_preview", site, period.pk)).status_code == 404


@pytest.mark.django_db
def test_period_of_another_site_is_not_reachable(client, admin_a, world):
    period = draft(world["site"], "equal")
    other = make_site(world["org"], "İkinci Site")
    panel_client(client, admin_a, world["org"])
    assert client.get(url("period_preview", other, period.pk)).status_code == 404


@pytest.mark.django_db
def test_resident_sees_only_own_fuel(client, world):
    site, units = world["site"], world["units"]
    period = draft(site, "meter", amount=1000000)
    readings(period, [(0, 111), (0, 222), (0, 50), (0, 50)])
    period = approve(period)
    mine, other = (period.rows.get(unit=u) for u in units[:2])
    from apps.core.templatetags.ui import tl

    resident_login(client, PHONE_1)
    page = client.get(reverse("residents:unit_detail", args=[units[0].pk])).content.decode()
    assert "Tüketim 111" in page and tl(mine.amount) in page
    assert "222" not in page and tl(other.amount) not in page
    assert client.get(reverse("residents:unit_detail", args=[units[1].pk])).status_code == 404


@pytest.mark.django_db
def test_resident_does_not_see_fuel_before_moving_in(client, world):
    site, units = world["site"], world["units"]
    approve(draft(site, "equal", amount=1000000))
    Occupancy.objects.filter(unit=units[0]).update(start_date=date(2026, 11, 15))
    resident_login(client, PHONE_1)
    page = client.get(reverse("residents:unit_detail", args=[units[0].pk])).content.decode()
    assert "Yakıt borcunuz yok" not in page and "Tüketim" not in page


@pytest.mark.django_db
def test_query_counts_do_not_grow_with_units(client, admin_a, org_a):
    counts = []
    panel_client(client, admin_a, org_a)
    for size in (3, 15):
        site = make_site(org_a, f"Site {size}")
        with tenant_context(org_a.pk):
            build(site, size)
            first = draft(site, "meter", amount=1000000)
            readings(first, [(0, 10 + n) for n in range(size)])
            approve(first)
            second = draft(site, "meter", month=DEC, amount=1000000)
        pages = [
            url("season", site),
            url("period_detail", site, first.pk),
            url("period_detail", site, second.pk),
            url("period_preview", site, second.pk),
        ]
        client.get(pages[0])
        row = []
        for page in pages:
            with CaptureQueriesContext(
                connection,
            ) as ctx:
                assert client.get(page).status_code == 200
            row.append(len(ctx))
        counts.append(row)
    assert counts[0] == counts[1]
