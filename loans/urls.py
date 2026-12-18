from django.urls import path

from .views import (
    emi_calendar,
    installment_edit,
    loan_detail,
    loan_edit,
    loan_generate_schedule,
    loan_list,
    loan_payment_void,
    loan_record_payment,
    loan_record_snapshot,
)

urlpatterns = [
    path("", loan_list, name="loan_list"),
    path("add/", loan_edit, name="loan_add"),
    path("calendar/", emi_calendar, name="emi_calendar"),
    path("<int:pk>/", loan_detail, name="loan_detail"),
    path("<int:pk>/edit/", loan_edit, name="loan_edit"),
    path(
        "<int:pk>/schedule/generate/",
        loan_generate_schedule,
        name="loan_generate_schedule",
    ),
    path("installments/<int:pk>/edit/", installment_edit, name="installment_edit"),
    path("<int:pk>/payments/add/", loan_record_payment, name="loan_record_payment"),
    path("payments/<int:pk>/void/", loan_payment_void, name="loan_payment_void"),
    path(
        "<int:pk>/snapshots/add/",
        loan_record_snapshot,
        name="loan_record_snapshot",
    ),
]
