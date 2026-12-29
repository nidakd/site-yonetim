"""Yeni yönetim oluşturma: kod, sınırlar, ilk yönetici, iki adımlı doğrulama, kuruluş ayrımı."""

import re

import pytest
from django.core import mail
from django.test import Client
from django.urls import reverse
from django_otp.plugins.otp_totp.models import TOTPDevice

from apps.accounts.models import User
from apps.audit.models import AuditEvent
from apps.core.context import tenant_context
from apps.tenancy import signup
from apps.tenancy.models import Membership, Organization, Role, Site

from .conftest import PASSWORD, panel_client

START, CODE, DETAILS = reverse("signup"), reverse("signup_code"), reverse("signup_details")
LOGIN, DASH, TWO_FA = reverse("accounts:login"), reverse("tenancy:dashboard"), reverse("accounts:two_factor")
NEW = "kurucu@example.test"
FORM = {
    "name": "Örnek  Apartmanı",
    "kind": "single_site",
    "full_name": "Kurucu Kişi",
    "new_password1": PASSWORD,
    "new_password2": PASSWORD,
}


def ask_code(client, email=NEW) -> str:
    assert client.post(START, {"email": email}).url == CODE
    return re.search(r"Kodunuz: (\d{6})", mail.outbox[-1].body)[1]


def verify(client, email=NEW):
    assert client.post(CODE, {"code": ask_code(client, email)}).url == DETAILS


def wrong(code: str) -> str:
    return f"{(int(code) + 1) % 10**6:06d}"


@pytest.mark.django_db
def test_founder_becomes_org_admin_and_must_set_up_2fa(client, org_a, site_a):
    verify(client, "Kurucu@Example.test")
    assert client.post(DETAILS, FORM).url == DASH
    m = Membership.objects.get(user__email=NEW)
    assert (m.organization.name, m.role, m.site_id) == ("Örnek Apartmanı", Role.ORG_ADMIN, None)
    assert client.get(DASH).url == TWO_FA  # doğrulayıcı kurulmadan panel açılmaz
    with tenant_context(m.organization_id):
        assert not Site.objects.exists()  # başka kuruluşun sitesi görünmez
        assert set(AuditEvent.objects.values_list("action", flat=True)) >= {"org.created", "member.added"}
    TOTPDevice.objects.create(user=m.user, name="test", confirmed=True)
    other = panel_client(Client(), m.user)
    assert other.get(DASH).status_code == 200
    assert other.get(reverse("tenancy:site_detail", args=[site_a.pk])).status_code == 404


@pytest.mark.django_db
def test_details_need_a_verified_code(client):
    assert client.get(DETAILS).url == START
    ask_code(client)
    assert client.post(DETAILS, FORM).url == START
    assert not Organization.objects.exists()


@pytest.mark.django_db
def test_known_address_looks_the_same_until_code_is_verified(client, admin_a):
    known, unknown = Client(), Client()
    ask_code(known, admin_a.email)
    ask_code(unknown, NEW)
    pages = [c.get(CODE).content.decode() for c in (known, unknown)]
    strip = [re.sub(r'value="[^"]+"|"X-CSRFToken": "[^"]+"|[\w.-]+@example\.test', "", p) for p in pages]
    assert strip[0] == strip[1]
    code = ask_code(known, admin_a.email)
    known.post(CODE, {"code": code})
    response = known.post(DETAILS, FORM)
    assert response.url == f"{LOGIN}?next={DETAILS}"
    admin_a.refresh_from_db()
    assert admin_a.check_password(PASSWORD) and Organization.objects.count() == 1


@pytest.mark.django_db
def test_wrong_codes_run_out(client):
    code = ask_code(client)
    for _ in range(5):
        assert "Kod hatalı" in client.post(CODE, {"code": wrong(code)}).content.decode()
    assert client.post(CODE, {"code": code}).url == START  # doğru kod da artık geçmez
    assert client.get(DETAILS).url == START


@pytest.mark.django_db
def test_code_expires(client, monkeypatch):
    code = ask_code(client)
    now = signup.time.time()
    monkeypatch.setattr(signup.time, "time", lambda: now + 10 * 60 + 1)
    assert client.post(CODE, {"code": code}).url == START


@pytest.mark.django_db
def test_code_belongs_to_the_browser_that_asked(client):
    code = ask_code(client)
    assert Client().post(CODE, {"code": code}).url == START


@pytest.mark.django_db
def test_code_requests_are_limited_per_address_and_ip(client):
    for _ in range(3):
        ask_code(client)
    assert "Çok fazla deneme" in client.post(START, {"email": NEW}).content.decode()
    for i in range(6):
        ask_code(client, f"kisi{i}@example.test")
    assert "Çok fazla deneme" in client.post(START, {"email": "son@example.test"}).content.decode()
    assert len(mail.outbox) == 9


@pytest.mark.django_db
def test_new_organizations_are_limited_per_ip(client, settings):
    settings.SIGNUP_ORGS_PER_IP = 1
    for i, expected in enumerate((302, 200)):
        c = Client()
        verify(c, f"kisi{i}@example.test")
        assert c.post(DETAILS, FORM).status_code == expected
    assert Organization.objects.count() == 1 and User.objects.count() == 1


@pytest.mark.django_db
def test_weak_password_creates_nothing(client):
    verify(client)
    response = client.post(DETAILS, {**FORM, "new_password1": "1234", "new_password2": "1234"})
    assert response.status_code == 200
    assert not User.objects.exists() and not Organization.objects.exists()


@pytest.mark.django_db
def test_existing_user_opens_another_organization(client, admin_a, org_a, settings):
    settings.SIGNUP_ORGS_PER_USER = 1
    panel_client(client, admin_a, org_a)
    assert client.get(START).url == DETAILS
    body = {"name": "İkinci Yönetim", "kind": "management_company"}
    assert client.post(DETAILS, body).url == DASH
    assert client.session["active_org_id"] == Organization.objects.get(name="İkinci Yönetim").pk
    assert "zaten var" in client.post(DETAILS, body).content.decode()
    assert "Çok fazla deneme" in client.post(DETAILS, {**body, "name": "Üçüncü"}).content.decode()
    assert Membership.objects.filter(user=admin_a).count() == 2


@pytest.mark.django_db
def test_closed_signup(client, settings):
    assert START in client.get(LOGIN).content.decode()
    settings.SIGNUP_OPEN = False
    assert START not in client.get(LOGIN).content.decode()
    for url in (START, CODE, DETAILS):
        assert client.post(url, FORM).status_code == 403


@pytest.mark.django_db
def test_single_building_name_is_not_asked_twice(client, admin_a, org_a):
    panel_client(client, admin_a, org_a)
    Organization.objects.filter(pk=org_a.pk).update(kind=Organization.Kind.SINGLE_SITE)
    assert 'value="Kuruluş A"' in client.get(reverse("tenancy:site_create")).content.decode()
    Organization.objects.filter(pk=org_a.pk).update(kind=Organization.Kind.MANAGEMENT_COMPANY)
    assert 'value="Kuruluş A"' not in client.get(reverse("tenancy:site_create")).content.decode()
