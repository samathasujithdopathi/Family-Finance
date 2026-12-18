from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render

from core.access import get_household_object, household_member_required
from core.dates import resolve_selected_month
from expenses.models import ExpenseEntry
from finance_accounts.services import ZERO_INR, ensure_default_categories, quantize_inr

from .forms import (
    CardCsvImportForm,
    CardPaymentForm,
    CardStatementForm,
    CreditCardForm,
)
from .models import CardPayment, CardStatement, CreditCard
from .services import (
    calculate_card_balance,
    commit_card_csv_import,
    compute_cycle_dates,
    get_monthly_card_spending_report,
    preview_card_csv_import,
    record_card_payment,
    save_card_statement,
    save_credit_card,
    void_card_payment,
)


@household_member_required
def card_list(request):
    membership = request.household_membership
    cards = CreditCard.objects.filter(household=membership.household).order_by(
        "status", "nickname"
    )
    summaries = [calculate_card_balance(card) for card in cards]
    total_outstanding = quantize_inr(
        sum((item.outstanding_balance for item in summaries), ZERO_INR)
    )
    return render(
        request,
        "cards/list.html",
        {
            "card_summaries": summaries,
            "total_outstanding": total_outstanding,
        },
    )


@household_member_required
def card_edit(request, pk=None):
    membership = request.household_membership
    card = get_household_object(request.user, CreditCard, pk=pk) if pk else None
    form = CreditCardForm(
        request.POST or None, instance=card, household=membership.household
    )
    if request.method == "POST" and form.is_valid():
        saved = save_credit_card(
            household=membership.household,
            actor=request.user,
            form=form,
            instance=card,
        )
        messages.success(
            request,
            f"Card '{saved.nickname}' updated."
            if card
            else f"Card '{saved.nickname}' added.",
        )
        return redirect("card_detail", pk=saved.pk)
    return render(request, "cards/form.html", {"form": form, "card": card})


@household_member_required
def card_detail(request, pk):
    membership = request.household_membership
    card = get_household_object(request.user, CreditCard, pk=pk)
    balance = calculate_card_balance(card)
    statements = card.statements.order_by("-due_date", "-generation_date")
    unbilled_expenses = ExpenseEntry.objects.filter(
        household=membership.household,
        credit_card=card,
        card_statement__isnull=True,
        is_void=False,
    ).select_related("category")
    payments = card.payments.select_related("source_account", "statement").order_by(
        "-payment_date", "-pk"
    )
    payment_form = CardPaymentForm(household=membership.household, card=card)
    return render(
        request,
        "cards/detail.html",
        {
            "card": card,
            "balance": balance,
            "statements": statements,
            "unbilled_expenses": unbilled_expenses,
            "payments": payments,
            "payment_form": payment_form,
        },
    )


@household_member_required
def statement_edit(request, card_pk, pk=None):
    membership = request.household_membership
    card = get_household_object(request.user, CreditCard, pk=card_pk)
    stmt = (
        get_household_object(request.user, CardStatement, pk=pk, card=card)
        if pk
        else None
    )
    initial = None
    if stmt is None and request.method == "GET":
        year, month, _ = resolve_selected_month(request.GET.get("month"))
        p_start, p_end, gen_date, due_date = compute_cycle_dates(card, year, month)
        initial = {
            "billing_period_start": p_start,
            "billing_period_end": p_end,
            "generation_date": gen_date,
            "due_date": due_date,
        }
    form = CardStatementForm(
        request.POST or None,
        instance=stmt,
        household=membership.household,
        card=card,
        initial=initial,
    )
    if request.method == "POST" and form.is_valid():
        save_card_statement(
            household=membership.household,
            actor=request.user,
            card=card,
            form=form,
            instance=stmt,
        )
        messages.success(
            request,
            "Card statement updated." if stmt else "Card statement recorded.",
        )
        return redirect("card_detail", pk=card.pk)
    return render(
        request,
        "cards/statement_form.html",
        {"form": form, "card": card, "statement": stmt},
    )


@household_member_required
def card_record_payment(request, pk):
    membership = request.household_membership
    card = get_household_object(request.user, CreditCard, pk=pk)
    if request.method != "POST":
        return redirect("card_detail", pk=card.pk)
    form = CardPaymentForm(request.POST, household=membership.household, card=card)
    if form.is_valid():
        try:
            record_card_payment(
                household=membership.household,
                actor=request.user,
                card=card,
                statement=form.cleaned_data["statement"],
                payment_date=form.cleaned_data["payment_date"],
                amount=form.cleaned_data["amount"],
                source_account=form.cleaned_data["source_account"],
                reference=form.cleaned_data["reference"],
                notes=form.cleaned_data["notes"],
            )
            messages.success(
                request,
                "Card bill payment recorded (settled liability without counting as "
                "a second expense).",
            )
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
    else:
        for errs in form.errors.values():
            for err in errs:
                messages.error(request, err)
    return redirect("card_detail", pk=card.pk)


@household_member_required
def card_payment_void(request, pk):
    membership = request.household_membership
    payment = get_household_object(request.user, CardPayment, pk=pk)
    if payment.is_void:
        messages.info(request, "This card payment is already voided.")
        return redirect("card_detail", pk=payment.card_id)
    if request.method == "POST":
        reason = request.POST.get("reason", "")
        try:
            void_card_payment(
                household=membership.household,
                actor=request.user,
                payment=payment,
                reason=reason,
            )
            messages.success(request, "Card payment voided.")
            return redirect("card_detail", pk=payment.card_id)
        except ValidationError as exc:
            return render(
                request,
                "cards/payment_void.html",
                {"payment": payment, "error": " ".join(exc.messages)},
            )
    return render(request, "cards/payment_void.html", {"payment": payment})


@household_member_required
def card_csv_import(request, pk):
    membership = request.household_membership
    ensure_default_categories(membership.household, actor=request.user)
    card = get_household_object(request.user, CreditCard, pk=pk)
    form = CardCsvImportForm(request.POST or None, request.FILES or None, card=card)
    preview_rows = None
    csv_payload = ""

    if request.method == "POST" and form.is_valid():
        csv_payload = form.cleaned_data["resolved_csv_text"]
        action = request.POST.get("action", "preview")
        try:
            preview_rows = preview_card_csv_import(
                household=membership.household,
                card=card,
                csv_text=csv_payload,
            )
            if action == "commit":
                count = commit_card_csv_import(
                    household=membership.household,
                    actor=request.user,
                    card=card,
                    statement=form.cleaned_data["statement"],
                    csv_text=csv_payload,
                    allow_duplicates=form.cleaned_data["allow_duplicates"],
                )
                messages.success(
                    request, f"Imported {count} credit-card transaction(s)."
                )
                return redirect("card_detail", pk=card.pk)
        except ValidationError as exc:
            form.add_error(None, " ".join(exc.messages))

    if csv_payload and request.method == "POST":
        saved_errors = form.errors.copy()
        form = CardCsvImportForm(
            initial={
                "csv_text": csv_payload,
                "statement": request.POST.get("statement") or None,
                "allow_duplicates": bool(request.POST.get("allow_duplicates")),
            },
            card=card,
        )
        if saved_errors:
            form._errors = saved_errors

    return render(
        request,
        "cards/csv_import.html",
        {
            "card": card,
            "form": form,
            "preview_rows": preview_rows,
            "csv_payload": csv_payload,
        },
    )


@household_member_required
def card_spending_report(request):
    membership = request.household_membership
    year, month, _ = resolve_selected_month(request.GET.get("month"))
    report = get_monthly_card_spending_report(membership.household, year, month)
    return render(request, "cards/report.html", {"report": report})
