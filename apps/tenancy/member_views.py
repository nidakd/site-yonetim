"""Kullanıcılar ve yetkiler sayfası ile davet bağlantısı."""

import logging
import smtplib

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.core.mail import send_mail
from django.db import IntegrityError
from django.http import HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters

from apps.accounts.services import audit_for_user

from . import members
from .forms import InviteForm, JoinForm, MemberForm
from .middleware import SESSION_KEY
from .models import Invitation, Membership
from .permissions import panel_view

logger = logging.getLogger(__name__)
LINK_KEY = "invite_link"


@never_cache
@panel_view("members.manage")
def member_list(request):
    memberships = (
        Membership.objects.filter(organization=request.organization, is_active=True)
        .select_related("user", "site")
        .order_by("user__full_name", "pk")
    )
    return render(
        request,
        "tenancy/member_list.html",
        {
            "memberships": memberships,
            "invitations": members.pending(request.organization),
            "invite_link": request.session.pop(LINK_KEY, None),
        },
    )


def _send_invite(invitation: Invitation, link: str) -> bool:
    if settings.EMAIL_BACKEND.endswith("console.EmailBackend"):  # e-posta ayarlı değil; "gönderildi" denmesin
        return False
    body = (
        f"Merhaba {invitation.full_name},\n\n"
        f"{invitation.organization.name} sizi Site Yönetim'e ekledi. Yetkiniz: {invitation.get_role_display()}.\n\n"
        f"Başlamak için bağlantıyı açın ({members.INVITE_DAYS} gün geçerli):\n{link}\n\n"
        "Bu daveti beklemiyorsanız bu e-postayı silebilirsiniz.\n"
    )
    try:
        send_mail("Site Yönetim daveti", body, settings.DEFAULT_FROM_EMAIL, [invitation.email])
    except (OSError, smtplib.SMTPException):
        logger.exception("Davet e-postası gönderilemedi")
        return False
    return True


@panel_view("members.manage")
def member_invite(request):
    form = InviteForm(request.POST or None, initial={"role": "accountant"})
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            invitation, token = members.invite(
                request.organization,
                email=d["email"],
                full_name=d["full_name"],
                role=d["role"],
                site=d["site"],
                user=request.user,
            )
        except members.MemberError as exc:
            form.add_error(None, str(exc))
        else:
            link = request.build_absolute_uri(reverse("join", args=[token]))
            request.session[LINK_KEY] = {
                "name": invitation.full_name,
                "link": link,
                "mailed": _send_invite(invitation, link),
                "days": members.INVITE_DAYS,
            }
            return redirect("tenancy:member_list")
    return render(request, "tenancy/member_form.html", {"form": form, "title": "Kullanıcı ekle", "invite": True})


@panel_view("members.manage")
def member_update(request, membership_id: int):
    membership = get_object_or_404(
        Membership.objects.select_related("user"),
        pk=membership_id,
        organization=request.organization,
        is_active=True,
    )
    form = MemberForm(request.POST or None, initial={"role": membership.role, "site": membership.site_id})
    if request.method == "POST" and form.is_valid():
        try:
            members.change(
                request.organization, membership, role=form.cleaned_data["role"], site=form.cleaned_data["site"]
            )
        except members.MemberError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, f"{membership.user} için yetki güncellendi.")
            return redirect("tenancy:dashboard" if membership.user_id == request.user.pk else "tenancy:member_list")
    return render(
        request, "tenancy/member_form.html", {"form": form, "title": str(membership.user), "membership": membership}
    )


@panel_view("members.manage")
def member_remove(request, membership_id: int):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    membership = get_object_or_404(Membership, pk=membership_id, organization=request.organization, is_active=True)
    try:
        members.remove(request.organization, membership)
    except members.MemberError as exc:
        messages.error(request, str(exc))
        return redirect("tenancy:member_update", membership_id=membership.pk)
    messages.success(request, f"{membership.user} artık giremez. Yaptığı işlemlerin kaydı duruyor.")
    return redirect("tenancy:dashboard" if membership.user_id == request.user.pk else "tenancy:member_list")


@panel_view("members.manage")
def invite_revoke(request, invitation_id: int):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    invitation = get_object_or_404(Invitation, pk=invitation_id, accepted_at=None, revoked_at=None)
    members.revoke(invitation)
    messages.success(request, "Davet iptal edildi; bağlantı artık çalışmaz.")
    return redirect("tenancy:member_list")


@never_cache
@sensitive_post_parameters("new_password1", "new_password2")
def join(request, token: str):
    """Davet bağlantısı. Hesabı olan kendi hesabıyla kabul eder; olmayan burada hesap açar."""
    invitation = members.find_invitation(token)
    if invitation is None:
        return render(request, "tenancy/join.html", {"state": "invalid"}, status=404)
    ctx = {"invitation": invitation, "login_url": f"{reverse('accounts:login')}?next={request.path}"}
    has_account = get_user_model().objects.filter(email=invitation.email).exists()

    if request.user.is_authenticated and request.user.email != invitation.email:
        return render(request, "tenancy/join.html", {**ctx, "state": "other_user"})

    if request.user.is_authenticated:
        if settings.REQUIRE_2FA and not request.user.is_verified():
            return redirect("accounts:two_factor")
        if request.method == "POST":
            return _finish(request, lambda: members.accept(invitation, request.user), invitation, ctx)
        return render(request, "tenancy/join.html", {**ctx, "state": "accept"})

    if has_account:
        return render(request, "tenancy/join.html", {**ctx, "state": "login"})

    new_user = get_user_model()(email=invitation.email, full_name=invitation.full_name)
    form = JoinForm(new_user, request.POST or None, initial={"full_name": invitation.full_name})
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data

        def create():
            user = members.accept_as_new_user(
                invitation, full_name=" ".join(d["full_name"].split()), password=d["new_password1"]
            )
            login(request, user, backend=settings.AUTHENTICATION_BACKENDS[0])
            audit_for_user(user, "auth.login", {"2fa": "kurulum bekliyor"})

        return _finish(request, create, invitation, ctx)
    return render(request, "tenancy/join.html", {**ctx, "state": "new", "form": form})


def _finish(request, action, invitation, ctx):
    try:
        action()
    except members.MemberError as exc:
        return render(request, "tenancy/join.html", {**ctx, "state": "error", "error": str(exc)})
    except IntegrityError:  # form iki kez gönderildi, hesap bu arada açıldı
        return redirect(request.path)
    request.session[SESSION_KEY] = invitation.organization_id
    messages.success(request, f"{invitation.organization.name} kuruluşuna katıldınız.")
    return redirect("tenancy:dashboard")
