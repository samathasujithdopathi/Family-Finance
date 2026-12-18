from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone

from cards.models import CardStatement, CreditCard
from core.uploads import validate_receipt_upload
from finance_accounts.models import Category, FinancialAccount

from .models import ExpenseEntry, MonthlyBudget


class ExpenseEntryForm(forms.ModelForm):
    receipt_upload = forms.FileField(
        required=False,
        help_text=(
            "Optional private receipt (PDF, PNG, JPG, max 2 MB). "
            "Stored outside public static paths."
        ),
    )

    class Meta:
        model = ExpenseEntry
        fields = (
            "transaction_date",
            "settlement_date",
            "amount",
            "category",
            "payment_method",
            "account",
            "credit_card",
            "card_statement",
            "description",
            "merchant",
            "receipt_reference",
            "notes",
            "is_recurring_label",
        )
        widgets = {
            "transaction_date": forms.DateInput(attrs={"type": "date"}),
            "settlement_date": forms.DateInput(attrs={"type": "date"}),
            "amount": forms.NumberInput(attrs={"step": "0.01", "min": "0.01"}),
            "notes": forms.Textarea(attrs={"rows": 2}),
        }
        help_texts = {
            "account": (
                "Required for Cash, Bank transfer, and Debit card expenses. "
                "Leave blank for Credit card purchases (bank cash is only reduced "
                "when the card statement is paid)."
            ),
            "is_recurring_label": (
                "Marks this entry as a recurring expense label for reference; "
                "no future payments are auto-created."
            ),
        }

    def __init__(self, *args, membership, **kwargs):
        super().__init__(*args, **kwargs)
        household = membership.household
        self.household = household
        self.instance.household = household

        category_filter = Q(category_type=Category.CategoryType.EXPENSE, is_active=True)
        if self.instance.pk and self.instance.category_id:
            category_filter |= Q(pk=self.instance.category_id)
        self.fields["category"].queryset = household.categories.filter(
            category_filter
        ).order_by("-is_active", "name")

        account_filter = Q(is_active=True)
        if self.instance.pk and self.instance.account_id:
            account_filter |= Q(pk=self.instance.account_id)
        self.fields["account"].queryset = (
            FinancialAccount.objects.filter(household=household)
            .filter(account_filter)
            .order_by("-is_active", "name")
        )
        self.fields["account"].required = False

        card_filter = Q(status=CreditCard.Status.ACTIVE)
        if self.instance.pk and self.instance.credit_card_id:
            card_filter |= Q(pk=self.instance.credit_card_id)
        self.fields["credit_card"].queryset = (
            CreditCard.objects.filter(household=household)
            .filter(card_filter)
            .order_by("nickname")
        )
        self.fields["credit_card"].required = False

        self.fields["card_statement"].queryset = (
            CardStatement.objects.filter(household=household)
            .select_related("card")
            .order_by("-due_date")
        )
        self.fields["card_statement"].required = False

        if not self.instance.pk and not self.initial.get("transaction_date"):
            self.initial["transaction_date"] = timezone.localdate()

    def clean_amount(self):
        amount = self.cleaned_data.get("amount")
        if amount is None or amount <= Decimal("0.00"):
            raise ValidationError("Expense amount must be greater than zero.")
        return amount

    def clean_category(self):
        category = self.cleaned_data.get("category")
        if category is None:
            return category
        if category.household_id != self.household.id:
            raise ValidationError(
                "Selected category does not belong to your household."
            )
        if category.category_type != Category.CategoryType.EXPENSE:
            raise ValidationError("Select an expense category.")
        return category

    def clean_account(self):
        account = self.cleaned_data.get("account")
        if account is not None and account.household_id != self.household.id:
            raise ValidationError("Selected account does not belong to your household.")
        return account

    def clean_receipt_upload(self):
        uploaded = self.cleaned_data.get("receipt_upload")
        if uploaded is not None:
            validate_receipt_upload(uploaded)
        return uploaded

    def clean(self):
        cleaned_data = super().clean()
        payment_method = cleaned_data.get("payment_method")
        account = cleaned_data.get("account")
        if payment_method == ExpenseEntry.PaymentMethod.CREDIT_CARD and account:
            self.add_error(
                "account",
                "Credit-card purchases must not link to a cash or bank account; "
                "bank cash is reduced only when paying the card bill.",
            )
        elif (
            payment_method in ExpenseEntry.CASH_ACCOUNT_REQUIRED_METHODS
            and account is None
        ):
            self.add_error(
                "account",
                "Select the paying cash or bank account for this payment method.",
            )
        credit_card = cleaned_data.get("credit_card")
        card_statement = cleaned_data.get("card_statement")
        if payment_method != ExpenseEntry.PaymentMethod.CREDIT_CARD and (
            credit_card is not None or card_statement is not None
        ):
            self.add_error(
                "credit_card",
                "Credit card and statement apply only to Credit card expenses.",
            )
        if (
            credit_card is not None
            and card_statement is not None
            and card_statement.card_id != credit_card.pk
        ):
            self.add_error(
                "card_statement",
                "Selected statement does not belong to the selected credit card.",
            )
        return cleaned_data


class MonthlyBudgetForm(forms.Form):
    total_limit = forms.DecimalField(
        max_digits=14,
        decimal_places=2,
        min_value=Decimal("0.00"),
        widget=forms.NumberInput(attrs={"step": "0.01", "min": "0.00"}),
        label="Monthly total budget (₹)",
    )
    alert_threshold_percent = forms.IntegerField(
        min_value=1,
        max_value=100,
        initial=80,
        label="Approaching alert threshold (%)",
    )
    carry_forward_enabled = forms.BooleanField(
        required=False,
        initial=False,
        label="Explicitly carry forward unspent prior-month budget",
        help_text=(
            "Disabled by default. When enabled, unspent remainder from the prior "
            "month is added without changing prior months."
        ),
    )
    notes = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, household, budget: MonthlyBudget | None = None, **kwargs):
        self.household = household
        self.budget = budget
        initial = kwargs.pop("initial", {}) or {}
        existing_limits = {}
        if budget is not None:
            initial.setdefault("total_limit", budget.total_limit)
            initial.setdefault(
                "alert_threshold_percent", budget.alert_threshold_percent
            )
            initial.setdefault("carry_forward_enabled", budget.carry_forward_enabled)
            initial.setdefault("notes", budget.notes)
            existing_limits = {
                lim.category_id: lim for lim in budget.category_limits.all()
            }
        kwargs["initial"] = initial
        super().__init__(*args, **kwargs)

        cat_filter = Q(category_type=Category.CategoryType.EXPENSE, is_active=True)
        if existing_limits:
            cat_filter |= Q(pk__in=existing_limits.keys())
        self.expense_categories = list(
            household.categories.filter(cat_filter).order_by("-is_active", "name")
        )
        for cat in self.expense_categories:
            existing = existing_limits.get(cat.pk)
            limit_key = f"cat_limit_{cat.pk}"
            cf_key = f"cat_cf_{cat.pk}"
            self.fields[limit_key] = forms.DecimalField(
                required=False,
                max_digits=14,
                decimal_places=2,
                min_value=Decimal("0.00"),
                initial=existing.limit_amount if existing else None,
                label=cat.name,
                widget=forms.NumberInput(attrs={"step": "0.01", "min": "0.00"}),
            )
            self.fields[cf_key] = forms.BooleanField(
                required=False,
                initial=existing.carry_forward_enabled if existing else False,
                label=f"Carry forward {cat.name}",
            )

    def category_field_rows(self):
        return [
            {
                "category": cat,
                "limit_field": self[f"cat_limit_{cat.pk}"],
                "cf_field": self[f"cat_cf_{cat.pk}"],
            }
            for cat in self.expense_categories
        ]

    def get_category_limits_payload(self) -> dict[int, tuple[Decimal, bool]]:
        payload: dict[int, tuple[Decimal, bool]] = {}
        for cat in self.expense_categories:
            limit_val = self.cleaned_data.get(f"cat_limit_{cat.pk}")
            cf_val = bool(self.cleaned_data.get(f"cat_cf_{cat.pk}"))
            if limit_val is not None:
                payload[cat.pk] = (limit_val, cf_val)
        return payload
