from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

from apps.core import views as core_views
from apps.core.admin_site import PlatformAdminSite
from apps.tenancy import member_views, signup_views

admin.site.__class__ = PlatformAdminSite

urlpatterns = [
    path("", RedirectView.as_view(pattern_name="tenancy:dashboard", permanent=False)),
    path("", include("apps.accounts.urls")),
    path("davet/<str:token>/", member_views.join, name="join"),
    path("yeni-yonetim/", signup_views.start, name="signup"),
    path("yeni-yonetim/kod/", signup_views.code, name="signup_code"),
    path("yeni-yonetim/bilgiler/", signup_views.details, name="signup_details"),
    path("saglik/", core_views.health, name="health"),
    path("indir/", core_views.download, name="download"),
    path("panel/", include("apps.tenancy.urls")),
    path("panel/islem-gecmisi/", include("apps.audit.urls")),
    path("panel/siteler/<int:site_id>/", include("apps.property.urls")),
    path("panel/siteler/<int:site_id>/", include("apps.people.urls")),
    path("panel/siteler/<int:site_id>/", include("apps.billing.urls")),
    path("panel/siteler/<int:site_id>/", include("apps.payments.urls")),
    path("panel/siteler/<int:site_id>/", include("apps.bank.urls")),
    path("panel/siteler/<int:site_id>/", include("apps.expenses.urls")),
    path("panel/siteler/<int:site_id>/", include("apps.heating.urls")),
    path("panel/siteler/<int:site_id>/", include("apps.ledger.urls")),
    path("panel/siteler/<int:site_id>/", include("apps.reports.urls")),
    path("panel/siteler/<int:site_id>/", include("apps.imports.urls")),
    path("panel/siteler/<int:site_id>/", include("apps.residents.panel_urls")),
    path("panel/siteler/<int:site_id>/", include("apps.comms.urls")),
    path("sakin/", include("apps.residents.urls")),
    path(settings.ADMIN_URL, admin.site.urls),
]

handler403 = "apps.core.views.forbidden"
handler404 = "apps.core.views.not_found"
