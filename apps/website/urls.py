from django.urls import path

from . import views

app_name = "website"

urlpatterns = [
    path("ozellikler/", views.features, name="features"),
    path("paketler/", views.packages, name="packages"),
    path("sorular/", views.faq, name="faq"),
    path("iletisim/", views.contact, name="contact"),
    path("robots.txt", views.robots, name="robots"),
    path("sitemap.xml", views.sitemap, name="sitemap"),
]
