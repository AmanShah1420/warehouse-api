from django.urls import include, path

from warehouse import views

urlpatterns = [
    path("", views.index),
    path("health/", views.health),
    path("api/", include("warehouse.urls")),
]
