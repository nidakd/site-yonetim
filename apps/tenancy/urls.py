from django.urls import path

from . import member_views, views

app_name = "tenancy"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("uyelik-yok/", views.no_organization, name="no_organization"),
    path("kurulus/<int:org_id>/sec/", views.switch_organization, name="switch_organization"),
    path("kullanicilar/", member_views.member_list, name="member_list"),
    path("kullanicilar/davet/", member_views.member_invite, name="member_invite"),
    path("kullanicilar/<int:membership_id>/", member_views.member_update, name="member_update"),
    path("kullanicilar/<int:membership_id>/cikar/", member_views.member_remove, name="member_remove"),
    path("kullanicilar/davet/<int:invitation_id>/iptal/", member_views.invite_revoke, name="invite_revoke"),
    path("siteler/yeni/", views.site_create, name="site_create"),
    path("siteler/<int:site_id>/", views.site_detail, name="site_detail"),
    path("siteler/<int:site_id>/duzenle/", views.site_update, name="site_update"),
]
