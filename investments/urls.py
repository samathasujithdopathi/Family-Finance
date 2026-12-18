from django.urls import path

from .views import (
    investment_activity_void,
    investment_detail,
    investment_edit,
    investment_list,
    investment_record_activity,
    investment_record_valuation,
)

urlpatterns = [
    path("", investment_list, name="investment_list"),
    path("add/", investment_edit, name="investment_add"),
    path("<int:pk>/", investment_detail, name="investment_detail"),
    path("<int:pk>/edit/", investment_edit, name="investment_edit"),
    path(
        "<int:pk>/activities/add/",
        investment_record_activity,
        name="investment_record_activity",
    ),
    path(
        "activities/<int:pk>/void/",
        investment_activity_void,
        name="investment_activity_void",
    ),
    path(
        "<int:pk>/valuations/add/",
        investment_record_valuation,
        name="investment_record_valuation",
    ),
]
