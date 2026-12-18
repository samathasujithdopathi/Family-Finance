from django import forms
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone

from core.models import HouseholdMembership
from finance_accounts.models import FinancialAccount

from .models import InvestmentAccount, InvestmentActivity, InvestmentValuation


class InvestmentAccountForm(forms.ModelForm):
    class Meta:
        model = InvestmentAccount
        fields = (
            "name",
            "asset_type",
            "provider_name",
            "account_reference",
            "owner_member",
            "is_sip",
            "sip_amount",
            "sip_day",
            "is_active",
            "notes",
        )
        widgets = {
            "sip_amount": forms.NumberInput(attrs={"step": "0.01", "min": "0.01"}),
            "notes": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, household, **kwargs):
        super().__init__(*args, **kwargs)
        self.household = household
        self.instance.household = household
        member_ids = HouseholdMembership.objects.filter(
            household=household, is_active=True
        ).values_list("user_id", flat=True)
        self.fields["owner_member"].queryset = get_user_model().objects.filter(
            pk__in=member_ids
        )
        self.fields["owner_member"].required = False

    def clean_name(self):
        name = (self.cleaned_data.get("name") or "").strip()
        if not name:
            raise ValidationError("Investment name is required.")
        dup = InvestmentAccount.objects.filter(
            household=self.household, name__iexact=name
        )
        if self.instance.pk:
            dup = dup.exclude(pk=self.instance.pk)
        if dup.exists():
            raise ValidationError(
                "An investment with this name already exists in your household."
            )
        return name


class InvestmentActivityForm(forms.ModelForm):
    class Meta:
        model = InvestmentActivity
        fields = (
            "activity_type",
            "activity_date",
            "amount",
            "units",
            "unit_price",
            "realised_gain_loss",
            "source_account",
            "reference",
            "notes",
        )
        widgets = {
            "activity_date": forms.DateInput(attrs={"type": "date"}),
            "amount": forms.NumberInput(attrs={"step": "0.01", "min": "0.01"}),
            "units": forms.NumberInput(attrs={"step": "0.0001", "min": "0.0000"}),
            "unit_price": forms.NumberInput(attrs={"step": "0.0001", "min": "0.0000"}),
            "realised_gain_loss": forms.NumberInput(attrs={"step": "0.01"}),
            "notes": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, household, investment: InvestmentAccount, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.household = household
        self.instance.investment = investment
        acct_filter = Q(is_active=True)
        if self.instance.pk and self.instance.source_account_id:
            acct_filter |= Q(pk=self.instance.source_account_id)
        self.fields["source_account"].queryset = (
            FinancialAccount.objects.filter(household=household)
            .filter(acct_filter)
            .order_by("name")
        )
        self.fields["source_account"].required = False
        if not self.initial.get("activity_date"):
            self.initial["activity_date"] = timezone.localdate()


class InvestmentValuationForm(forms.ModelForm):
    class Meta:
        model = InvestmentValuation
        fields = (
            "valuation_date",
            "market_value",
            "units",
            "unit_price",
            "source_note",
        )
        widgets = {
            "valuation_date": forms.DateInput(attrs={"type": "date"}),
            "market_value": forms.NumberInput(attrs={"step": "0.01", "min": "0.00"}),
            "units": forms.NumberInput(attrs={"step": "0.0001", "min": "0.0000"}),
            "unit_price": forms.NumberInput(attrs={"step": "0.0001", "min": "0.0000"}),
        }
        help_texts = {
            "source_note": (
                "Manually entered valuation only (no live market price feed). "
                "Note your statement/source."
            )
        }

    def __init__(self, *args, household, investment: InvestmentAccount, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.household = household
        self.instance.investment = investment
        if not self.initial.get("valuation_date"):
            self.initial["valuation_date"] = timezone.localdate()
