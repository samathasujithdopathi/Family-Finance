from django.urls import path

from .views import account_edit, accounts, categories, category_edit

urlpatterns = [
    path("accounts/", accounts, name="finance_accounts"),
    path("accounts/add/", account_edit, name="account_add"),
    path("accounts/<int:pk>/edit/", account_edit, name="account_edit"),
    path("categories/", categories, name="categories"),
    path("categories/add/", category_edit, name="category_add"),
    path("categories/<int:pk>/edit/", category_edit, name="category_edit"),
]
