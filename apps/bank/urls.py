from django.urls import path

from . import views

app_name = "bank"

urlpatterns = [
    path("tahsilat/ekstre/", views.home, name="home"),
    path("tahsilat/ekstre/<int:account_id>/", views.review, name="review"),
    path("tahsilat/ekstre/yukleme/<int:upload_id>/sutunlar/", views.columns, name="columns"),
    path("tahsilat/ekstre/yukleme/<int:upload_id>/vazgec/", views.discard, name="discard"),
    path("tahsilat/ekstre/satir/<int:line_id>/<str:action>/", views.line_action, name="line_action"),
    path("tahsilat/ekstre/gonderen/<int:rule_id>/sil/", views.rule_delete, name="rule_delete"),
]
