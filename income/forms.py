from django import forms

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
        )

    def __init__(self, *args, membership, **kwargs):
        super().__init__(*args, **kwargs)
        household = membership.household
        self.fields["category"].queryset = household.categories.filter(
            category_type="INCOME",
            is_active=True,
        )
        self.fields["account"].queryset = household.financial_accounts.filter(
            is_active=True
        )

    def clean_category(self):
        category = self.cleaned_data["category"]
        if category.category_type != "INCOME":
            raise forms.ValidationError("Select an income category.")
        return category
