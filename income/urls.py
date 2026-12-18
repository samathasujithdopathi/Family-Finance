from django.urls import path

from .views import income_detail, income_edit, income_list, income_void

urlpatterns = [
    path("", income_list, name="income_list"),
    path("add/", income_edit, name="income_add"),
    path("<int:pk>/", income_detail, name="income_detail"),
    path("<int:pk>/edit/", income_edit, name="income_edit"),
    path("<int:pk>/void/", income_void, name="income_void"),
]
