from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower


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
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="updated_financial_accounts",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                Lower("name"),
                "household",
                name="unique_account_name_ci_per_household",
            ),
            models.CheckConstraint(
                condition=~Q(name=""),
                name="financial_account_name_required",
            ),
        ]
        indexes = [
            models.Index(
                fields=("household", "is_active", "name"),
                name="fin_acct_hh_active_name_idx",
            )
        ]
        ordering = ("name",)

    def clean(self):
        self.name = (self.name or "").strip()
        self.institution_name = (self.institution_name or "").strip()
        self.masked_reference = (self.masked_reference or "").strip()
        if not self.name:
            raise ValidationError({"name": "Account name is required."})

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
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_categories",
        null=True,
        blank=True,
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="updated_categories",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                Lower("name"),
                "household",
                "category_type",
                name="unique_category_ci_per_hh_type",
            ),
            models.CheckConstraint(
                condition=~Q(name=""),
                name="category_name_required",
            ),
        ]
        indexes = [
            models.Index(
                fields=("household", "category_type", "is_active"),
                name="cat_hh_type_active_idx",
            )
        ]
        ordering = ("category_type", "name")

    def has_transactions(self):
        if not self.pk:
            return False
        return self.income_entries.exists() or self.expense_entries.exists()

    def clean(self):
        self.name = (self.name or "").strip()
        if not self.name:
            raise ValidationError({"name": "Category name is required."})
        if self.pk:
            original_type = (
                Category.objects.filter(pk=self.pk)
                .values_list("category_type", flat=True)
                .first()
            )
            if (
                original_type
                and original_type != self.category_type
                and self.has_transactions()
            ):
                raise ValidationError(
                    {
                        "category_type": (
                            "Category type cannot be changed while historical "
                            "transactions reference this category."
                        )
                    }
                )

    def __str__(self):
        return self.name


class BalanceAdjustment(models.Model):
    household = models.ForeignKey(
        "core.Household",
        on_delete=models.PROTECT,
        related_name="balance_adjustments",
    )
    account = models.ForeignKey(
        FinancialAccount,
        on_delete=models.PROTECT,
        related_name="balance_adjustments",
    )
    adjustment_date = models.DateField()
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    reason = models.CharField(max_length=500)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_balance_adjustments",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=~Q(amount=Decimal("0.00")),
                name="balance_adjustment_amount_nonzero",
            ),
            models.CheckConstraint(
                condition=~Q(reason=""),
                name="balance_adjustment_reason_required",
            ),
        ]
        indexes = [
            models.Index(
                fields=("household", "account", "adjustment_date"),
                name="bal_adj_hh_acct_date_idx",
            )
        ]
        ordering = ("-adjustment_date", "-pk")

    def clean(self):
        self.reason = (self.reason or "").strip()
        if not self.reason:
            raise ValidationError({"reason": "A reason is required."})
        if self.amount is None or self.amount == Decimal("0.00"):
            raise ValidationError({"amount": "Adjustment amount must be non-zero."})
        if (
            self.account_id
            and self.household_id
            and self.account.household_id != self.household_id
        ):
            raise ValidationError(
                {"account": "Selected account does not belong to this household."}
            )

    def save(self, *args, **kwargs):
        if self.pk is not None and not self._state.adding:
            raise ValidationError(
                "Balance adjustments are immutable; create an opposite adjustment "
                "instead."
            )
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.account.name} adjustment on {self.adjustment_date}"
