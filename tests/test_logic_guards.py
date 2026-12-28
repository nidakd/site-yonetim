"""Günlük kullanımda yapılan hatalara karşı güvenceler. Tüm veriler sentetik."""

from datetime import date, timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.billing import services as billing
from apps.billing.models import ChargeType
from apps.ledger import services as ledger
from apps.ledger.models import PeriodLock
from apps.payments import services as payments
from apps.payments.models import Payment
from apps.people.models import Occupancy, Person
from apps.property.models import Unit
from apps.tenancy.models import Role

from .conftest import add_member, make_site, make_user, panel_client
from .test_accounting import bank, check_consistency, ctx, make_batch, site, units  # noqa: F401


def pay(site, unit, amount=150000, day=date(2026, 11, 20), **kw):  # noqa: F811
    return payments.create_payment(
        site, unit, amount=amount, day=day, channel="transfer", account=bank(site), user=None, **kw
    )


@pytest.fixture
def web(client, admin_a, org_a, site):  # noqa: F811
    return panel_client(client, admin_a, org_a)


def form_data(site, unit, **kw):  # noqa: F811
    return {
        "unit": unit.pk,
        "date": "2026-11-20",
        "amount": "1.500,00",
        "channel": "transfer",
        "account": bank(site).pk,
        **kw,
    }


@pytest.mark.django_db
def test_same_payment_entered_twice_asks_first(web, site):  # noqa: F811
    unit, address = units(site)[0], reverse("payments:payment_create", args=[site.pk])
    first = web.post(address, form_data(site, unit))
    assert first.status_code == 302, first.context["form"].errors
    page = web.post(address, form_data(site, unit)).content.decode()
    assert "zaten girilmiş" in page and Payment.objects.count() == 1
    assert web.post(address, form_data(site, unit, confirm="1")).status_code == 302
    assert Payment.objects.count() == 2


@pytest.mark.django_db
def test_wrong_year_is_caught(web, site):  # noqa: F811
    unit, address = units(site)[0], reverse("payments:payment_create", args=[site.pk])
    assert "Yılı kontrol edin" in web.post(address, form_data(site, unit, date="2016-11-20")).content.decode()
    tomorrow = (timezone.localdate() + timedelta(days=1)).isoformat()
    page = web.post(address, form_data(site, unit, date=tomorrow, confirm="1")).content.decode()
    assert "bugünden sonra olamaz" in page and not Payment.objects.exists()


@pytest.mark.django_db
def test_future_period_cannot_be_locked(web, site):  # noqa: F811
    page = web.post(reverse("ledger:settings", args=[site.pk]), {"locked_until": "2099-12-31"}).content.decode()
    assert "Gelecek bir tarih kilitlenemez" in page and not PeriodLock.objects.exists()


@pytest.mark.django_db
def test_unit_with_debt_or_advance_cannot_be_archived(web, site):  # noqa: F811
    billing.approve(make_batch(site), None)
    unit = units(site)[0]
    address = reverse("property:unit_archive", args=[site.pk, unit.pk])
    web.post(address)
    unit.refresh_from_db()
    assert not unit.is_archived
    pay(site, unit)
    web.post(address)
    unit.refresh_from_db()
    assert unit.is_archived


@pytest.mark.django_db
def test_payment_can_be_counted_towards_another_charge(web, site):  # noqa: F811
    billing.approve(make_batch(site), None)
    fuel = make_batch(site, amount=200000, charge_type=ChargeType.objects.get(site=site, name="Yakıt"))
    fuel = billing.approve(fuel, None)
    unit = units(site)[0]
    payment = pay(site, unit)
    dues, fuel_charge = (unit.charges.exclude(batch=fuel).get(), unit.charges.get(batch=fuel))
    assert payment.allocations.get().charge_id == dues.pk
    address = reverse("payments:payment_reallocate", args=[site.pk, payment.pk])
    before = ledger.account_balances(site)
    web.post(address, {"preferred": [fuel_charge.pk]})
    assert payment.allocations.get(is_active=True).charge_id == fuel_charge.pk
    assert ledger.account_balances(site) == before
    check_consistency(site)
    # makbuz eski eşleşmeyi ikinci kez saymaz; iptalden sonra da toplam ödemeye eşittir
    assert sum(a.amount for a in payments.receipt_allocations(payment)) == payment.amount
    # başka dairenin borcu seçilemez
    other = units(site)[1].charges.first()
    web.post(address, {"preferred": [other.pk]})
    assert payment.allocations.get(is_active=True).charge_id == fuel_charge.pk
    payment = payments.cancel_payment(payment, None, "deneme")
    assert sum(a.amount for a in payments.receipt_allocations(payment)) == payment.amount


@pytest.mark.django_db
def test_auditor_cannot_recount_payment(client, org_a, site):  # noqa: F811
    billing.approve(make_batch(site), None)
    payment = pay(site, units(site)[0])
    user = make_user("denetci@example.test")
    add_member(user, org_a, Role.AUDITOR)
    panel_client(client, user, org_a)
    assert client.post(reverse("payments:payment_reallocate", args=[site.pk, payment.pk])).status_code == 403


@pytest.mark.django_db
def test_site_limited_user_does_not_see_people_of_other_sites(client, org_a, site):  # noqa: F811
    other = make_site(org_a, "Öteki Site")
    other_unit = Unit.objects.create(site=other, number="1")
    stranger = Person.objects.create(first_name="Yabancı", last_name="Kişi")
    Occupancy.objects.create(unit=other_unit, person=stranger, relation="owner", start_date=date(2026, 1, 1))
    loose = Person.objects.create(first_name="Bağsız", last_name="Kişi")
    both = Person.objects.create(first_name="Ortak", last_name="Kişi")
    for unit in (other_unit, units(site)[0]):
        Occupancy.objects.create(unit=unit, person=both, relation="tenant", start_date=date(2026, 1, 1))
    user = make_user("tek-site@example.test")
    add_member(user, org_a, Role.SITE_ADMIN, site)
    panel_client(client, user, org_a)
    add = client.get(reverse("people:occupancy_create", args=[site.pk, units(site)[1].pk])).content.decode()
    assert "Ortak" in add and "Yabancı" not in add and "Bağsız" not in add
    listing = client.get(reverse("people:person_list", args=[site.pk])).content.decode()
    assert "Ortak" in listing and "Bağsız" not in listing
    assert client.get(reverse("people:person_detail", args=[site.pk, loose.pk])).status_code == 404
    assert "başka site" not in client.get(reverse("people:person_detail", args=[site.pk, both.pk])).content.decode()
    # dairesiz kişi ekleyemez: eklese bir daha göremezdi
    people = Person.objects.count()
    client.post(
        reverse("people:person_create", args=[site.pk]), {"first_name": "A", "last_name": "B", "relation": "owner"}
    )
    assert Person.objects.count() == people


@pytest.mark.django_db
def test_same_person_is_not_linked_twice_to_a_unit(web, site):  # noqa: F811
    unit = units(site)[0]
    person = Person.objects.create(first_name="Deniz", last_name="Örnek")
    address = reverse("people:occupancy_create", args=[site.pk, unit.pk])
    data = {"person": person.pk, "relation": "owner", "start_date": "2026-11-01"}
    assert web.post(address, data).status_code == 302
    assert "zaten bağlı" in web.post(address, data).content.decode()
    assert unit.occupancies.count() == 1


@pytest.mark.django_db
def test_money_operations_lock_the_site_before_reading_debts(site):  # noqa: F811
    """Eşzamanlı iki tahsilat aynı borcu iki kez kapatmasın: önce site kilitlenir, sonra borçlar okunur."""
    batch = billing.approve(make_batch(site), None)
    payment = pay(site, units(site)[0])
    for action in (
        lambda: pay(site, units(site)[1]),
        lambda: payments.reallocate(payment),
        lambda: payments.cancel_payment(payment, None, "deneme"),
        lambda: billing.cancel(batch, None, "deneme"),
    ):
        with CaptureQueriesContext(connection) as captured:
            action()
        sql = [q["sql"] for q in captured]
        lock = next(i for i, q in enumerate(sql) if '"tenancy_site"' in q and "FOR UPDATE" in q)
        debts = [i for i, q in enumerate(sql) if 'FROM "billing_charge"' in q or 'FROM "payments_allocation"' in q]
        assert lock < min(debts)
