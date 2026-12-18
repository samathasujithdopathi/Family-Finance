from django.urls import path

from .views import (
    budget_copy,
    budget_detail,
    budget_edit,
    budget_history,
    expense_detail,
    expense_edit,
    expense_list,
    expense_receipt_download,
    expense_void,
)

urlpatterns = [
    path("", expense_list, name="expense_list"),
    path("add/", expense_edit, name="expense_add"),
    path("<int:pk>/", expense_detail, name="expense_detail"),
    path(
        "<int:pk>/receipt/",
        expense_receipt_download,
        name="expense_receipt_download",
    ),
    path("<int:pk>/edit/", expense_edit, name="expense_edit"),
    path("<int:pk>/void/", expense_void, name="expense_void"),
    path("budgets/", budget_detail, name="budget_detail"),
    path("budgets/edit/", budget_edit, name="budget_edit"),
    path("budgets/copy/", budget_copy, name="budget_copy"),
    path("budgets/history/", budget_history, name="budget_history"),
]
