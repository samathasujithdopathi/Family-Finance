from django.urls import path

from .views import (
    card_csv_import,
    card_detail,
    card_edit,
    card_list,
    card_payment_void,
    card_record_payment,
    card_spending_report,
    statement_edit,
)

urlpatterns = [
    path("", card_list, name="card_list"),
    path("add/", card_edit, name="card_add"),
    path("report/", card_spending_report, name="card_spending_report"),
    path("<int:pk>/", card_detail, name="card_detail"),
    path("<int:pk>/edit/", card_edit, name="card_edit"),
    path(
        "<int:card_pk>/statements/add/",
        statement_edit,
        name="card_statement_add",
    ),
    path(
        "<int:card_pk>/statements/<int:pk>/edit/",
        statement_edit,
        name="card_statement_edit",
    ),
    path("<int:pk>/payments/add/", card_record_payment, name="card_record_payment"),
    path("payments/<int:pk>/void/", card_payment_void, name="card_payment_void"),
    path("<int:pk>/import/", card_csv_import, name="card_csv_import"),
]
