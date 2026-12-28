from django.urls import path

from . import views

app_name = "reports"

urlpatterns = [
    path("borclular/", views.debtors, name="debtors"),
    path("raporlar/", views.index, name="index"),
    path("raporlar/yaslandirma/", views.aging, name="aging"),
    path("raporlar/tahsilat/", views.collection, name="collection"),
    path("raporlar/gelir-gider/", views.income, name="income"),
    path("raporlar/aylik/", views.monthly, name="monthly"),
    path("raporlar/aylik/excel/", views.monthly_excel, name="monthly_excel"),
    path("raporlar/ay-sonu/", views.month_end, name="month_end"),
    path("raporlar/ay-sonu/kapat/", views.month_close, name="month_close"),
    path("raporlar/yil-sonu/", views.yearly, name="yearly"),
    path("raporlar/yil-sonu/pdf/", views.yearly_pdf, name="yearly_pdf"),
    path("raporlar/yil-sonu/excel/", views.yearly_excel, name="yearly_excel"),
    path("raporlar/bina/", views.building, name="building"),
    path("raporlar/bina/pdf/", views.building_pdf, name="building_pdf"),
    path("raporlar/bina/resim/", views.building_png, name="building_png"),
    path("raporlar/borc/", views.debts, name="debts"),
    path("raporlar/borc/pdf/", views.debts_pdf, name="debts_pdf"),
    path("raporlar/borc/excel/", views.debts_excel, name="debts_excel"),
    path("raporlar/borc/mesaj/", views.reminders, name="reminders"),
    path("bolumler/<int:unit_id>/ekstre/", views.unit_statement, name="unit_statement"),
]
