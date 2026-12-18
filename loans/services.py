import calendar
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from core.models import AuditEvent
from finance_accounts.services import ZERO_INR, quantize_inr

from .models import Loan, LoanBalanceSnapshot, LoanInstallment, LoanPayment


def clamp_due_date(year: int, month: int, due_day: int) -> date:
    """Return a valid date clamping due_day (1-31) to the month's last day."""
    _, last_day = calendar.monthrange(year, month)
    return date(year, month, min(due_day, last_day))


def add_months_due_date(anchor_date: date, months_offset: int, due_day: int) -> date:
    """Advance anchor_date by months_offset months and clamp to due_day."""
    total_months = (anchor_date.year * 12 + (anchor_date.month - 1)) + months_offset
    year = total_months // 12
    month = (total_months % 12) + 1
    return clamp_due_date(year, month, due_day)


def _refresh_loan_next_due_date(loan: Loan) -> None:
    upcoming = (
        loan.installments.filter(
            is_superseded=False,
            status__in=[
                LoanInstallment.Status.UPCOMING,
                LoanInstallment.Status.DUE,
                LoanInstallment.Status.PARTIAL,
                LoanInstallment.Status.OVERDUE,
            ],
        )
        .order_by("due_date", "installment_number")
        .first()
    )
    loan.next_due_date = upcoming.due_date if upcoming else None
    loan.save(update_fields=["next_due_date", "updated_at"])


@transaction.atomic
def save_loan(*, household, actor, form, instance: Loan | None = None) -> Loan:
    """Create or update a household Loan with AuditEvent."""
    is_new = instance is None
    loan = form.save(commit=False)
    loan.household = household
    if is_new:
        loan.created_by = actor
    else:
        loan.created_by = instance.created_by
    loan.updated_by = actor
    loan.full_clean()
    loan.save()

    AuditEvent.objects.create(
        household=household,
        actor=actor,
        action="loan.create" if is_new else "loan.update",
        model_label="loans.Loan",
        object_id=str(loan.pk),
        metadata={
            "loan_type": loan.loan_type,
            "interest_rate_type": loan.interest_rate_type,
            "status": loan.status,
            "changed_fields": list(form.changed_data) if not is_new else [],
        },
    )
    return loan


@transaction.atomic
def generate_emi_schedule(
    *,
    household,
    actor,
    loan: Loan,
    first_due_date: date,
    count: int,
    include_reducing_balance_estimate: bool = False,
) -> list[LoanInstallment]:
    """
    Generate upcoming EMI installments without overwriting past paid/partial rows.

    Methodology when `include_reducing_balance_estimate=True`:
      Standard monthly reducing-balance compounding with
      monthly_rate = annual_interest_rate / 1200,
      monthly_interest = round(balance * monthly_rate, 2),
      monthly_principal = min(balance, emi_amount - monthly_interest).
    When False (or rate unknown), principal/interest components stay None.
    """
    if loan.household_id != household.id:
        raise ValidationError("Loan does not belong to this household.")
    if loan.emi_amount <= ZERO_INR:
        raise ValidationError("Loan EMI amount must be greater than zero.")
    if count <= 0 or count > 600:
        raise ValidationError("Schedule count must be between 1 and 600.")

    if include_reducing_balance_estimate and (
        loan.annual_interest_rate is None
        or loan.interest_rate_type == Loan.InterestRateType.UNKNOWN
    ):
        raise ValidationError(
            "An explicit interest rate and type are required to estimate "
            "principal/interest splits."
        )

    # Mark untouched future/unpaid installments from first_due_date superseded.
    future_unpaid = loan.installments.filter(
        is_superseded=False,
        due_date__gte=first_due_date,
        amount_paid=ZERO_INR,
    ).exclude(status__in=[LoanInstallment.Status.PAID, LoanInstallment.Status.PARTIAL])
    future_unpaid.update(is_superseded=True)

    max_num = (
        loan.installments.filter(is_superseded=False)
        .order_by("-installment_number")
        .values_list("installment_number", flat=True)
        .first()
        or 0
    )

    sim_balance = quantize_inr(loan.current_outstanding_principal)
    monthly_rate = (
        (loan.annual_interest_rate / Decimal("1200"))
        if include_reducing_balance_estimate and loan.annual_interest_rate is not None
        else None
    )

    created: list[LoanInstallment] = []
    today = timezone.localdate()
    for idx in range(count):
        due = add_months_due_date(first_due_date, idx, loan.due_day)
        principal_comp = None
        interest_comp = None
        expected = quantize_inr(loan.emi_amount)

        if monthly_rate is not None and sim_balance > ZERO_INR:
            interest_comp = quantize_inr(sim_balance * monthly_rate)
            principal_comp = quantize_inr(expected - interest_comp)
            if principal_comp < ZERO_INR:
                principal_comp = ZERO_INR
            if principal_comp > sim_balance:
                principal_comp = sim_balance
                expected = quantize_inr(principal_comp + interest_comp)
            sim_balance = quantize_inr(sim_balance - principal_comp)

        status = (
            LoanInstallment.Status.OVERDUE
            if due < today
            else (
                LoanInstallment.Status.DUE
                if due == today
                else LoanInstallment.Status.UPCOMING
            )
        )
        inst = LoanInstallment.objects.create(
            household=household,
            loan=loan,
            installment_number=max_num + idx + 1,
            due_date=due,
            expected_amount=expected,
            principal_component=principal_comp,
            interest_component=interest_comp,
            status=status,
        )
        created.append(inst)

    _refresh_loan_next_due_date(loan)
    AuditEvent.objects.create(
        household=household,
        actor=actor,
        action="loan_schedule.generate",
        model_label="loans.Loan",
        object_id=str(loan.pk),
        metadata={
            "generated_count": len(created),
            "first_due_date": first_due_date.isoformat(),
            "reducing_balance_split": include_reducing_balance_estimate,
        },
    )
    return created


@transaction.atomic
def update_future_installment(
    *,
    household,
    actor,
    installment: LoanInstallment,
    due_date: date,
    expected_amount: Decimal,
    principal_component: Decimal | None,
    interest_component: Decimal | None,
    status: str,
    notes: str,
) -> LoanInstallment:
    """Update a single unpaid installment without altering historical paid rows."""
    if installment.household_id != household.id:
        raise ValidationError("Installment does not belong to this household.")
    if installment.amount_paid > ZERO_INR or installment.status in (
        LoanInstallment.Status.PAID,
        LoanInstallment.Status.PARTIAL,
    ):
        raise ValidationError(
            "Installments with recorded payments cannot be overwritten."
        )
    installment.due_date = due_date
    installment.expected_amount = quantize_inr(expected_amount)
    installment.principal_component = (
        quantize_inr(principal_component) if principal_component is not None else None
    )
    installment.interest_component = (
        quantize_inr(interest_component) if interest_component is not None else None
    )
    installment.status = status
    installment.notes = (notes or "").strip()
    installment.full_clean()
    installment.save()
    _refresh_loan_next_due_date(installment.loan)

    AuditEvent.objects.create(
        household=household,
        actor=actor,
        action="loan_installment.update",
        model_label="loans.LoanInstallment",
        object_id=str(installment.pk),
        metadata={"due_date": due_date.isoformat(), "status": status},
    )
    return installment


def _recompute_installment_payment_totals(installment: LoanInstallment) -> None:
    paid = (
        installment.payments.filter(is_void=False).aggregate(total=Sum("amount"))[
            "total"
        ]
        or ZERO_INR
    )
    paid = quantize_inr(paid)
    installment.amount_paid = paid
    today = timezone.localdate()
    if paid >= installment.expected_amount:
        installment.status = LoanInstallment.Status.PAID
    elif paid > ZERO_INR:
        installment.status = LoanInstallment.Status.PARTIAL
    elif installment.due_date < today:
        installment.status = LoanInstallment.Status.OVERDUE
    elif installment.due_date == today:
        installment.status = LoanInstallment.Status.DUE
    else:
        installment.status = LoanInstallment.Status.UPCOMING
    installment.save(update_fields=["amount_paid", "status", "updated_at"])


@transaction.atomic
def record_loan_payment(
    *,
    household,
    actor,
    loan: Loan,
    installment: LoanInstallment | None,
    payment_date: date,
    amount: Decimal,
    principal_paid: Decimal | None,
    interest_paid: Decimal | None,
    is_prepayment: bool,
    source_account,
    reference: str = "",
    notes: str = "",
) -> LoanPayment:
    """Record an EMI or partial prepayment with atomic cash/principal updates."""
    if loan.household_id != household.id:
        raise ValidationError("Loan does not belong to this household.")
    if installment is not None and installment.loan_id != loan.pk:
        raise ValidationError("Installment does not belong to this loan.")
    if source_account is not None and source_account.household_id != household.id:
        raise ValidationError("Source account does not belong to this household.")

    payment = LoanPayment(
        household=household,
        loan=loan,
        installment=installment,
        payment_date=payment_date,
        amount=quantize_inr(amount),
        principal_paid=(
            quantize_inr(principal_paid) if principal_paid is not None else None
        ),
        interest_paid=(
            quantize_inr(interest_paid) if interest_paid is not None else None
        ),
        is_prepayment=is_prepayment,
        source_account=source_account,
        reference=reference,
        notes=notes,
        created_by=actor,
        updated_by=actor,
    )
    payment.full_clean()
    payment.save()

    if installment is not None:
        _recompute_installment_payment_totals(installment)

    principal_reduction = payment.principal_paid
    if principal_reduction is None and is_prepayment and payment.interest_paid is None:
        principal_reduction = payment.amount

    if principal_reduction is not None and principal_reduction > ZERO_INR:
        loan.current_outstanding_principal = quantize_inr(
            max(loan.current_outstanding_principal - principal_reduction, ZERO_INR)
        )
        if loan.current_outstanding_principal == ZERO_INR:
            loan.status = Loan.Status.CLOSED
        loan.updated_by = actor
        loan.save(
            update_fields=[
                "current_outstanding_principal",
                "status",
                "updated_at",
                "updated_by",
            ]
        )

    _refresh_loan_next_due_date(loan)
    AuditEvent.objects.create(
        household=household,
        actor=actor,
        action="loan_payment.create",
        model_label="loans.LoanPayment",
        object_id=str(payment.pk),
        metadata={
            "loan_id": loan.pk,
            "is_prepayment": is_prepayment,
            "payment_date": payment.payment_date.isoformat(),
        },
    )
    return payment


@transaction.atomic
def void_loan_payment(
    *, household, actor, payment: LoanPayment, reason: str
) -> LoanPayment:
    """Soft-void a loan payment, reversing linked installment and principal updates."""
    if payment.household_id != household.id:
        raise ValidationError("Payment does not belong to this household.")
    if payment.is_void:
        raise ValidationError("This loan payment is already voided.")
    cleaned_reason = (reason or "").strip()
    if not cleaned_reason:
        raise ValidationError("A void reason is required.")

    payment.is_void = True
    payment.void_reason = cleaned_reason
    payment.updated_by = actor
    payment.save(update_fields=["is_void", "void_reason", "updated_by", "updated_at"])

    if payment.installment_id is not None:
        _recompute_installment_payment_totals(payment.installment)

    principal_restore = payment.principal_paid
    if (
        principal_restore is None
        and payment.is_prepayment
        and payment.interest_paid is None
    ):
        principal_restore = payment.amount
    if principal_restore is not None and principal_restore > ZERO_INR:
        loan = payment.loan
        loan.current_outstanding_principal = quantize_inr(
            loan.current_outstanding_principal + principal_restore
        )
        if (
            loan.status == Loan.Status.CLOSED
            and loan.current_outstanding_principal > ZERO_INR
        ):
            loan.status = Loan.Status.ACTIVE
        loan.updated_by = actor
        loan.save(
            update_fields=[
                "current_outstanding_principal",
                "status",
                "updated_at",
                "updated_by",
            ]
        )

    _refresh_loan_next_due_date(payment.loan)
    AuditEvent.objects.create(
        household=household,
        actor=actor,
        action="loan_payment.void",
        model_label="loans.LoanPayment",
        object_id=str(payment.pk),
        metadata={"loan_id": payment.loan_id, "void_reason_recorded": True},
    )
    return payment


@transaction.atomic
def record_balance_snapshot(
    *,
    household,
    actor,
    loan: Loan,
    snapshot_date: date,
    outstanding_principal: Decimal,
    source_note: str,
) -> LoanBalanceSnapshot:
    """Record manual lender statement reconciliation and sync latest balance."""
    if loan.household_id != household.id:
        raise ValidationError("Loan does not belong to this household.")
    snapshot = LoanBalanceSnapshot(
        household=household,
        loan=loan,
        snapshot_date=snapshot_date,
        outstanding_principal=quantize_inr(outstanding_principal),
        source_note=source_note,
        created_by=actor,
    )
    snapshot.full_clean()
    snapshot.save()

    latest = loan.balance_snapshots.order_by("-snapshot_date", "-pk").first()
    if latest and latest.pk == snapshot.pk:
        loan.current_outstanding_principal = snapshot.outstanding_principal
        if loan.current_outstanding_principal == ZERO_INR:
            loan.status = Loan.Status.CLOSED
        loan.updated_by = actor
        loan.save(
            update_fields=[
                "current_outstanding_principal",
                "status",
                "updated_at",
                "updated_by",
            ]
        )

    AuditEvent.objects.create(
        household=household,
        actor=actor,
        action="loan_snapshot.create",
        model_label="loans.LoanBalanceSnapshot",
        object_id=str(snapshot.pk),
        metadata={
            "loan_id": loan.pk,
            "snapshot_date": snapshot.snapshot_date.isoformat(),
        },
    )
    return snapshot


@dataclass(frozen=True)
class EarlyRepaymentProjection:
    methodology: str
    baseline_months: int
    baseline_total_interest: Decimal
    accelerated_months: int
    accelerated_total_interest: Decimal
    months_saved: int
    interest_saved: Decimal


def simulate_early_repayment(
    *,
    outstanding_principal: Decimal,
    annual_interest_rate: Decimal,
    monthly_emi: Decimal,
    lump_sum_prepayment: Decimal = ZERO_INR,
    extra_monthly_payment: Decimal = ZERO_INR,
) -> EarlyRepaymentProjection:
    """
    Simulate early repayment under standard monthly reducing-balance compounding.

    Formula per month:
      monthly_interest = round(balance * (annual_rate / 1200), 2)
      principal_paid = min(balance, payment - monthly_interest)
    """
    principal = quantize_inr(outstanding_principal)
    rate = Decimal(annual_interest_rate)
    emi = quantize_inr(monthly_emi)
    lump = quantize_inr(lump_sum_prepayment)
    extra = quantize_inr(extra_monthly_payment)

    if principal <= ZERO_INR:
        raise ValidationError("Outstanding principal must be greater than zero.")
    if rate < Decimal("0"):
        raise ValidationError("Annual interest rate cannot be negative.")
    if emi <= ZERO_INR:
        raise ValidationError("Monthly EMI must be greater than zero.")
    if lump < ZERO_INR or extra < ZERO_INR:
        raise ValidationError("Prepayment amounts cannot be negative.")

    monthly_rate = rate / Decimal("1200")

    def _run(start_balance: Decimal, monthly_payment: Decimal) -> tuple[int, Decimal]:
        bal = start_balance
        total_interest = ZERO_INR
        months = 0
        while bal > ZERO_INR:
            if months >= 600:
                raise ValidationError(
                    "EMI is too small to amortize this balance within 600 months."
                )
            interest = quantize_inr(bal * monthly_rate)
            if monthly_payment <= interest and bal > ZERO_INR:
                raise ValidationError(
                    "Monthly payment must exceed monthly interest to amortize loan."
                )
            principal_part = min(bal, quantize_inr(monthly_payment - interest))
            bal = quantize_inr(bal - principal_part)
            total_interest = quantize_inr(total_interest + interest)
            months += 1
        return months, total_interest

    base_months, base_interest = _run(principal, emi)
    accel_start = max(quantize_inr(principal - lump), ZERO_INR)
    accel_months, accel_interest = (
        (0, ZERO_INR)
        if accel_start == ZERO_INR
        else _run(accel_start, quantize_inr(emi + extra))
    )

    return EarlyRepaymentProjection(
        methodology=(
            "Standard monthly reducing-balance compounding "
            "(monthly_rate = annual_rate / 1200, rounded monthly to 2 decimals)."
        ),
        baseline_months=base_months,
        baseline_total_interest=base_interest,
        accelerated_months=accel_months,
        accelerated_total_interest=accel_interest,
        months_saved=max(base_months - accel_months, 0),
        interest_saved=quantize_inr(max(base_interest - accel_interest, ZERO_INR)),
    )
