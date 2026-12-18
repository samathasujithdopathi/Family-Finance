from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower


class InvestmentAccount(models.Model):
    class AssetType(models.TextChoices):
        MUTUAL_FUND = "MUTUAL_FUND", "Mutual fund"
        SIP = "SIP", "SIP"
        STOCK = "STOCK", "Stock"
        ETF = "ETF", "ETF"
        FIXED_DEPOSIT = "FIXED_DEPOSIT", "Fixed deposit"
        PPF = "PPF", "PPF"
        EPF = "EPF", "EPF"
        NPS = "NPS", "NPS"
        GOLD = "GOLD", "Gold"
        OTHER = "OTHER", "Other"

    household = models.ForeignKey(
        "core.Household",
        on_delete=models.PROTECT,
        related_name="investment_accounts",
    )
    name = models.CharField(max_length=120)
    asset_type = models.CharField(max_length=20, choices=AssetType.choices)
    provider_name = models.CharField(max_length=120, blank=True)
    account_reference = models.CharField(max_length=40, blank=True)
    owner_member = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="owned_investments",
        null=True,
        blank=True,
    )
    is_sip = models.BooleanField(default=False)
    sip_amount = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True
    )
    sip_day = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(31)],
    )
    is_active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_investments",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="updated_investments",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                Lower("name"),
                "household",
                name="unique_investment_name_ci_per_hh",
            ),
            models.CheckConstraint(
                condition=~Q(name=""),
                name="investment_name_required",
            ),
            models.CheckConstraint(
                condition=Q(sip_amount__isnull=True) | Q(sip_amount__gt=0),
                name="investment_sip_amount_positive",
            ),
        ]
        ordering = ("-is_active", "name")

    def clean(self):
        self.name = (self.name or "").strip()
        self.provider_name = (self.provider_name or "").strip()
        self.account_reference = (self.account_reference or "").strip()
        self.notes = (self.notes or "").strip()
        if not self.name:
            raise ValidationError({"name": "Investment name is required."})
        if self.sip_amount is not None and self.sip_amount <= Decimal("0.00"):
            raise ValidationError({"sip_amount": "SIP amount must be positive."})

    def __str__(self):
        return self.name


class InvestmentActivity(models.Model):
    class ActivityType(models.TextChoices):
        CONTRIBUTION = "CONTRIBUTION", "Contribution"
        PURCHASE = "PURCHASE", "Purchase"
        WITHDRAWAL = "WITHDRAWAL", "Withdrawal / Sale"
        DIVIDEND_INTEREST = "DIVIDEND_INTEREST", "Dividend / Interest"
        FEE = "FEE", "Fee / Charge"

    OUTFLOW_TYPES = frozenset(
        {ActivityType.CONTRIBUTION, ActivityType.PURCHASE, ActivityType.FEE}
    )
    INFLOW_TYPES = frozenset({ActivityType.WITHDRAWAL, ActivityType.DIVIDEND_INTEREST})
    CONTRIBUTION_TYPES = frozenset({ActivityType.CONTRIBUTION, ActivityType.PURCHASE})

    household = models.ForeignKey(
        "core.Household",
        on_delete=models.PROTECT,
        related_name="investment_activities",
    )
    investment = models.ForeignKey(
        InvestmentAccount,
        on_delete=models.PROTECT,
        related_name="activities",
    )
    activity_type = models.CharField(max_length=20, choices=ActivityType.choices)
    activity_date = models.DateField()
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    units = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)
    unit_price = models.DecimalField(
        max_digits=14, decimal_places=4, null=True, blank=True
    )
    realised_gain_loss = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True
    )
    source_account = models.ForeignKey(
        "finance_accounts.FinancialAccount",
        on_delete=models.PROTECT,
        related_name="investment_activities",
        null=True,
        blank=True,
    )
    reference = models.CharField(max_length=120, blank=True)
    notes = models.TextField(blank=True)
    is_void = models.BooleanField(default=False)
    void_reason = models.CharField(max_length=500, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_investment_activities",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="updated_investment_activities",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0),
                name="investment_activity_amount_positive",
            )
        ]
        indexes = [
            models.Index(
                fields=("household", "is_void", "activity_date"),
                name="inv_act_hh_void_date_idx",
            )
        ]
        ordering = ("-activity_date", "-pk")

    def clean(self):
        self.reference = (self.reference or "").strip()
        self.notes = (self.notes or "").strip()
        self.void_reason = (self.void_reason or "").strip()
        if self.amount is None or self.amount <= Decimal("0.00"):
            raise ValidationError({"amount": "Activity amount must be positive."})
        if (
            self.investment_id
            and self.household_id
            and self.investment.household_id != self.household_id
        ):
            raise ValidationError(
                {"investment": "Investment does not belong to this household."}
            )
        if (
            self.source_account_id
            and self.household_id
            and self.source_account.household_id != self.household_id
        ):
            raise ValidationError(
                {"source_account": "Account does not belong to this household."}
            )
        if self.units is not None and self.units < Decimal("0.0000"):
            raise ValidationError({"units": "Units cannot be negative."})
        if self.unit_price is not None and self.unit_price < Decimal("0.0000"):
            raise ValidationError({"unit_price": "Unit price cannot be negative."})
        if self.is_void and not self.void_reason:
            raise ValidationError({"void_reason": "A void reason is required."})

    def __str__(self):
        return (
            f"{self.investment.name} {self.get_activity_type_display()} ₹{self.amount}"
        )


class InvestmentValuation(models.Model):
    household = models.ForeignKey(
        "core.Household",
        on_delete=models.PROTECT,
        related_name="investment_valuations",
    )
    investment = models.ForeignKey(
        InvestmentAccount,
        on_delete=models.PROTECT,
        related_name="valuations",
    )
    valuation_date = models.DateField()
    market_value = models.DecimalField(max_digits=14, decimal_places=2)
    units = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)
    unit_price = models.DecimalField(
        max_digits=14, decimal_places=4, null=True, blank=True
    )
    source_note = models.CharField(max_length=250)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_investment_valuations",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(market_value__gte=0),
                name="investment_valuation_nonnegative",
            ),
            models.CheckConstraint(
                condition=~Q(source_note=""),
                name="investment_valuation_note_required",
            ),
        ]
        indexes = [
            models.Index(
                fields=("household", "investment", "valuation_date"),
                name="inv_val_hh_inv_date_idx",
            )
        ]
        ordering = ("-valuation_date", "-pk")

    def clean(self):
        self.source_note = (self.source_note or "").strip()
        if not self.source_note:
            raise ValidationError(
                {"source_note": "Manual valuation source note is required."}
            )
        if self.market_value is None or self.market_value < Decimal("0.00"):
            raise ValidationError({"market_value": "Valuation cannot be negative."})
        if (
            self.investment_id
            and self.household_id
            and self.investment.household_id != self.household_id
        ):
            raise ValidationError(
                {"investment": "Investment does not belong to this household."}
            )

    def __str__(self):
        return (
            f"{self.investment.name} manual valuation ₹{self.market_value} "
            f"({self.valuation_date})"
        )
