from django import forms
from django.core.exceptions import ValidationError


class HouseholdCsvImportForm(forms.Form):
    DATASET_CHOICES = (
        ("expenses", "Expenses CSV"),
        ("income", "Income CSV"),
    )

    dataset = forms.ChoiceField(choices=DATASET_CHOICES)
    csv_file = forms.FileField(
        required=False,
        help_text=(
            "Max 1 MB UTF-8 CSV. Expenses columns: date, amount, category, "
            "payment_method, account, merchant, description. Income columns: "
            "date, amount, category, account, received_from, description."
        ),
    )
    csv_text = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 6}),
        help_text="Or paste CSV rows directly.",
    )
    allow_duplicates = forms.BooleanField(
        required=False,
        label="Confirm import of flagged potential duplicates",
    )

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
