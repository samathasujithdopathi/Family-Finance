from django import forms

from .models import ExpenseEntry


class ExpenseEntryForm(forms.ModelForm):
    class Meta:
        model = ExpenseEntry
        fields = (
            "transaction_date",
            "amount",
            "category",
            "account",
            "payment_method",
            "description",
            "merchant",
        )

    def __init__(self, *args, membership, **kwargs):
        super().__init__(*args, **kwargs)
        household = membership.household
        self.fields["category"].queryset = household.categories.filter(
            category_type="EXPENSE",
            is_active=True,
        )
        self.fields["account"].queryset = household.financial_accounts.filter(
            is_active=True
        )
        self.fields["account"].required = False

    def clean_category(self):
        category = self.cleaned_data["category"]
        if category.category_type != "EXPENSE":
            raise forms.ValidationError("Select an expense category.")
        return category
