from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import redirect, render

from core.access import household_member_required
from core.dates import parse_date_param
from core.models import AuditEvent
from finance_accounts.services import ensure_default_categories

from .forms import HouseholdCsvImportForm
from .services import (
    commit_household_csv_import,
    dismiss_reminder,
    export_dataset_csv,
    export_household_json,
    get_historical_analytics,
    get_household_reminders,
    preview_household_csv_import,
    restore_reminder,
)


@household_member_required
def analytics_view(request):
    membership = request.household_membership
    horizon = 10 if request.GET.get("horizon") == "10" else 5
    data = get_historical_analytics(membership.household, horizon_years=horizon)
    return render(
        request,
        "reports/analytics.html",
        {"analytics": data},
    )


@household_member_required
def reminders_view(request):
    membership = request.household_membership
    include_dismissed = request.GET.get("show_dismissed") == "1"
    reminders = get_household_reminders(
        membership.household, include_dismissed=include_dismissed
    )
    return render(
        request,
        "reports/reminders.html",
        {
            "reminders": reminders,
            "include_dismissed": include_dismissed,
        },
    )


@household_member_required
def reminder_dismiss_view(request):
    membership = request.household_membership
    if request.method == "POST":
        key = (request.POST.get("reminder_key") or "").strip()
        due_date = parse_date_param(request.POST.get("due_date"))
        if key and due_date:
            dismiss_reminder(
                household=membership.household,
                actor=request.user,
                reminder_key=key,
                due_date=due_date,
            )
            messages.success(request, "Reminder dismissed.")
    return redirect("reminders")


@household_member_required
def reminder_restore_view(request):
    membership = request.household_membership
    if request.method == "POST":
        key = (request.POST.get("reminder_key") or "").strip()
        if key:
            restore_reminder(
                household=membership.household,
                actor=request.user,
                reminder_key=key,
            )
            messages.success(request, "Reminder restored.")
    return redirect("reminders")


@household_member_required
def exports_hub(request):
    return render(request, "reports/exports.html")


@household_member_required
def export_csv_view(request):
    membership = request.household_membership
    dataset = (request.GET.get("dataset") or "expenses").strip().lower()
    try:
        filename, content = export_dataset_csv(membership.household, dataset)
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return redirect("exports_hub")

    AuditEvent.objects.create(
        household=membership.household,
        actor=request.user,
        action="export.csv",
        model_label="reports.ReminderDismissal",
        object_id=str(membership.household_id),
        metadata={"dataset": dataset},
    )
    response = HttpResponse(content, content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["Cache-Control"] = "no-store, private"
    return response


@household_member_required
def export_json_view(request):
    membership = request.household_membership
    payload = export_household_json(membership.household)
    AuditEvent.objects.create(
        household=membership.household,
        actor=request.user,
        action="export.json",
        model_label="reports.ReminderDismissal",
        object_id=str(membership.household_id),
    )
    response = HttpResponse(payload, content_type="application/json; charset=utf-8")
    response["Content-Disposition"] = (
        'attachment; filename="household_finance_export.json"'
    )
    response["Cache-Control"] = "no-store, private"
    return response


@household_member_required
def csv_import_view(request):
    membership = request.household_membership
    ensure_default_categories(membership.household, actor=request.user)
    form = HouseholdCsvImportForm(request.POST or None, request.FILES or None)
    preview_rows = None
    csv_payload = ""

    if request.method == "POST" and form.is_valid():
        dataset = form.cleaned_data["dataset"]
        csv_payload = form.cleaned_data["resolved_csv_text"]
        action = request.POST.get("action", "preview")
        try:
            preview_rows = preview_household_csv_import(
                household=membership.household,
                dataset=dataset,
                csv_text=csv_payload,
            )
            if action == "commit":
                count = commit_household_csv_import(
                    household=membership.household,
                    actor=request.user,
                    dataset=dataset,
                    csv_text=csv_payload,
                    allow_duplicates=form.cleaned_data["allow_duplicates"],
                )
                messages.success(request, f"Imported {count} {dataset} transaction(s).")
                return redirect(
                    "income_list" if dataset == "income" else "expense_list"
                )
        except ValidationError as exc:
            form.add_error(None, " ".join(exc.messages))

    if csv_payload and request.method == "POST":
        saved_errors = form.errors.copy()
        form = HouseholdCsvImportForm(
            initial={
                "dataset": request.POST.get("dataset", "expenses"),
                "csv_text": csv_payload,
                "allow_duplicates": bool(request.POST.get("allow_duplicates")),
            }
        )
        if saved_errors:
            form._errors = saved_errors

    return render(
        request,
        "reports/import.html",
        {"form": form, "preview_rows": preview_rows},
    )
