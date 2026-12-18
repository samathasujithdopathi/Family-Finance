from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q


class IncomeEntry(models.Model):
    household = models.ForeignKey(
        "core.Household",
        on_delete=models.PROTECT,
        related_name="income_entries",
    )
    transaction_date = models.DateField()
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    category = models.ForeignKey(
        "finance_accounts.Category",
        on_delete=models.PROTECT,
        related_name="income_entries",
    )
    account = models.ForeignKey(
        "finance_accounts.FinancialAccount",
        on_delete=models.PROTECT,
        related_name="income_entries",
    )
    description = models.CharField(max_length=200, blank=True)
    received_from = models.CharField(max_length=200, blank=True)
    notes = models.TextField(blank=True)
    import_fingerprint = models.CharField(max_length=64, blank=True, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_income_entries",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="updated_income_entries",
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
                name="income_amount_must_be_positive",
            )
        ]
        indexes = [
            models.Index(
                fields=("household", "is_void", "transaction_date"),
                name="inc_hh_void_date_idx",
            )
        ]
        ordering = ("-transaction_date", "-pk")

    def clean(self):
        self.description = (self.description or "").strip()
        self.received_from = (self.received_from or "").strip()
        self.notes = (self.notes or "").strip()
        self.void_reason = (self.void_reason or "").strip()
        if self.amount is None or self.amount <= Decimal("0.00"):
            raise ValidationError({"amount": "Amount must be greater than zero."})
        if self.category_id and self.household_id:
            if self.category.household_id != self.household_id:
                raise ValidationError(
                    {"category": "Category does not belong to this household."}
                )
            if self.category.category_type != "INCOME":
                raise ValidationError({"category": "Select an income category."})
        if (
            self.account_id
            and self.household_id
            and self.account.household_id != self.household_id
        ):
            raise ValidationError(
                {"account": "Account does not belong to this household."}
            )
        if self.is_void and not self.void_reason:
            raise ValidationError({"void_reason": "A void reason is required."})

    def __str__(self):
        return f"{self.amount} income"
