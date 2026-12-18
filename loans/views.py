from decimal import Decimal

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Sum
from django.shortcuts import redirect, render

from core.access import get_household_object, household_member_required
from core.dates import month_bounds, resolve_selected_month
from finance_accounts.services import ZERO_INR, quantize_inr

from .forms import (
    EarlyRepaymentSimulatorForm,
    InstallmentEditForm,
    LoanBalanceSnapshotForm,
    LoanForm,
    LoanPaymentForm,
    ScheduleGenerateForm,
)
from .models import Loan, LoanInstallment, LoanPayment
from .services import (
    generate_emi_schedule,
    record_balance_snapshot,
    record_loan_payment,
    save_loan,
    simulate_early_repayment,
    update_future_installment,
    void_loan_payment,
)


@household_member_required
def loan_list(request):
    membership = request.household_membership
    loans = Loan.objects.filter(household=membership.household).order_by(
        "status", "name"
    )
    active_loans = [loan for loan in loans if loan.status == Loan.Status.ACTIVE]
    total_outstanding = quantize_inr(
        sum((loan.current_outstanding_principal for loan in active_loans), ZERO_INR)
    )
    total_emi_commitment = quantize_inr(
        sum((loan.emi_amount for loan in active_loans), ZERO_INR)
    )
    return render(
        request,
        "loans/list.html",
        {
            "loans": loans,
            "total_outstanding": total_outstanding,
            "total_emi_commitment": total_emi_commitment,
        },
    )


@household_member_required
def loan_edit(request, pk=None):
    membership = request.household_membership
    loan = get_household_object(request.user, Loan, pk=pk) if pk else None
    form = LoanForm(request.POST or None, instance=loan, household=membership.household)
    if request.method == "POST" and form.is_valid():
        saved = save_loan(
            household=membership.household,
            actor=request.user,
            form=form,
            instance=loan,
        )
        messages.success(
            request,
            f"Loan '{saved.name}' updated." if loan else f"Loan '{saved.name}' added.",
        )
        return redirect("loan_detail", pk=saved.pk)
    return render(request, "loans/form.html", {"form": form, "loan": loan})


@household_member_required
def loan_detail(request, pk):
    membership = request.household_membership
    loan = get_household_object(request.user, Loan, pk=pk)
    installments = loan.installments.filter(is_superseded=False).order_by(
        "due_date", "installment_number"
    )
    payments = loan.payments.select_related("source_account", "installment").order_by(
        "-payment_date", "-pk"
    )
    snapshots = loan.balance_snapshots.select_related("created_by").order_by(
        "-snapshot_date", "-pk"
    )
    total_paid = (
        payments.filter(is_void=False).aggregate(total=Sum("amount"))["total"]
        or ZERO_INR
    )

    schedule_form = ScheduleGenerateForm(loan=loan, auto_id="id_sched_%s")
    payment_form = LoanPaymentForm(household=membership.household, loan=loan)
    snapshot_form = LoanBalanceSnapshotForm(
        household=membership.household, loan=loan, auto_id="id_snap_%s"
    )

    sim_initial = {
        "outstanding_principal": loan.current_outstanding_principal or Decimal("1.00"),
        "annual_interest_rate": loan.annual_interest_rate or Decimal("0.000"),
        "monthly_emi": loan.emi_amount or Decimal("1.00"),
    }
    sim_form = EarlyRepaymentSimulatorForm(initial=sim_initial, auto_id="id_sim_%s")
    projection = None
    if request.GET.get("simulate") == "1":
        sim_form = EarlyRepaymentSimulatorForm(request.GET, auto_id="id_sim_%s")
        if sim_form.is_valid():
            try:
                projection = simulate_early_repayment(
                    outstanding_principal=sim_form.cleaned_data[
                        "outstanding_principal"
                    ],
                    annual_interest_rate=sim_form.cleaned_data["annual_interest_rate"],
                    monthly_emi=sim_form.cleaned_data["monthly_emi"],
                    lump_sum_prepayment=sim_form.cleaned_data["lump_sum_prepayment"]
                    or ZERO_INR,
                    extra_monthly_payment=sim_form.cleaned_data["extra_monthly_payment"]
                    or ZERO_INR,
                )
            except ValidationError as exc:
                sim_form.add_error(None, " ".join(exc.messages))

    return render(
        request,
        "loans/detail.html",
        {
            "loan": loan,
            "installments": installments,
            "payments": payments,
            "snapshots": snapshots,
            "total_paid": quantize_inr(total_paid),
            "schedule_form": schedule_form,
            "payment_form": payment_form,
            "snapshot_form": snapshot_form,
            "sim_form": sim_form,
            "projection": projection,
        },
    )


@household_member_required
def loan_generate_schedule(request, pk):
    membership = request.household_membership
    loan = get_household_object(request.user, Loan, pk=pk)
    if request.method != "POST":
        return redirect("loan_detail", pk=loan.pk)
    form = ScheduleGenerateForm(request.POST, loan=loan)
    if form.is_valid():
        try:
            created = generate_emi_schedule(
                household=membership.household,
                actor=request.user,
                loan=loan,
                first_due_date=form.cleaned_data["first_due_date"],
                count=form.cleaned_data["count"],
                include_reducing_balance_estimate=form.cleaned_data[
                    "include_reducing_balance_estimate"
                ],
            )
            messages.success(
                request, f"Generated {len(created)} scheduled installment(s)."
            )
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
    else:
        messages.error(request, "Please check the schedule generation inputs.")
    return redirect("loan_detail", pk=loan.pk)


@household_member_required
def installment_edit(request, pk):
    membership = request.household_membership
    installment = get_household_object(request.user, LoanInstallment, pk=pk)
    if installment.amount_paid > ZERO_INR or installment.status in (
        LoanInstallment.Status.PAID,
        LoanInstallment.Status.PARTIAL,
    ):
        messages.error(
            request, "Paid or partially paid installments cannot be modified."
        )
        return redirect("loan_detail", pk=installment.loan_id)

    form = InstallmentEditForm(request.POST or None, instance=installment)
    if request.method == "POST" and form.is_valid():
        try:
            update_future_installment(
                household=membership.household,
                actor=request.user,
                installment=installment,
                due_date=form.cleaned_data["due_date"],
                expected_amount=form.cleaned_data["expected_amount"],
                principal_component=form.cleaned_data["principal_component"],
                interest_component=form.cleaned_data["interest_component"],
                status=form.cleaned_data["status"],
                notes=form.cleaned_data["notes"],
            )
            messages.success(request, "Installment updated.")
            return redirect("loan_detail", pk=installment.loan_id)
        except ValidationError as exc:
            form.add_error(None, " ".join(exc.messages))
    return render(
        request,
        "loans/installment_form.html",
        {"form": form, "installment": installment},
    )


@household_member_required
def loan_record_payment(request, pk):
    membership = request.household_membership
    loan = get_household_object(request.user, Loan, pk=pk)
    if request.method != "POST":
        return redirect("loan_detail", pk=loan.pk)
    form = LoanPaymentForm(request.POST, household=membership.household, loan=loan)
    if form.is_valid():
        try:
            record_loan_payment(
                household=membership.household,
                actor=request.user,
                loan=loan,
                installment=form.cleaned_data["installment"],
                payment_date=form.cleaned_data["payment_date"],
                amount=form.cleaned_data["amount"],
                principal_paid=form.cleaned_data["principal_paid"],
                interest_paid=form.cleaned_data["interest_paid"],
                is_prepayment=form.cleaned_data["is_prepayment"],
                source_account=form.cleaned_data["source_account"],
                reference=form.cleaned_data["reference"],
                notes=form.cleaned_data["notes"],
            )
            messages.success(request, "Loan payment recorded.")
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
    else:
        for errs in form.errors.values():
            for err in errs:
                messages.error(request, err)
    return redirect("loan_detail", pk=loan.pk)


@household_member_required
def loan_payment_void(request, pk):
    membership = request.household_membership
    payment = get_household_object(request.user, LoanPayment, pk=pk)
    if payment.is_void:
        messages.info(request, "This loan payment is already voided.")
        return redirect("loan_detail", pk=payment.loan_id)
    if request.method == "POST":
        reason = request.POST.get("reason", "")
        try:
            void_loan_payment(
                household=membership.household,
                actor=request.user,
                payment=payment,
                reason=reason,
            )
            messages.success(request, "Loan payment voided.")
            return redirect("loan_detail", pk=payment.loan_id)
        except ValidationError as exc:
            return render(
                request,
                "loans/payment_void.html",
                {"payment": payment, "error": " ".join(exc.messages)},
            )
    return render(request, "loans/payment_void.html", {"payment": payment})


@household_member_required
def loan_record_snapshot(request, pk):
    membership = request.household_membership
    loan = get_household_object(request.user, Loan, pk=pk)
    if request.method != "POST":
        return redirect("loan_detail", pk=loan.pk)
    form = LoanBalanceSnapshotForm(
        request.POST, household=membership.household, loan=loan
    )
    if form.is_valid():
        record_balance_snapshot(
            household=membership.household,
            actor=request.user,
            loan=loan,
            snapshot_date=form.cleaned_data["snapshot_date"],
            outstanding_principal=form.cleaned_data["outstanding_principal"],
            source_note=form.cleaned_data["source_note"],
        )
        messages.success(
            request, "Lender balance snapshot recorded and loan balance reconciled."
        )
    else:
        for errs in form.errors.values():
            for err in errs:
                messages.error(request, err)
    return redirect("loan_detail", pk=loan.pk)


@household_member_required
def emi_calendar(request):
    membership = request.household_membership
    year, month, _ = resolve_selected_month(request.GET.get("month"))
    start_day, end_day = month_bounds(year, month)
    installments = (
        LoanInstallment.objects.filter(
            household=membership.household,
            is_superseded=False,
            due_date__range=(start_day, end_day),
        )
        .select_related("loan")
        .order_by("due_date", "loan__name")
    )
    overdue = (
        LoanInstallment.objects.filter(
            household=membership.household,
            is_superseded=False,
            due_date__lt=start_day,
        )
        .exclude(
            status__in=[LoanInstallment.Status.PAID, LoanInstallment.Status.SKIPPED]
        )
        .select_related("loan")
        .order_by("due_date", "loan__name")
    )
    due_total = quantize_inr(
        sum((item.expected_amount for item in installments), ZERO_INR)
    )
    paid_total = quantize_inr(
        sum((item.amount_paid for item in installments), ZERO_INR)
    )
    return render(
        request,
        "loans/calendar.html",
        {
            "selected_month": f"{year:04d}-{month:02d}",
            "installments": installments,
            "overdue_installments": overdue,
            "due_total": due_total,
            "paid_total": paid_total,
        },
    )
