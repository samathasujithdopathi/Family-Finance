from django.urls import path

from .views import (
    analytics_view,
    csv_import_view,
    export_csv_view,
    export_json_view,
    exports_hub,
    reminder_dismiss_view,
    reminder_restore_view,
    reminders_view,
)

urlpatterns = [
    path("analytics/", analytics_view, name="analytics"),
    path("reminders/", reminders_view, name="reminders"),
    path("reminders/dismiss/", reminder_dismiss_view, name="reminder_dismiss"),
    path("reminders/restore/", reminder_restore_view, name="reminder_restore"),
    path("exports/", exports_hub, name="exports_hub"),
    path("export/csv/", export_csv_view, name="export_csv"),
    path("export/json/", export_json_view, name="export_json"),
    path("import/", csv_import_view, name="csv_import"),
]
