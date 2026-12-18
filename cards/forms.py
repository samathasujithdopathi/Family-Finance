from django import forms
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db.models import Q
from django.utils import timezone

from finance_accounts.models import FinancialAccount

from .models import CardPayment, CardStatement, CreditCard


class CreditCardForm(forms.ModelForm):
    last_four = forms.CharField(
        max_length=4,
        validators=[
            RegexValidator(r"^\d{4}$", "Enter exactly the last four digits only.")
        ],
        help_text=(
            "Last four digits only. Never enter full card numbers, CVVs, or PINs."
        ),
    )

    class Meta:
        model = CreditCard
        fields = (
            "nickname",
            "issuer",
            "last_four",
            "statement_day",
            "due_day",
            "credit_limit",
            "status",
            "notes",
        )
        widgets = {
            "credit_limit": forms.NumberInput(attrs={"step": "0.01", "min": "0.00"}),
            "notes": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, household, **kwargs):
        super().__init__(*args, **kwargs)
        self.household = household
        self.instance.household = household

    def clean_nickname(self):
        nickname = (self.cleaned_data.get("nickname") or "").strip()
        if not nickname:
            raise ValidationError("Card nickname is required.")
        dup = CreditCard.objects.filter(
            household=self.household, nickname__iexact=nickname
        )
        if self.instance.pk:
            dup = dup.exclude(pk=self.instance.pk)
        if dup.exists():
            raise ValidationError(
                "A credit card with this nickname already exists in your household."
            )
        return nickname


class CardStatementForm(forms.ModelForm):
    class Meta:
        model = CardStatement
        fields = (
            "billing_period_start",
            "billing_period_end",
            "generation_date",
            "due_date",
            "total_amount_due",
            "minimum_amount_due",
            "is_itemised",
            "reference",
            "notes",
        )
        widgets = {
            "billing_period_start": forms.DateInput(attrs={"type": "date"}),
            "billing_period_end": forms.DateInput(attrs={"type": "date"}),
            "generation_date": forms.DateInput(attrs={"type": "date"}),
            "due_date": forms.DateInput(attrs={"type": "date"}),
            "total_amount_due": forms.NumberInput(
                attrs={"step": "0.01", "min": "0.00"}
            ),
            "minimum_amount_due": forms.NumberInput(
                attrs={"step": "0.01", "min": "0.00"}
            ),
            "notes": forms.Textarea(attrs={"rows": 2}),
        }
        help_texts = {
            "is_itemised": (
                "Uncheck if only the statement total is known (marked 'not itemised' "
                "without inventing category spend)."
            )
        }

    def __init__(self, *args, household, card: CreditCard, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.household = household
        self.instance.card = card


class CardPaymentForm(forms.ModelForm):
    class Meta:
        model = CardPayment
        fields = (
            "statement",
            "payment_date",
            "amount",
            "source_account",
            "reference",
            "notes",
        )
        widgets = {
            "payment_date": forms.DateInput(attrs={"type": "date"}),
            "amount": forms.NumberInput(attrs={"step": "0.01", "min": "0.01"}),
            "notes": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, household, card: CreditCard, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.household = household
        self.instance.card = card
        self.fields["statement"].queryset = card.statements.order_by("-due_date")
        self.fields["statement"].required = False
        acct_filter = Q(is_active=True)
        if self.instance.pk and self.instance.source_account_id:
            acct_filter |= Q(pk=self.instance.source_account_id)
        self.fields["source_account"].queryset = (
            FinancialAccount.objects.filter(household=household)
            .filter(acct_filter)
            .order_by("name")
        )
        if not self.initial.get("payment_date"):
            self.initial["payment_date"] = timezone.localdate()


class CardCsvImportForm(forms.Form):
    csv_file = forms.FileField(
        required=False,
        help_text=(
            "Upload CSV (max 1 MB): date, amount, category, merchant, description."
        ),
    )
    csv_text = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 6}),
        help_text="Or paste CSV content directly.",
    )
    statement = forms.ModelChoiceField(
        queryset=CardStatement.objects.none(),
        required=False,
        help_text="Optional statement to link imported purchases to.",
    )
    allow_duplicates = forms.BooleanField(
        required=False,
        label="Confirm import of flagged potential duplicates",
    )

    def __init__(self, *args, card: CreditCard, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["statement"].queryset = card.statements.order_by("-due_date")

    def clean(self):
        cleaned = super().clean()
        uploaded = cleaned.get("csv_file")
        pasted = (cleaned.get("csv_text") or "").strip()
        if uploaded is not None:
            if uploaded.size > 1024 * 1024:
                raise ValidationError("CSV upload must not exceed 1 MB.")
            if not uploaded.name.lower().endswith(".csv"):
                raise ValidationError("Upload a .csv file.")
            try:
                text = uploaded.read().decode("utf-8-sig")
            except UnicodeDecodeError:
                raise ValidationError("CSV file must be valid UTF-8 text.")
            cleaned["resolved_csv_text"] = text
        elif pasted:
            cleaned["resolved_csv_text"] = pasted
        else:
            raise ValidationError("Provide a CSV file or paste CSV rows.")
        return cleaned
