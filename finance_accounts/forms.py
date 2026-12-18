from django import forms
from django.core.validators import RegexValidator

from .models import Category, FinancialAccount


class FinancialAccountForm(forms.ModelForm):
    masked_reference = forms.CharField(
        required=False,
        max_length=4,
        validators=[RegexValidator(r"^\d{0,4}$", "Use the last four digits only.")],
    )

    class Meta:
        model = FinancialAccount
        fields = (
            "name",
            "account_type",
            "institution_name",
            "masked_reference",
            "opening_balance",
            "opening_balance_date",
            "is_active",
        )


class CategoryForm(forms.ModelForm):
    class Meta:
        model = Category
        fields = ("name", "category_type", "is_active")
