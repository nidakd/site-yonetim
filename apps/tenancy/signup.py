"""Yeni yönetim oluşturma: firma ya da apartman kendi kaydını açar, açan kişi kuruluş yöneticisi olur.

E-posta, 6 haneli kodla doğrulanır. Kod bağlantı değil: masaüstü uygulamasında kayıt aynı pencerede
sürer, bağlantı ise tarayıcıda açılırdı. Kod her adrese gider; adresin kayıtlı olup olmadığı ancak
kod doğrulandıktan, yani adresin sahibi olduğu anlaşıldıktan sonra söylenir.
"""

from __future__ import annotations

import secrets
import time

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import send_mail
from django.db import transaction
from django.utils.crypto import constant_time_compare, salted_hmac

from apps.accounts import throttle
from apps.audit.services import record
from apps.core.context import tenant_context

from .models import Membership, Organization, Role

CHALLENGE_KEY, VERIFIED_KEY = "signup_challenge", "signup_verified"
VERIFIED_SECONDS = 30 * 60
MINUTE, HOUR, DAY = 60, 60 * 60, 24 * 60 * 60


class SignupError(ValueError):
    pass


class Throttled(SignupError):
    pass


def _hash(challenge_id: str, email: str, code: str) -> str:
    return salted_hmac("signup-code", f"{challenge_id}:{email}:{code}").hexdigest()


def send_code(session, email: str, ip: str | None) -> None:
    """Kodu gönderir. Oturumda kodun kendisi değil özeti durur."""
    if ip and throttle.hit("signup-ip", ip, HOUR) > settings.SIGNUP_CODES_PER_IP:
        raise Throttled
    if throttle.hit("signup-email", email, 15 * MINUTE) > settings.SIGNUP_CODES_PER_EMAIL:
        raise Throttled
    if throttle.hit("signup-email-day", email, DAY) > settings.SIGNUP_CODES_PER_EMAIL_DAILY:
        raise Throttled
    code, challenge_id = f"{secrets.randbelow(10**6):06d}", secrets.token_urlsafe(16)
    send_mail(
        "Site Yönetim doğrulama kodu",
        f"Kodunuz: {code}\n\n"
        f"Yeni yönetim oluşturma ekranına yazın. {settings.SIGNUP_CODE_SECONDS // 60} dakika geçerli.\n"
        "Bu isteği siz yapmadıysanız e-postayı silin; hesap açılmaz.\n",
        settings.DEFAULT_FROM_EMAIL,
        [email],
    )
    session.pop(VERIFIED_KEY, None)
    session[CHALLENGE_KEY] = {
        "id": challenge_id,
        "email": email,
        "hash": _hash(challenge_id, email, code),
        "expires": time.time() + settings.SIGNUP_CODE_SECONDS,
    }


def pending_email(session) -> str | None:
    challenge = session.get(CHALLENGE_KEY)
    return challenge["email"] if challenge and challenge["expires"] > time.time() else None


def verify_code(session, code: str) -> bool:
    """Doğruysa e-postayı oturumda doğrulanmış sayar. Deneme hakkı bitince `Throttled`."""
    if pending_email(session) is None:
        return False
    challenge = session[CHALLENGE_KEY]
    # Sayaç önbellekte atomik artar: aynı anda gönderilen istekler fazladan deneme kazandırmaz.
    tries = throttle.hit("signup-try", challenge["id"], settings.SIGNUP_CODE_SECONDS)
    if tries > settings.SIGNUP_CODE_MAX_TRIES:
        session.pop(CHALLENGE_KEY, None)
        raise Throttled
    if not constant_time_compare(challenge["hash"], _hash(challenge["id"], challenge["email"], code)):
        return False
    session.pop(CHALLENGE_KEY, None)
    session[VERIFIED_KEY] = {"email": challenge["email"], "until": time.time() + VERIFIED_SECONDS}
    return True


def verified_email(session) -> str | None:
    verified = session.get(VERIFIED_KEY)
    return verified["email"] if verified and verified["until"] > time.time() else None


def clear(session) -> None:
    for key in (CHALLENGE_KEY, VERIFIED_KEY):
        session.pop(key, None)


def _create(user, name: str, kind: str) -> Organization:
    org = Organization.objects.create(name=name, kind=kind)
    membership = Membership.objects.create(user=user, organization=org, role=Role.ORG_ADMIN)
    with tenant_context(org.pk):
        record("org.created", org, {"name": org.name, "kind": org.kind}, actor=user)
        record("member.added", membership, {"yetki": membership.get_role_display()}, actor=user)
    return org


def _check_ip(ip: str | None) -> None:
    if ip and throttle.hit("signup-org-ip", ip, DAY) > settings.SIGNUP_ORGS_PER_IP:
        raise Throttled


def create_with_new_user(*, email: str, full_name: str, password: str, name: str, kind: str, ip: str | None):
    """Hesap, kuruluş ve yöneticilik birlikte açılır; biri olmazsa hiçbiri olmaz."""
    _check_ip(ip)
    with transaction.atomic():
        user = get_user_model().objects.create_user(email, password, full_name=full_name)
        org = _create(user, name, kind)
    return user, org


def create_for_user(user, *, name: str, kind: str, ip: str | None) -> Organization:
    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=user.pk)  # çift tıklama iki kuruluş açmasın
        if Membership.objects.filter(user=user, is_active=True, organization__name__iexact=name).exists():
            raise SignupError("Bu adla bir yönetiminiz zaten var.")
        _check_ip(ip)
        if throttle.hit("signup-org-user", str(user.pk), DAY) > settings.SIGNUP_ORGS_PER_USER:
            raise Throttled
        return _create(user, name, kind)
