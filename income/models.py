from django.conf import settings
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
        ordering = ("-transaction_date", "-pk")

    def __str__(self):
        return f"{self.amount} income"
