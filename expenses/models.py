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
    credit_card = models.ForeignKey(
        "cards.CreditCard",
        on_delete=models.PROTECT,
        related_name="expenses",
        null=True,
        blank=True,
    )
    card_statement = models.ForeignKey(
        "cards.CardStatement",
        on_delete=models.PROTECT,
        related_name="expenses",
        null=True,
        blank=True,
    )
    import_fingerprint = models.CharField(max_length=64, blank=True, db_index=True)
    description = models.CharField(max_length=200, blank=True)
    merchant = models.CharField(max_length=200, blank=True)
    receipt_reference = models.CharField(max_length=200, blank=True)
    receipt_file_path = models.CharField(max_length=255, blank=True)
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
        if self.payment_method != self.PaymentMethod.CREDIT_CARD and (
            self.credit_card_id or self.card_statement_id
        ):
            raise ValidationError(
                {
                    "credit_card": (
                        "Credit card or statement can only be linked when payment "
                        "method is Credit card."
                    )
                }
            )
        if (
            self.credit_card_id
            and self.household_id
            and self.credit_card.household_id != self.household_id
        ):
            raise ValidationError(
                {"credit_card": "Credit card does not belong to this household."}
            )
        if self.card_statement_id:
            if (
                self.household_id
                and self.card_statement.household_id != self.household_id
            ):
                raise ValidationError(
                    {
                        "card_statement": (
                            "Card statement does not belong to this household."
                        )
                    }
                )
            if (
                self.credit_card_id
                and self.card_statement.card_id != self.credit_card_id
            ):
                raise ValidationError(
                    {
                        "card_statement": (
                            "Statement does not belong to the selected credit card."
                        )
                    }
                )
        if self.is_void and not self.void_reason:
            raise ValidationError({"void_reason": "A void reason is required."})

    def __str__(self):
        return f"{self.amount} expense"


class MonthlyBudget(models.Model):
    household = models.ForeignKey(
        "core.Household",
        on_delete=models.PROTECT,
        related_name="monthly_budgets",
    )
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    total_limit = models.DecimalField(max_digits=14, decimal_places=2)
    alert_threshold_percent = models.PositiveSmallIntegerField(default=80)
    carry_forward_enabled = models.BooleanField(default=False)
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_monthly_budgets",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="updated_monthly_budgets",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("household", "year", "month"),
                name="unique_monthly_budget_per_household",
            ),
            models.CheckConstraint(
                condition=Q(year__gte=1900, year__lte=2200),
                name="budget_year_valid",
            ),
            models.CheckConstraint(
                condition=Q(month__gte=1, month__lte=12),
                name="budget_month_valid",
            ),
            models.CheckConstraint(
                condition=Q(total_limit__gte=0),
                name="budget_total_limit_nonnegative",
            ),
            models.CheckConstraint(
                condition=Q(
                    alert_threshold_percent__gte=1,
                    alert_threshold_percent__lte=100,
                ),
                name="budget_alert_pct_valid",
            ),
        ]
        ordering = ("-year", "-month")

    def clean(self):
        self.notes = (self.notes or "").strip()
        if not (1900 <= self.year <= 2200):
            raise ValidationError({"year": "Enter a valid year."})
        if not (1 <= self.month <= 12):
            raise ValidationError({"month": "Month must be between 1 and 12."})
        if self.total_limit is None or self.total_limit < Decimal("0.00"):
            raise ValidationError({"total_limit": "Total budget cannot be negative."})
        if not (1 <= self.alert_threshold_percent <= 100):
            raise ValidationError(
                {"alert_threshold_percent": "Alert threshold must be 1–100%."}
            )

    @property
    def month_label(self) -> str:
        return f"{self.year:04d}-{self.month:02d}"

    def __str__(self):
        return f"{self.household_id} budget {self.month_label}"


class BudgetCategoryLimit(models.Model):
    household = models.ForeignKey(
        "core.Household",
        on_delete=models.PROTECT,
        related_name="budget_category_limits",
    )
    budget = models.ForeignKey(
        MonthlyBudget,
        on_delete=models.PROTECT,
        related_name="category_limits",
    )
    category = models.ForeignKey(
        "finance_accounts.Category",
        on_delete=models.PROTECT,
        related_name="budget_limits",
    )
    limit_amount = models.DecimalField(max_digits=14, decimal_places=2)
    carry_forward_enabled = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("budget", "category"),
                name="unique_category_limit_per_budget",
            ),
            models.CheckConstraint(
                condition=Q(limit_amount__gte=0),
                name="category_limit_nonnegative",
            ),
        ]
        ordering = ("category__name",)

    def clean(self):
        if self.limit_amount is None or self.limit_amount < Decimal("0.00"):
            raise ValidationError({"limit_amount": "Limit cannot be negative."})
        if self.category_id and self.household_id:
            if self.category.household_id != self.household_id:
                raise ValidationError(
                    {"category": "Category does not belong to this household."}
                )
            if self.category.category_type != "EXPENSE":
                raise ValidationError({"category": "Select an expense category."})
        if (
            self.budget_id
            and self.household_id
            and self.budget.household_id != self.household_id
        ):
            raise ValidationError(
                {"budget": "Budget does not belong to this household."}
            )

    def __str__(self):
        return f"{self.category.name}: {self.limit_amount}"
