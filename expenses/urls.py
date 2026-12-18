from django.urls import path

from .views import expense_detail, expense_edit, expense_list, expense_void

urlpatterns = [
    path("", expense_list, name="expense_list"),
    path("add/", expense_edit, name="expense_add"),
    path("<int:pk>/", expense_detail, name="expense_detail"),
    path("<int:pk>/edit/", expense_edit, name="expense_edit"),
    path("<int:pk>/void/", expense_void, name="expense_void"),
]
