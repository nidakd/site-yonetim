"""Kullanıcı ekleme ve yetki: davet, kabul, değiştirme, çıkarma, kuruluş sınırı."""

import re
from datetime import timedelta

import pytest
from django.core import mail
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.models import AuditEvent
from apps.core.context import tenant_context
from apps.tenancy import members
from apps.tenancy.models import Invitation, Membership, Role

from .conftest import PASSWORD, add_member, make_user, panel_client

LIST, INVITE = reverse("tenancy:member_list"), reverse("tenancy:member_invite")
NEW = "yeni@example.test"


def send_invite(client, **data):
    payload = {"full_name": "Yeni Kişi", "email": NEW, "role": Role.ACCOUNTANT, "site": "", **data}
    return client.post(INVITE, payload)


def invited_link(client, **data) -> str:
    assert send_invite(client, **data).url == LIST
    page = client.get(LIST).content.decode()
    return re.search(r"http://testserver(/davet/[\w-]+/)", page)[1]


def token_of(link: str) -> str:
    return link.rstrip("/").rsplit("/", 1)[1]


@pytest.fixture
def admin_client(client, admin_a, org_a):
    return panel_client(client, admin_a, org_a)


@pytest.fixture
def visitor():
    from django.test import Client

    return Client()


@pytest.mark.django_db
def test_invited_person_opens_account_and_gets_only_the_given_role(admin_client, visitor, org_a, site_a):
    link = invited_link(admin_client, role=Role.SITE_ADMIN, site=site_a.pk)
    assert link in mail.outbox[0].body and mail.outbox[0].to == [NEW]
    assert "A Sitesi" in visitor.get(link).content.decode()
    response = visitor.post(link, {"full_name": "Yeni Kişi", "new_password1": PASSWORD, "new_password2": PASSWORD})
    assert response.status_code == 302
    m = Membership.objects.get(user__email=NEW)
    assert (m.organization_id, m.role, m.site_id, m.is_active) == (org_a.pk, Role.SITE_ADMIN, site_a.pk, True)
    # iki adımlı doğrulama kurulmadan panel açılmaz
    assert visitor.get(reverse("tenancy:dashboard")).url == reverse("accounts:two_factor")
    with tenant_context(org_a.pk):
        assert set(AuditEvent.objects.values_list("action", flat=True)) >= {"member.invited", "member.added"}


@pytest.mark.django_db
def test_link_is_shown_once_and_stored_only_as_hash(admin_client, org_a):
    link = invited_link(admin_client)
    assert link not in admin_client.get(LIST).content.decode()
    with tenant_context(org_a.pk):
        assert token_of(link) not in str(Invitation.objects.values().get())


@pytest.mark.django_db
def test_link_works_once_and_dies_when_revoked_expired_or_replaced(admin_client, visitor, org_a):
    first = invited_link(admin_client)
    second = invited_link(admin_client)
    assert visitor.get(first).status_code == 404  # yeni davet eskisinin yerine geçti
    with tenant_context(org_a.pk):
        inv = Invitation.objects.get(revoked_at=None)
        inv.expires_at = timezone.now() - timedelta(seconds=1)
        inv.save()
    assert visitor.get(second).status_code == 404
    third = invited_link(admin_client)
    with tenant_context(org_a.pk):
        pk = Invitation.objects.get(revoked_at=None).pk
    admin_client.post(reverse("tenancy:invite_revoke", args=[pk]))
    assert visitor.get(third).status_code == 404
    fourth = invited_link(admin_client)
    visitor.post(fourth, {"full_name": "Yeni", "new_password1": PASSWORD, "new_password2": PASSWORD})
    visitor.logout()
    assert visitor.get(fourth).status_code == 404


@pytest.mark.django_db
def test_existing_account_must_sign_in_and_accept_itself(admin_client, visitor, admin_b, org_a, org_b):
    """Aynı e-postayla önceden açılmış hesap, davetle kendiliğinden üye olmaz."""
    link = invited_link(admin_client, email=admin_b.email)
    page = visitor.get(link).content.decode()
    assert "new_password1" not in page and "Giriş yap" in page
    visitor.post(link, {"full_name": "X", "new_password1": PASSWORD, "new_password2": PASSWORD})
    assert not Membership.objects.filter(user=admin_b, organization=org_a).exists()
    panel_client(visitor, admin_b, org_b)
    assert not Membership.objects.filter(user=admin_b, organization=org_a).exists()
    assert visitor.post(link).url == reverse("tenancy:dashboard")
    assert Membership.objects.filter(user=admin_b, organization=org_a, role=Role.ACCOUNTANT).exists()
    assert Membership.objects.filter(user=admin_b, organization=org_b, is_active=True).exists()


@pytest.mark.django_db
def test_someone_else_cannot_accept_the_invitation(admin_client, visitor, admin_b, org_a, org_b):
    link = invited_link(admin_client)
    panel_client(visitor, admin_b, org_b)
    assert "Çıkış yapıp" in visitor.get(link).content.decode()
    visitor.post(link)
    assert not Membership.objects.filter(user=admin_b, organization=org_a).exists()
    with pytest.raises(members.MemberError):
        members.accept(members.find_invitation(token_of(link)), admin_b)


@pytest.mark.django_db
@pytest.mark.parametrize("role", [Role.SITE_ADMIN, Role.ACCOUNTANT, Role.AUDITOR, Role.FIELD_STAFF])
def test_only_org_admin_manages_users(client, org_a, admin_a, role):
    user = make_user("diger-rol@example.test")
    add_member(user, org_a, role)
    panel_client(client, user, org_a)
    target = admin_a.memberships.get()
    assert client.get(LIST).status_code == 403 and send_invite(client).status_code == 403
    assert client.post(reverse("tenancy:member_update", args=[target.pk]), {"role": role}).status_code == 403
    assert client.post(reverse("tenancy:member_remove", args=[target.pk])).status_code == 403
    assert LIST not in client.get(reverse("tenancy:dashboard")).content.decode()


@pytest.mark.django_db
def test_other_organisations_users_and_sites_are_out_of_reach(admin_client, admin_b, org_b, site_b):
    target = admin_b.memberships.get()
    assert admin_client.get(reverse("tenancy:member_update", args=[target.pk])).status_code == 404
    assert admin_client.post(reverse("tenancy:member_remove", args=[target.pk])).status_code == 404
    assert admin_b.email not in admin_client.get(LIST).content.decode()
    assert send_invite(admin_client, site=site_b.pk).status_code == 200  # geçersiz seçim, form hatası
    with tenant_context(org_b.pk):
        inv, _ = members.invite(org_b, email=NEW, full_name="B", role=Role.AUDITOR, site=None, user=admin_b)
    assert admin_client.post(reverse("tenancy:invite_revoke", args=[inv.pk])).status_code == 404


@pytest.mark.django_db
def test_role_change_takes_effect_and_removed_user_is_locked_out(admin_client, visitor, org_a, site_a):
    user = make_user("eleman@example.test")
    m = add_member(user, org_a, Role.AUDITOR)
    panel_client(visitor, user, org_a)
    site_page = reverse("payments:payment_create", args=[site_a.pk])
    assert visitor.get(site_page).status_code == 403
    admin_client.post(reverse("tenancy:member_update", args=[m.pk]), {"role": Role.ACCOUNTANT, "site": site_a.pk})
    assert visitor.get(site_page).status_code == 200
    admin_client.post(reverse("tenancy:member_remove", args=[m.pk]))
    assert visitor.get(site_page).status_code == 302
    assert User.objects.filter(pk=user.pk).exists()


@pytest.mark.django_db
def test_last_org_admin_cannot_be_removed_or_demoted(admin_client, admin_a, org_a):
    m = admin_a.memberships.get()
    admin_client.post(reverse("tenancy:member_remove", args=[m.pk]))
    admin_client.post(reverse("tenancy:member_update", args=[m.pk]), {"role": Role.AUDITOR, "site": ""})
    m.refresh_from_db()
    assert m.is_active and m.role == Role.ORG_ADMIN
    add_member(make_user("ikinci@example.test"), org_a)
    admin_client.post(reverse("tenancy:member_remove", args=[m.pk]))
    m.refresh_from_db()
    assert not m.is_active


@pytest.mark.django_db
def test_org_admin_is_never_limited_to_a_site_and_duplicates_are_refused(admin_client, org_a, site_a, admin_a):
    invited_link(admin_client, role=Role.ORG_ADMIN, site=site_a.pk)
    with tenant_context(org_a.pk):
        assert Invitation.objects.get().site_id is None
    assert "zaten yetkisi var" in send_invite(admin_client, email=admin_a.email.upper()).content.decode()
