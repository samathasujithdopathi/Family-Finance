from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone


class Loan(models.Model):
    class LoanType(models.TextChoices):
        HOME = "HOME", "Home loan"
        CAR = "CAR", "Car loan"
        PERSONAL = "PERSONAL", "Personal loan"
        EDUCATION = "EDUCATION", "Education loan"
        GOLD = "GOLD", "Gold loan"
        OTHER = "OTHER", "Other"

    class InterestRateType(models.TextChoices):
        FIXED = "FIXED", "Fixed"
        FLOATING = "FLOATING", "Floating"
        UNKNOWN = "UNKNOWN", "Unknown"

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        PAUSED = "PAUSED", "Paused"
        CLOSED = "CLOSED", "Closed"

    household = models.ForeignKey(
        "core.Household",
        on_delete=models.PROTECT,
        related_name="loans",
    )
    name = models.CharField(max_length=120)
    lender_name = models.CharField(max_length=120, blank=True)
    loan_type = models.CharField(max_length=15, choices=LoanType.choices)
    original_principal = models.DecimalField(max_digits=14, decimal_places=2)
    current_outstanding_principal = models.DecimalField(max_digits=14, decimal_places=2)
    annual_interest_rate = models.DecimalField(
        max_digits=6,
        decimal_places=3,
        null=True,
        blank=True,
    )
    interest_rate_type = models.CharField(
        max_length=10,
        choices=InterestRateType.choices,
        default=InterestRateType.UNKNOWN,
    )
    start_date = models.DateField()
    tenure_months = models.PositiveIntegerField(null=True, blank=True)
    emi_amount = models.DecimalField(max_digits=14, decimal_places=2)
    due_day = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(31)]
    )
    next_due_date = models.DateField(null=True, blank=True)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.ACTIVE
    )
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_loans",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="updated_loans",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(original_principal__gt=0),
                name="loan_original_principal_positive",
            ),
            models.CheckConstraint(
                condition=Q(current_outstanding_principal__gte=0),
                name="loan_outstanding_nonnegative",
            ),
            models.CheckConstraint(
                condition=Q(emi_amount__gte=0),
                name="loan_emi_nonnegative",
            ),
            models.CheckConstraint(
                condition=Q(due_day__gte=1, due_day__lte=31),
                name="loan_due_day_valid",
            ),
        ]
        indexes = [
            models.Index(
                fields=("household", "status", "next_due_date"),
                name="loan_hh_status_due_idx",
            )
        ]
        ordering = ("name",)

    def clean(self):
        self.name = (self.name or "").strip()
        self.lender_name = (self.lender_name or "").strip()
        self.notes = (self.notes or "").strip()
        if not self.name:
            raise ValidationError({"name": "Loan name is required."})
        if self.original_principal is None or self.original_principal <= Decimal(
            "0.00"
        ):
            raise ValidationError(
                {"original_principal": "Original principal must be greater than zero."}
            )
        if (
            self.current_outstanding_principal is None
            or self.current_outstanding_principal < Decimal("0.00")
        ):
            raise ValidationError(
                {
                    "current_outstanding_principal": (
                        "Outstanding principal cannot be negative."
                    )
                }
            )
        if (
            self.annual_interest_rate is not None
            and self.annual_interest_rate < Decimal("0.000")
        ):
            raise ValidationError(
                {"annual_interest_rate": "Interest rate cannot be negative."}
            )
        if self.emi_amount is None or self.emi_amount < Decimal("0.00"):
            raise ValidationError({"emi_amount": "EMI amount cannot be negative."})

    def __str__(self):
        return self.name


class LoanInstallment(models.Model):
    class Status(models.TextChoices):
        UPCOMING = "UPCOMING", "Upcoming"
        DUE = "DUE", "Due"
        PARTIAL = "PARTIAL", "Partial"
        PAID = "PAID", "Paid"
        OVERDUE = "OVERDUE", "Overdue"
        SKIPPED = "SKIPPED", "Skipped"

    household = models.ForeignKey(
        "core.Household",
        on_delete=models.PROTECT,
        related_name="loan_installments",
    )
    loan = models.ForeignKey(
        Loan,
        on_delete=models.PROTECT,
        related_name="installments",
    )
    installment_number = models.PositiveIntegerField()
    due_date = models.DateField()
    expected_amount = models.DecimalField(max_digits=14, decimal_places=2)
    principal_component = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True
    )
    interest_component = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True
    )
    amount_paid = models.DecimalField(
        max_digits=14, decimal_places=2, default=Decimal("0.00")
    )
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.UPCOMING
    )
    is_superseded = models.BooleanField(default=False)
    notes = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("loan", "installment_number"),
                condition=Q(is_superseded=False),
                name="unique_active_installment_number_per_loan",
            ),
            models.CheckConstraint(
                condition=Q(expected_amount__gt=0),
                name="installment_expected_positive",
            ),
            models.CheckConstraint(
                condition=Q(amount_paid__gte=0),
                name="installment_paid_nonnegative",
            ),
        ]
        indexes = [
            models.Index(
                fields=("household", "due_date", "status"),
                name="inst_hh_due_status_idx",
            )
        ]
        ordering = ("due_date", "installment_number", "pk")

    @property
    def remaining_amount(self) -> Decimal:
        return max(self.expected_amount - self.amount_paid, Decimal("0.00"))

    def effective_status(self, *, as_of: object = None) -> str:
        """Compute live display status including overdue/due-today checks."""
        if self.status in (self.Status.PAID, self.Status.SKIPPED):
            return self.status
        today = as_of or timezone.localdate()
        if self.amount_paid >= self.expected_amount:
            return self.Status.PAID
        if self.due_date < today:
            return self.Status.OVERDUE
        if self.amount_paid > Decimal("0.00"):
            return self.Status.PARTIAL
        if self.due_date == today:
            return self.Status.DUE
        return self.Status.UPCOMING

    def clean(self):
        if (
            self.loan_id
            and self.household_id
            and self.loan.household_id != self.household_id
        ):
            raise ValidationError({"loan": "Loan does not belong to this household."})
        if self.expected_amount is None or self.expected_amount <= Decimal("0.00"):
            raise ValidationError(
                {"expected_amount": "Expected amount must be greater than zero."}
            )
        if self.principal_component is not None and self.principal_component < Decimal(
            "0.00"
        ):
            raise ValidationError(
                {"principal_component": "Principal component cannot be negative."}
            )
        if self.interest_component is not None and self.interest_component < Decimal(
            "0.00"
        ):
            raise ValidationError(
                {"interest_component": "Interest component cannot be negative."}
            )

    def __str__(self):
        return f"{self.loan.name} #{self.installment_number} ({self.due_date})"


class LoanPayment(models.Model):
    household = models.ForeignKey(
        "core.Household",
        on_delete=models.PROTECT,
        related_name="loan_payments",
    )
    loan = models.ForeignKey(
        Loan,
        on_delete=models.PROTECT,
        related_name="payments",
    )
    installment = models.ForeignKey(
        LoanInstallment,
        on_delete=models.PROTECT,
        related_name="payments",
        null=True,
        blank=True,
    )
    payment_date = models.DateField()
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    principal_paid = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True
    )
    interest_paid = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True
    )
    is_prepayment = models.BooleanField(default=False)
    source_account = models.ForeignKey(
        "finance_accounts.FinancialAccount",
        on_delete=models.PROTECT,
        related_name="loan_payments",
        null=True,
        blank=True,
    )
    reference = models.CharField(max_length=120, blank=True)
    notes = models.TextField(blank=True)
    is_void = models.BooleanField(default=False)
    void_reason = models.CharField(max_length=500, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_loan_payments",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="updated_loan_payments",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0),
                name="loan_payment_amount_positive",
            )
        ]
        indexes = [
            models.Index(
                fields=("household", "is_void", "payment_date"),
                name="loan_pay_hh_void_date_idx",
            )
        ]
        ordering = ("-payment_date", "-pk")

    def clean(self):
        self.reference = (self.reference or "").strip()
        self.notes = (self.notes or "").strip()
        self.void_reason = (self.void_reason or "").strip()
        if self.amount is None or self.amount <= Decimal("0.00"):
            raise ValidationError(
                {"amount": "Payment amount must be greater than zero."}
            )
        if (
            self.loan_id
            and self.household_id
            and self.loan.household_id != self.household_id
        ):
            raise ValidationError({"loan": "Loan does not belong to this household."})
        if (
            self.installment_id
            and self.loan_id
            and self.installment.loan_id != self.loan_id
        ):
            raise ValidationError(
                {"installment": "Installment does not belong to the selected loan."}
            )
        if (
            self.source_account_id
            and self.household_id
            and self.source_account.household_id != self.household_id
        ):
            raise ValidationError(
                {"source_account": "Account does not belong to this household."}
            )
        if self.principal_paid is not None and self.principal_paid < Decimal("0.00"):
            raise ValidationError(
                {"principal_paid": "Principal paid cannot be negative."}
            )
        if self.interest_paid is not None and self.interest_paid < Decimal("0.00"):
            raise ValidationError(
                {"interest_paid": "Interest paid cannot be negative."}
            )
        if (
            self.principal_paid is not None
            and self.interest_paid is not None
            and self.principal_paid + self.interest_paid != self.amount
        ):
            raise ValidationError(
                "Principal paid plus interest paid must equal the total payment amount."
            )
        if self.principal_paid is not None and self.principal_paid > self.amount:
            raise ValidationError(
                {"principal_paid": "Principal paid cannot exceed total payment."}
            )
        if self.interest_paid is not None and self.interest_paid > self.amount:
            raise ValidationError(
                {"interest_paid": "Interest paid cannot exceed total payment."}
            )
        if self.is_void and not self.void_reason:
            raise ValidationError({"void_reason": "A void reason is required."})

    def __str__(self):
        return f"{self.loan.name} payment ₹{self.amount} ({self.payment_date})"


class LoanBalanceSnapshot(models.Model):
    household = models.ForeignKey(
        "core.Household",
        on_delete=models.PROTECT,
        related_name="loan_balance_snapshots",
    )
    loan = models.ForeignKey(
        Loan,
        on_delete=models.PROTECT,
        related_name="balance_snapshots",
    )
    snapshot_date = models.DateField()
    outstanding_principal = models.DecimalField(max_digits=14, decimal_places=2)
    source_note = models.CharField(max_length=250)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_loan_snapshots",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(outstanding_principal__gte=0),
                name="loan_snapshot_nonnegative",
            ),
            models.CheckConstraint(
                condition=~Q(source_note=""),
                name="loan_snapshot_note_required",
            ),
        ]
        ordering = ("-snapshot_date", "-pk")

    def clean(self):
        self.source_note = (self.source_note or "").strip()
        if not self.source_note:
            raise ValidationError(
                {"source_note": "Lender statement / reconciliation note is required."}
            )
        if self.outstanding_principal is None or self.outstanding_principal < Decimal(
            "0.00"
        ):
            raise ValidationError(
                {"outstanding_principal": "Outstanding principal cannot be negative."}
            )
        if (
            self.loan_id
            and self.household_id
            and self.loan.household_id != self.household_id
        ):
            raise ValidationError({"loan": "Loan does not belong to this household."})

    def __str__(self):
        return (
            f"{self.loan.name} balance ₹{self.outstanding_principal} "
            f"on {self.snapshot_date}"
        )
