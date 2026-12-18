from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q


class ExpenseEntry(models.Model):
    class PaymentMethod(models.TextChoices):
        CASH = "CASH", "Cash"
        BANK_TRANSFER = "BANK_TRANSFER", "Bank transfer"
        DEBIT_CARD = "DEBIT_CARD", "Debit card"
        CREDIT_CARD = "CREDIT_CARD", "Credit card"
        OTHER = "OTHER", "Other"

    CASH_ACCOUNT_REQUIRED_METHODS = frozenset(
        {
            PaymentMethod.CASH,
            PaymentMethod.BANK_TRANSFER,
            PaymentMethod.DEBIT_CARD,
        }
    )

    household = models.ForeignKey(
        "core.Household",
        on_delete=models.PROTECT,
        related_name="expense_entries",
    )
    transaction_date = models.DateField()
    settlement_date = models.DateField(null=True, blank=True)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    category = models.ForeignKey(
        "finance_accounts.Category",
        on_delete=models.PROTECT,
        related_name="expense_entries",
    )
    account = models.ForeignKey(
        "finance_accounts.FinancialAccount",
        on_delete=models.PROTECT,
        related_name="expense_entries",
        null=True,
        blank=True,
    )
    payment_method = models.CharField(
        max_length=20,
        choices=PaymentMethod.choices,
    )
    description = models.CharField(max_length=200, blank=True)
    merchant = models.CharField(max_length=200, blank=True)
    receipt_reference = models.CharField(max_length=200, blank=True)
    notes = models.TextField(blank=True)
    is_recurring_label = models.BooleanField(default=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_expense_entries",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="updated_expense_entries",
        null=True,
        blank=True,
    )
    is_void = models.BooleanField(default=False)
    void_reason = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0),
                name="expense_amount_must_be_positive",
            )
        ]
        indexes = [
            models.Index(
                fields=("household", "is_void", "transaction_date"),
                name="exp_hh_void_date_idx",
            )
        ]
        ordering = ("-transaction_date", "-pk")

    def clean(self):
        self.description = (self.description or "").strip()
        self.merchant = (self.merchant or "").strip()
        self.receipt_reference = (self.receipt_reference or "").strip()
        self.notes = (self.notes or "").strip()
        self.void_reason = (self.void_reason or "").strip()
        if self.amount is None or self.amount <= Decimal("0.00"):
            raise ValidationError({"amount": "Amount must be greater than zero."})
        if self.category_id and self.household_id:
            if self.category.household_id != self.household_id:
                raise ValidationError(
                    {"category": "Category does not belong to this household."}
                )
            if self.category.category_type != "EXPENSE":
                raise ValidationError({"category": "Select an expense category."})
        if (
            self.account_id
            and self.household_id
            and self.account.household_id != self.household_id
        ):
            raise ValidationError(
                {"account": "Account does not belong to this household."}
            )
        if self.payment_method == self.PaymentMethod.CREDIT_CARD and self.account_id:
            raise ValidationError(
                {
                    "account": (
                        "Credit-card purchases must not link to a cash or bank "
                        "account; bank cash is reduced only when paying the card bill."
                    )
                }
            )
        if (
            self.payment_method in self.CASH_ACCOUNT_REQUIRED_METHODS
            and not self.account_id
        ):
            raise ValidationError(
                {"account": "Select the paying cash or bank account."}
            )
        if self.is_void and not self.void_reason:
            raise ValidationError({"void_reason": "A void reason is required."})

    def __str__(self):
        return f"{self.amount} expense"
