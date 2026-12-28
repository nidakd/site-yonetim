from django.urls import path

from . import views

app_name = "heating"

urlpatterns = [
    path("yakit/", views.season, name="season"),
    path("yakit/ayarlar/", views.settings_view, name="settings"),
    path("yakit/donem/yeni/", views.period_create, name="period_create"),
    path("yakit/donem/<int:period_id>/", views.period_detail, name="period_detail"),
    path("yakit/donem/<int:period_id>/duzenle/", views.period_update, name="period_update"),
    path("yakit/donem/<int:period_id>/yapistir/", views.period_paste, name="period_paste"),
    path("yakit/donem/<int:period_id>/onizleme/", views.period_preview, name="period_preview"),
    path("yakit/donem/<int:period_id>/onayla/", views.period_approve, name="period_approve"),
    path("yakit/donem/<int:period_id>/iptal/", views.period_cancel, name="period_cancel"),
    path("yakit/donem/<int:period_id>/sil/", views.period_delete, name="period_delete"),
    path("yakit/donem/<int:period_id>/yeniden-ac/", views.period_copy, name="period_copy"),
]
