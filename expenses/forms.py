from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone

from finance_accounts.models import Category, FinancialAccount

from .models import ExpenseEntry


class ExpenseEntryForm(forms.ModelForm):
    class Meta:
        model = ExpenseEntry
        fields = (
            "transaction_date",
            "settlement_date",
            "amount",
            "category",
            "payment_method",
            "account",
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
        return cleaned_data
