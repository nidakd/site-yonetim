"""Kuruluşun kullanıcıları: davet, yetki değiştirme, çıkarma. Yalnızca kuruluş yöneticisi kullanır.

Davet bir bağlantıdır; e-postayla gider ve yöneticiye de bir kez gösterilir (WhatsApp'tan iletebilsin diye).
Üyelik ancak davet edilen kişi bağlantıyı kendi hesabıyla açınca başlar. Böylece:
- yönetici kimseye şifre belirlemez,
- başka bir kuruluşun aynı e-postayla önceden açtığı hesap, bu kuruluşa kendiliğinden giremez.
Veritabanında bağlantının kendisi değil, özeti saklanır.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from apps.audit.services import record
from apps.core.context import platform_context, tenant_context

from .models import Invitation, Membership, Organization, Role

INVITE_DAYS = 7


class MemberError(ValueError):
    pass


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _lock(org: Organization) -> None:
    Organization.objects.select_for_update().get(pk=org.pk)


def _scope(role: str, site):
    """Kuruluş yöneticisi tek siteyle sınırlanamaz; sınırlansaydı yeni site ve kullanıcı ekleyemezdi."""
    return None if role == Role.ORG_ADMIN else site


def _check_free(org, email: str, site, *, exclude_pk=None) -> None:
    current = Membership.objects.filter(organization=org, user__email=email, is_active=True).exclude(pk=exclude_pk)
    for m in current:
        if m.site_id is None or site is None or m.site_id == site.pk:
            raise MemberError("Bu kişinin burada zaten yetkisi var. Listeden yetkisini değiştirin.")


def invite(org: Organization, *, email: str, full_name: str, role: str, site, user) -> tuple[Invitation, str]:
    """Daveti ve bağlantıdaki gizli değeri döndürür; gizli değer bir daha okunamaz."""
    email, site = email.strip().lower(), _scope(role, site)
    token = secrets.token_urlsafe(32)
    with transaction.atomic():
        _lock(org)
        _check_free(org, email, site)
        # Aynı kişiye yeni davet eskisinin yerine geçer.
        Invitation.objects.filter(email=email, accepted_at=None, revoked_at=None).update(revoked_at=timezone.now())
        invitation = Invitation.objects.create(
            email=email,
            full_name=full_name,
            role=role,
            site=site,
            token_hash=_hash(token),
            expires_at=timezone.now() + timedelta(days=INVITE_DAYS),
            invited_by=user,
        )
        record("member.invited", invitation, {"yetki": invitation.get_role_display(), "site": site and site.name})
    return invitation, token


def pending(org: Organization):
    return Invitation.objects.filter(accepted_at=None, revoked_at=None).select_related("site").order_by("-created_at")


def revoke(invitation: Invitation) -> None:
    with transaction.atomic():
        invitation.revoked_at = timezone.now()
        invitation.save(update_fields=["revoked_at", "updated_at"])
        record("member.invite_revoked", invitation)


def find_invitation(token: str) -> Invitation | None:
    """Bağlantıyı açanın kuruluşu henüz bilinmez; yalnızca bu arama kiracı ayrımının dışında yapılır."""
    with platform_context():
        return (
            Invitation.unscoped.filter(
                token_hash=_hash(token),
                accepted_at=None,
                revoked_at=None,
                expires_at__gt=timezone.now(),
                organization__is_active=True,
            )
            .select_related("organization", "site")
            .first()
        )


def accept(invitation: Invitation, user) -> Membership:
    if user.email != invitation.email:
        raise MemberError("Bu davet başka bir e-posta adresi için.")
    org = invitation.organization
    with tenant_context(org.pk), transaction.atomic():
        _lock(org)
        invitation = Invitation.objects.select_for_update(of=("self",)).select_related("site").get(pk=invitation.pk)
        if not invitation.is_open:
            raise MemberError("Bu davet artık geçerli değil.")
        _check_free(org, user.email, invitation.site)
        membership = Membership.objects.create(user=user, organization=org, site=invitation.site, role=invitation.role)
        invitation.accepted_at = timezone.now()
        invitation.save(update_fields=["accepted_at", "updated_at"])
        record("member.added", membership, {"yetki": membership.get_role_display()}, actor=user)
    return membership


def accept_as_new_user(invitation: Invitation, *, full_name: str, password: str):
    """Hesabı olmayan davetli: hesap ve üyelik birlikte açılır."""
    with transaction.atomic():
        user = get_user_model().objects.create_user(invitation.email, password, full_name=full_name)
        accept(invitation, user)
    return user


def _keep_an_admin(org: Organization, membership: Membership) -> None:
    others = Membership.objects.filter(
        organization=org, role=Role.ORG_ADMIN, site=None, is_active=True, user__is_active=True
    ).exclude(pk=membership.pk)
    if membership.role == Role.ORG_ADMIN and not others.exists():
        raise MemberError("Son kuruluş yöneticisinin yetkisi alınamaz. Önce başka bir yönetici ekleyin.")


def change(org: Organization, membership: Membership, *, role: str, site) -> Membership:
    site = _scope(role, site)
    with transaction.atomic():
        _lock(org)
        membership = Membership.objects.select_related("user", "site").get(pk=membership.pk, organization=org)
        if role != Role.ORG_ADMIN:
            _keep_an_admin(org, membership)
        _check_free(org, membership.user.email, site, exclude_pk=membership.pk)
        before = {"yetki": membership.get_role_display(), "site": membership.site and membership.site.name}
        membership.role, membership.site = role, site
        membership.save(update_fields=["role", "site"])
        after = {"yetki": membership.get_role_display(), "site": site and site.name}
        record("member.updated", membership, {"eski": before, "yeni": after})
    return membership


def remove(org: Organization, membership: Membership) -> None:
    """Kullanıcının bu kuruluşa erişimini kapatır. Hesabı ve yaptığı işlemlerin kaydı kalır."""
    with transaction.atomic():
        _lock(org)
        membership = Membership.objects.get(pk=membership.pk, organization=org, is_active=True)
        _keep_an_admin(org, membership)
        membership.is_active = False
        membership.save(update_fields=["is_active"])
        record("member.removed", membership, {"yetki": membership.get_role_display()})
