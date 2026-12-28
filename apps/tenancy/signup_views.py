"""Yeni yönetim oluşturma ekranları: e-posta → kod → bilgiler → iki adımlı doğrulama kurulumu."""

import logging
import smtplib
from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.db import IntegrityError
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters

from apps.accounts.services import audit_for_user
from apps.core.middleware import client_ip

from . import signup
from .forms import OrganizationForm, SignupCodeForm, SignupEmailForm, SignupForm
from .middleware import SESSION_KEY

logger = logging.getLogger(__name__)
TOO_MANY = "Çok fazla deneme yapıldı. Lütfen daha sonra yeniden deneyin."


def _page(request, step: str, status: int = 200, **ctx):
    return render(request, "tenancy/signup.html", {"step": step, **ctx}, status=status)


def signup_view(view):
    """Kayıt kapalıysa kapalı ekranı; oturumu yarım kalan kullanıcı önce doğrulamasını tamamlar."""

    @never_cache
    @wraps(view)
    def wrapper(request):
        if not settings.SIGNUP_OPEN:
            return _page(request, "closed", status=403)
        if request.user.is_authenticated and settings.REQUIRE_2FA and not request.user.is_verified():
            return redirect("accounts:two_factor")
        return view(request)

    return wrapper


@signup_view
def start(request):
    if request.user.is_authenticated:
        return redirect("signup_details")
    form = SignupEmailForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            signup.send_code(request.session, form.cleaned_data["email"], client_ip(request))
        except signup.Throttled:
            form.add_error(None, TOO_MANY)
        except (OSError, smtplib.SMTPException):
            logger.exception("Kayıt kodu gönderilemedi")
            form.add_error(None, "Kod gönderilemedi. Birazdan yeniden deneyin.")
        else:
            return redirect("signup_code")
    return _page(request, "email", form=form)


@signup_view
def code(request):
    email = signup.pending_email(request.session)
    if email is None:
        messages.info(request, "Kodun süresi doldu, yeni kod isteyin.")
        return redirect("signup")
    form = SignupCodeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            if signup.verify_code(request.session, form.cleaned_data["code"]):
                return redirect("signup_details")
        except signup.Throttled:
            messages.error(request, "Çok fazla hatalı kod. Yeni kod isteyin.")
            return redirect("signup")
        form.add_error("code", "Kod hatalı.")
    return _page(request, "code", form=form, email=email, minutes=settings.SIGNUP_CODE_SECONDS // 60)


def _to_login(request):
    signup.clear(request.session)
    messages.info(request, "Bu e-postayla bir hesabınız var. Giriş yapınca yeni yönetimi oluşturabilirsiniz.")
    return redirect(f"{reverse('accounts:login')}?next={reverse('signup_details')}")


@sensitive_post_parameters("new_password1", "new_password2")
@signup_view
def details(request):
    if request.user.is_authenticated:
        return _details_for_user(request)
    User = get_user_model()
    email = signup.verified_email(request.session)
    if email is None:
        return redirect("signup")
    if User.objects.filter(email=email).exists():
        return _to_login(request)
    form = SignupForm(User(email=email), request.POST or None)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            user, org = signup.create_with_new_user(
                email=email,
                full_name=d["full_name"],
                password=d["new_password1"],
                name=d["name"],
                kind=d["kind"],
                ip=client_ip(request),
            )
        except signup.Throttled:
            form.add_error(None, TOO_MANY)
        except IntegrityError:  # form iki kez gönderildi, hesap bu arada açıldı
            return _to_login(request)
        else:
            signup.clear(request.session)
            login(request, user, backend=settings.AUTHENTICATION_BACKENDS[0])
            audit_for_user(user, "auth.login", {"2fa": "kurulum bekliyor"})
            return _finish(request, org)
    return _page(request, "details", form=form, email=email)


def _details_for_user(request):
    form = OrganizationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            org = signup.create_for_user(request.user, name=d["name"], kind=d["kind"], ip=client_ip(request))
        except signup.Throttled:
            form.add_error(None, TOO_MANY)
        except signup.SignupError as exc:
            form.add_error("name", str(exc))
        else:
            return _finish(request, org)
    return _page(request, "details", form=form, email=request.user.email)


def _finish(request, org):
    request.session[SESSION_KEY] = org.pk
    request.session.pop("active_site_id", None)
    messages.success(request, f"{org.name} oluşturuldu.")
    return redirect("tenancy:dashboard")
