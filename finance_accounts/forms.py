from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.utils import timezone

from .models import BalanceAdjustment, Category, FinancialAccount


class FinancialAccountForm(forms.ModelForm):
    masked_reference = forms.CharField(
        required=False,
        max_length=4,
        validators=[RegexValidator(r"^\d{0,4}$", "Use the last four digits only.")],
        help_text=(
            "Optional last four digits only. Never enter full account or card numbers."
        ),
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
        widgets = {
            "opening_balance": forms.NumberInput(attrs={"step": "0.01"}),
            "opening_balance_date": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args, household, **kwargs):
        super().__init__(*args, **kwargs)
        self.household = household
        self.instance.household = household
        if not self.instance.pk and not self.initial.get("opening_balance_date"):
            self.initial["opening_balance_date"] = timezone.localdate()

    def clean_name(self):
        name = (self.cleaned_data.get("name") or "").strip()
        if not name:
            raise ValidationError("Account name is required.")
        duplicate = FinancialAccount.objects.filter(
            household=self.household,
            name__iexact=name,
        )
        if self.instance.pk:
            duplicate = duplicate.exclude(pk=self.instance.pk)
        if duplicate.exists():
            raise ValidationError(
                "An account with this name already exists in your household."
            )
        return name

    def clean_institution_name(self):
        return (self.cleaned_data.get("institution_name") or "").strip()

    def clean_masked_reference(self):
        return (self.cleaned_data.get("masked_reference") or "").strip()


class CategoryForm(forms.ModelForm):
    class Meta:
        model = Category
        fields = ("name", "category_type", "is_active")

    def __init__(self, *args, household, **kwargs):
        super().__init__(*args, **kwargs)
        self.household = household
        self.instance.household = household
        self._original_category_type = (
            Category.objects.filter(pk=self.instance.pk)
            .values_list("category_type", flat=True)
            .first()
            if self.instance.pk
            else None
        )

    def clean_name(self):
        name = (self.cleaned_data.get("name") or "").strip()
        if not name:
            raise ValidationError("Category name is required.")
        return name

    def clean_category_type(self):
        category_type = self.cleaned_data.get("category_type")
        if (
            self.instance.pk
            and self._original_category_type
            and category_type != self._original_category_type
            and self.instance.has_transactions()
        ):
            raise ValidationError(
                "Category type cannot be changed while historical transactions "
                "reference this category."
            )
        return category_type

    def clean(self):
        cleaned_data = super().clean()
        name = cleaned_data.get("name")
        category_type = cleaned_data.get("category_type")
        if name and category_type:
            duplicate = Category.objects.filter(
                household=self.household,
                category_type=category_type,
                name__iexact=name,
            )
            if self.instance.pk:
                duplicate = duplicate.exclude(pk=self.instance.pk)
            if duplicate.exists():
                self.add_error(
                    "name",
                    "A category with this name and type already exists in your "
                    "household.",
                )
        return cleaned_data


class BalanceAdjustmentForm(forms.ModelForm):
    class Meta:
        model = BalanceAdjustment
        fields = ("account", "adjustment_date", "amount", "reason")
        widgets = {
            "adjustment_date": forms.DateInput(attrs={"type": "date"}),
            "amount": forms.NumberInput(attrs={"step": "0.01"}),
            "reason": forms.Textarea(attrs={"rows": 2}),
        }
        help_texts = {
            "amount": (
                "Positive increases tracked balance; negative decreases it. "
                "Zero is not allowed."
            ),
            "reason": (
                "Required explanation. Adjustments are immutable; use an opposite "
                "adjustment to correct an error."
            ),
        }

    def __init__(self, *args, household, **kwargs):
        super().__init__(*args, **kwargs)
        self.household = household
        self.instance.household = household
        self.fields["account"].queryset = FinancialAccount.objects.filter(
            household=household,
            is_active=True,
        ).order_by("name")
        if not self.instance.pk and not self.initial.get("adjustment_date"):
            self.initial["adjustment_date"] = timezone.localdate()

    def clean_account(self):
        account = self.cleaned_data.get("account")
        if account is None:
            return account
        if account.household_id != self.household.id:
            raise ValidationError("Selected account does not belong to your household.")
        if not account.is_active:
            raise ValidationError(
                "Deactivated accounts cannot accept new balance adjustments."
            )
        return account

    def clean_amount(self):
        amount = self.cleaned_data.get("amount")
        if amount is None or amount == Decimal("0.00"):
            raise ValidationError("Adjustment amount must be non-zero.")
        return amount

    def clean_reason(self):
        reason = (self.cleaned_data.get("reason") or "").strip()
        if not reason:
            raise ValidationError("A reason is required for a balance adjustment.")
        return reason
