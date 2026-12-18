from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models
from django.db.models import Q


class FinancialAccount(models.Model):
    class AccountType(models.TextChoices):
        BANK = "BANK", "Bank"
        CASH = "CASH", "Cash"
        WALLET = "WALLET", "Wallet"
        OTHER = "OTHER", "Other"

    household = models.ForeignKey(
        "core.Household",
        on_delete=models.PROTECT,
        related_name="financial_accounts",
    )
    name = models.CharField(max_length=120)
    account_type = models.CharField(max_length=10, choices=AccountType.choices)
    institution_name = models.CharField(max_length=120, blank=True)
    masked_reference = models.CharField(
        max_length=4,
        blank=True,
        validators=[RegexValidator(r"^\d{0,4}$", "Use the last four digits only.")],
    )
    opening_balance = models.DecimalField(
        max_digits=14,
        decimal_places=2,
    )
    opening_balance_date = models.DateField()
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_financial_accounts",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("household", "name"),
                name="unique_account_name_per_household",
            )
        ]
        ordering = ("name",)

    def __str__(self):
        return self.name


class Category(models.Model):
    class CategoryType(models.TextChoices):
        INCOME = "INCOME", "Income"
        EXPENSE = "EXPENSE", "Expense"

    household = models.ForeignKey(
        "core.Household",
        on_delete=models.PROTECT,
        related_name="categories",
    )
    name = models.CharField(max_length=120)
    category_type = models.CharField(max_length=10, choices=CategoryType.choices)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("household", "category_type", "name"),
                name="unique_category_per_household_type",
            )
        ]
        ordering = ("category_type", "name")

    def __str__(self):
        return self.name
