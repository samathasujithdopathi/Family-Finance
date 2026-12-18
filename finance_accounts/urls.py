from django.urls import path

from .views import (
    account_deactivate,
    account_edit,
    accounts,
    balance_adjustments,
    categories,
    category_deactivate,
    category_edit,
)

urlpatterns = [
    path("accounts/", accounts, name="finance_accounts"),
    path("accounts/add/", account_edit, name="account_add"),
    path("accounts/<int:pk>/edit/", account_edit, name="account_edit"),
    path(
        "accounts/<int:pk>/deactivate/",
        account_deactivate,
        name="account_deactivate",
    ),
    path(
        "accounts/<int:pk>/adjustments/",
        balance_adjustments,
        name="account_adjustments",
    ),
    path("adjustments/", balance_adjustments, name="balance_adjustments"),
    path("categories/", categories, name="categories"),
    path("categories/add/", category_edit, name="category_add"),
    path("categories/<int:pk>/edit/", category_edit, name="category_edit"),
    path(
        "categories/<int:pk>/deactivate/",
        category_deactivate,
        name="category_deactivate",
    ),
]
