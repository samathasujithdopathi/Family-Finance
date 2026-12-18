from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone

from finance_accounts.models import FinancialAccount

from .models import Loan, LoanBalanceSnapshot, LoanInstallment, LoanPayment


class LoanForm(forms.ModelForm):
    class Meta:
        model = Loan
        fields = (
            "name",
            "lender_name",
            "loan_type",
            "original_principal",
            "current_outstanding_principal",
            "annual_interest_rate",
            "interest_rate_type",
            "start_date",
            "tenure_months",
            "emi_amount",
            "due_day",
            "next_due_date",
            "status",
            "notes",
        )
        widgets = {
            "start_date": forms.DateInput(attrs={"type": "date"}),
            "next_due_date": forms.DateInput(attrs={"type": "date"}),
            "original_principal": forms.NumberInput(
                attrs={"step": "0.01", "min": "0.01"}
            ),
            "current_outstanding_principal": forms.NumberInput(
                attrs={"step": "0.01", "min": "0.00"}
            ),
            "annual_interest_rate": forms.NumberInput(
                attrs={"step": "0.001", "min": "0.000"}
            ),
            "emi_amount": forms.NumberInput(attrs={"step": "0.01", "min": "0.00"}),
            "notes": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, household, **kwargs):
        super().__init__(*args, **kwargs)
        self.household = household
        self.instance.household = household
        if not self.instance.pk and not self.initial.get("start_date"):
            self.initial["start_date"] = timezone.localdate()


class ScheduleGenerateForm(forms.Form):
    first_due_date = forms.DateField(
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    count = forms.IntegerField(min_value=1, max_value=600)
    include_reducing_balance_estimate = forms.BooleanField(
        required=False,
        initial=False,
        label="Estimate principal/interest using monthly reducing-balance formula",
        help_text=(
            "Requires known interest rate and type. Unchecked leaves split fields "
            "blank until actual lender data is entered."
        ),
    )

    def __init__(self, *args, loan: Loan, **kwargs):
        self.loan = loan
        initial = kwargs.pop("initial", {}) or {}
        if loan.next_due_date:
            initial.setdefault("first_due_date", loan.next_due_date)
        else:
            initial.setdefault("first_due_date", timezone.localdate())
        if loan.tenure_months:
            initial.setdefault("count", loan.tenure_months)
        kwargs["initial"] = initial
        super().__init__(*args, **kwargs)


class InstallmentEditForm(forms.ModelForm):
    class Meta:
        model = LoanInstallment
        fields = (
            "due_date",
            "expected_amount",
            "principal_component",
            "interest_component",
            "status",
            "notes",
        )
        widgets = {
            "due_date": forms.DateInput(attrs={"type": "date"}),
            "expected_amount": forms.NumberInput(attrs={"step": "0.01", "min": "0.01"}),
            "principal_component": forms.NumberInput(
                attrs={"step": "0.01", "min": "0.00"}
            ),
            "interest_component": forms.NumberInput(
                attrs={"step": "0.01", "min": "0.00"}
            ),
        }


class LoanPaymentForm(forms.ModelForm):
    class Meta:
        model = LoanPayment
        fields = (
            "installment",
            "payment_date",
            "amount",
            "principal_paid",
            "interest_paid",
            "is_prepayment",
            "source_account",
            "reference",
            "notes",
        )
        widgets = {
            "payment_date": forms.DateInput(attrs={"type": "date"}),
            "amount": forms.NumberInput(attrs={"step": "0.01", "min": "0.01"}),
            "principal_paid": forms.NumberInput(attrs={"step": "0.01", "min": "0.00"}),
            "interest_paid": forms.NumberInput(attrs={"step": "0.01", "min": "0.00"}),
            "notes": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, household, loan: Loan, **kwargs):
        super().__init__(*args, **kwargs)
        self.household = household
        self.loan = loan
        self.instance.household = household
        self.instance.loan = loan
        self.fields["installment"].queryset = loan.installments.filter(
            is_superseded=False
        ).exclude(status=LoanInstallment.Status.SKIPPED)
        self.fields["installment"].required = False

        acct_filter = Q(is_active=True)
        if self.instance.pk and self.instance.source_account_id:
            acct_filter |= Q(pk=self.instance.source_account_id)
        self.fields["source_account"].queryset = FinancialAccount.objects.filter(
            household=household
        ).filter(acct_filter)
        self.fields["source_account"].required = False

        if not self.instance.pk and not self.initial.get("payment_date"):
            self.initial["payment_date"] = timezone.localdate()
        if not self.instance.pk and loan.emi_amount > Decimal("0.00"):
            self.initial.setdefault("amount", loan.emi_amount)


class LoanBalanceSnapshotForm(forms.ModelForm):
    class Meta:
        model = LoanBalanceSnapshot
        fields = ("snapshot_date", "outstanding_principal", "source_note")
        widgets = {
            "snapshot_date": forms.DateInput(attrs={"type": "date"}),
            "outstanding_principal": forms.NumberInput(
                attrs={"step": "0.01", "min": "0.00"}
            ),
        }

    def __init__(self, *args, household, loan: Loan, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.household = household
        self.instance.loan = loan
        if not self.initial.get("snapshot_date"):
            self.initial["snapshot_date"] = timezone.localdate()

    def clean_source_note(self):
        note = (self.cleaned_data.get("source_note") or "").strip()
        if not note:
            raise ValidationError("Lender reconciliation note is required.")
        return note


class EarlyRepaymentSimulatorForm(forms.Form):
    outstanding_principal = forms.DecimalField(
        max_digits=14,
        decimal_places=2,
        min_value=Decimal("0.01"),
        widget=forms.NumberInput(attrs={"step": "0.01", "min": "0.01"}),
    )
    annual_interest_rate = forms.DecimalField(
        max_digits=6,
        decimal_places=3,
        min_value=Decimal("0.000"),
        widget=forms.NumberInput(attrs={"step": "0.001", "min": "0.000"}),
    )
    monthly_emi = forms.DecimalField(
        max_digits=14,
        decimal_places=2,
        min_value=Decimal("0.01"),
        widget=forms.NumberInput(attrs={"step": "0.01", "min": "0.01"}),
    )
    lump_sum_prepayment = forms.DecimalField(
        max_digits=14,
        decimal_places=2,
        min_value=Decimal("0.00"),
        initial=Decimal("0.00"),
        required=False,
        widget=forms.NumberInput(attrs={"step": "0.01", "min": "0.00"}),
    )
    extra_monthly_payment = forms.DecimalField(
        max_digits=14,
        decimal_places=2,
        min_value=Decimal("0.00"),
        initial=Decimal("0.00"),
        required=False,
        widget=forms.NumberInput(attrs={"step": "0.01", "min": "0.00"}),
    )
