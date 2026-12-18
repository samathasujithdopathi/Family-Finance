from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower
from django.utils import timezone


class CreditCard(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        INACTIVE = "INACTIVE", "Inactive"
        CLOSED = "CLOSED", "Closed"

    household = models.ForeignKey(
        "core.Household",
        on_delete=models.PROTECT,
        related_name="credit_cards",
    )
    nickname = models.CharField(max_length=120)
    issuer = models.CharField(max_length=120)
    last_four = models.CharField(
        max_length=4,
        validators=[
            RegexValidator(r"^\d{4}$", "Enter exactly the last four digits only.")
        ],
    )
    statement_day = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(31)]
    )
    due_day = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(31)]
    )
    credit_limit = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        null=True,
        blank=True,
    )
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.ACTIVE,
    )
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_credit_cards",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="updated_credit_cards",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                Lower("nickname"),
                "household",
                name="unique_card_nickname_ci_per_hh",
            ),
            models.CheckConstraint(
                condition=~Q(nickname=""),
                name="credit_card_nickname_required",
            ),
            models.CheckConstraint(
                condition=Q(statement_day__gte=1, statement_day__lte=31),
                name="credit_card_statement_day_valid",
            ),
            models.CheckConstraint(
                condition=Q(due_day__gte=1, due_day__lte=31),
                name="credit_card_due_day_valid",
            ),
            models.CheckConstraint(
                condition=Q(credit_limit__isnull=True) | Q(credit_limit__gte=0),
                name="credit_card_limit_nonnegative",
            ),
        ]
        ordering = ("nickname",)

    def clean(self):
        self.nickname = (self.nickname or "").strip()
        self.issuer = (self.issuer or "").strip()
        self.last_four = (self.last_four or "").strip()
        self.notes = (self.notes or "").strip()
        if not self.nickname:
            raise ValidationError({"nickname": "Card nickname is required."})
        if not self.issuer:
            raise ValidationError({"issuer": "Card issuer is required."})
        if self.credit_limit is not None and self.credit_limit < Decimal("0.00"):
            raise ValidationError({"credit_limit": "Credit limit cannot be negative."})

    def __str__(self):
        return f"{self.nickname} (•••• {self.last_four})"


class CardStatement(models.Model):
    class Status(models.TextChoices):
        GENERATED = "GENERATED", "Generated"
        PARTIAL = "PARTIAL", "Partially paid"
        PAID = "PAID", "Paid"
        OVERDUE = "OVERDUE", "Overdue"

    household = models.ForeignKey(
        "core.Household",
        on_delete=models.PROTECT,
        related_name="card_statements",
    )
    card = models.ForeignKey(
        CreditCard,
        on_delete=models.PROTECT,
        related_name="statements",
    )
    billing_period_start = models.DateField()
    billing_period_end = models.DateField()
    generation_date = models.DateField()
    due_date = models.DateField()
    total_amount_due = models.DecimalField(max_digits=14, decimal_places=2)
    minimum_amount_due = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        null=True,
        blank=True,
    )
    amount_paid = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    is_itemised = models.BooleanField(default=True)
    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.GENERATED,
    )
    reference = models.CharField(max_length=120, blank=True)
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_card_statements",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="updated_card_statements",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("card", "billing_period_start", "billing_period_end"),
                name="unique_statement_period_per_card",
            ),
            models.CheckConstraint(
                condition=Q(billing_period_end__gte=F("billing_period_start")),
                name="card_stmt_period_valid",
            ),
            models.CheckConstraint(
                condition=Q(due_date__gte=F("generation_date")),
                name="card_stmt_due_after_gen",
            ),
            models.CheckConstraint(
                condition=Q(total_amount_due__gte=0),
                name="card_stmt_total_nonnegative",
            ),
            models.CheckConstraint(
                condition=Q(amount_paid__gte=0),
                name="card_stmt_paid_nonnegative",
            ),
        ]
        indexes = [
            models.Index(
                fields=("household", "due_date", "status"),
                name="card_stmt_hh_due_status_idx",
            )
        ]
        ordering = ("-due_date", "-generation_date", "-pk")

    @property
    def remaining_due(self) -> Decimal:
        return max(self.total_amount_due - self.amount_paid, Decimal("0.00"))

    def effective_status(self, *, as_of=None) -> str:
        if self.amount_paid >= self.total_amount_due:
            return self.Status.PAID
        today = as_of or timezone.localdate()
        if self.due_date < today:
            return self.Status.OVERDUE
        if self.amount_paid > Decimal("0.00"):
            return self.Status.PARTIAL
        return self.Status.GENERATED

    def clean(self):
        self.reference = (self.reference or "").strip()
        self.notes = (self.notes or "").strip()
        if (
            self.card_id
            and self.household_id
            and self.card.household_id != self.household_id
        ):
            raise ValidationError({"card": "Card does not belong to this household."})
        if (
            self.billing_period_start
            and self.billing_period_end
            and self.billing_period_end < self.billing_period_start
        ):
            raise ValidationError(
                {"billing_period_end": "Billing period end cannot precede start."}
            )
        if (
            self.generation_date
            and self.due_date
            and self.due_date < self.generation_date
        ):
            raise ValidationError(
                {"due_date": "Due date cannot be before statement generation date."}
            )
        if self.total_amount_due is None or self.total_amount_due < Decimal("0.00"):
            raise ValidationError(
                {"total_amount_due": "Total amount due cannot be negative."}
            )
        if self.minimum_amount_due is not None and (
            self.minimum_amount_due < Decimal("0.00")
            or self.minimum_amount_due > self.total_amount_due
        ):
            raise ValidationError(
                {
                    "minimum_amount_due": (
                        "Minimum amount due must be between 0 and total due."
                    )
                }
            )

    def __str__(self):
        return (
            f"{self.card.nickname} ({self.billing_period_start} to "
            f"{self.billing_period_end})"
        )


class CardPayment(models.Model):
    household = models.ForeignKey(
        "core.Household",
        on_delete=models.PROTECT,
        related_name="card_payments",
    )
    card = models.ForeignKey(
        CreditCard,
        on_delete=models.PROTECT,
        related_name="payments",
    )
    statement = models.ForeignKey(
        CardStatement,
        on_delete=models.PROTECT,
        related_name="payments",
        null=True,
        blank=True,
    )
    payment_date = models.DateField()
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    source_account = models.ForeignKey(
        "finance_accounts.FinancialAccount",
        on_delete=models.PROTECT,
        related_name="card_payments",
    )
    reference = models.CharField(max_length=120, blank=True)
    notes = models.TextField(blank=True)
    is_void = models.BooleanField(default=False)
    void_reason = models.CharField(max_length=500, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_card_payments",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="updated_card_payments",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0),
                name="card_payment_amount_positive",
            )
        ]
        indexes = [
            models.Index(
                fields=("household", "is_void", "payment_date"),
                name="card_pay_hh_void_date_idx",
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
            self.card_id
            and self.household_id
            and self.card.household_id != self.household_id
        ):
            raise ValidationError({"card": "Card does not belong to this household."})
        if (
            self.statement_id
            and self.card_id
            and self.statement.card_id != self.card_id
        ):
            raise ValidationError(
                {"statement": "Statement does not belong to the selected card."}
            )
        if (
            self.source_account_id
            and self.household_id
            and self.source_account.household_id != self.household_id
        ):
            raise ValidationError(
                {"source_account": "Account does not belong to this household."}
            )
        if self.is_void and not self.void_reason:
            raise ValidationError({"void_reason": "A void reason is required."})

    def __str__(self):
        return f"{self.card.nickname} payment ₹{self.amount} ({self.payment_date})"
