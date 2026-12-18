from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone

from finance_accounts.models import Category, FinancialAccount

from .models import IncomeEntry


class IncomeEntryForm(forms.ModelForm):
    class Meta:
        model = IncomeEntry
        fields = (
            "transaction_date",
            "amount",
            "category",
            "account",
            "description",
            "received_from",
            "notes",
        )
        widgets = {
            "transaction_date": forms.DateInput(attrs={"type": "date"}),
            "amount": forms.NumberInput(attrs={"step": "0.01", "min": "0.01"}),
            "notes": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, membership, **kwargs):
        super().__init__(*args, **kwargs)
        household = membership.household
        self.household = household
        self.instance.household = household

        category_filter = Q(category_type=Category.CategoryType.INCOME, is_active=True)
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

        if not self.instance.pk and not self.initial.get("transaction_date"):
            self.initial["transaction_date"] = timezone.localdate()

    def clean_amount(self):
        amount = self.cleaned_data.get("amount")
        if amount is None or amount <= Decimal("0.00"):
            raise ValidationError("Income amount must be greater than zero.")
        return amount

    def clean_category(self):
        category = self.cleaned_data.get("category")
        if category is None:
            return category
        if category.household_id != self.household.id:
            raise ValidationError(
                "Selected category does not belong to your household."
            )
        if category.category_type != Category.CategoryType.INCOME:
            raise ValidationError("Select an income category.")
        return category

    def clean_account(self):
        account = self.cleaned_data.get("account")
        if account is None:
            return account
        if account.household_id != self.household.id:
            raise ValidationError("Selected account does not belong to your household.")
        return account
