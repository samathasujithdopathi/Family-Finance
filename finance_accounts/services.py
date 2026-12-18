from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from django.apps import apps
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F, Sum

from core.dates import month_bounds
from core.models import AuditEvent
from expenses.models import ExpenseEntry
from income.models import IncomeEntry

from .models import BalanceAdjustment, Category, FinancialAccount

ZERO_INR = Decimal("0.00")
INR_QUANTUM = Decimal("0.01")

DEFAULT_CATEGORIES = {
    Category.CategoryType.INCOME: (
        "Salary",
        "Business Income",
        "Rental Income",
        "Interest Income",
        "Other Income",
    ),
    Category.CategoryType.EXPENSE: (
        "Groceries",
        "Rent",
        "Electricity",
        "Utilities",
        "Transportation",
        "Shopping",
        "Medical",
        "Education",
        "Travel",
        "Entertainment",
        "Other Expenses",
    ),
}


@dataclass(frozen=True)
class AccountBalanceSummary:
    """Tracked account balance breakdown using Decimal arithmetic only."""

    account: FinancialAccount
    opening_balance: Decimal
    income_total: Decimal
    cash_bank_expense_total: Decimal
    adjustment_total: Decimal
    tracked_balance: Decimal
    other_inflow_total: Decimal = ZERO_INR
    other_outflow_total: Decimal = ZERO_INR


@dataclass(frozen=True)
class HouseholdCashSummary:
    """Tracked available cash summary across a household's accounts."""

    account_summaries: tuple[AccountBalanceSummary, ...]
    active_tracked_cash: Decimal


def quantize_inr(amount: Decimal) -> Decimal:
    """Round a Decimal monetary value to two decimal places using ROUND_HALF_UP."""
    return Decimal(amount).quantize(INR_QUANTUM, rounding=ROUND_HALF_UP)


@transaction.atomic
def ensure_default_categories(household, *, actor=None) -> list[Category]:
    """Idempotently seed default income and expense categories for a household."""
    created: list[Category] = []
    for category_type, names in DEFAULT_CATEGORIES.items():
        for name in names:
            exists = Category.objects.filter(
                household=household,
                category_type=category_type,
                name__iexact=name,
            ).exists()
            if not exists:
                created.append(
                    Category.objects.create(
                        household=household,
                        category_type=category_type,
                        name=name,
                        created_by=actor,
                        updated_by=actor,
                    )
                )
    if created:
        AuditEvent.objects.create(
            household=household,
            actor=actor,
            action="category.seed_defaults",
            model_label="finance_accounts.Category",
            metadata={"created_count": len(created)},
        )
    return created


@transaction.atomic
def save_financial_account(
    *, household, actor, form, instance: FinancialAccount | None = None
) -> FinancialAccount:
    """Create or update a household financial account and record an AuditEvent."""
    is_new = instance is None
    account = form.save(commit=False)
    account.household = household
    if is_new:
        account.created_by = actor
    account.updated_by = actor
    account.full_clean()
    account.save()

    AuditEvent.objects.create(
        household=household,
        actor=actor,
        action="financial_account.create" if is_new else "financial_account.update",
        model_label="finance_accounts.FinancialAccount",
        object_id=str(account.pk),
        metadata={
            "account_type": account.account_type,
            "is_active": account.is_active,
            "changed_fields": list(form.changed_data) if not is_new else [],
        },
    )
    return account


@transaction.atomic
def deactivate_financial_account(
    *, household, actor, account: FinancialAccount
) -> FinancialAccount:
    """Deactivate an account instead of deleting historical records."""
    if account.household_id != household.id:
        raise ValidationError("Account does not belong to this household.")
    if not account.is_active:
        return account
    account.is_active = False
    account.updated_by = actor
    account.save(update_fields=["is_active", "updated_by", "updated_at"])
    AuditEvent.objects.create(
        household=household,
        actor=actor,
        action="financial_account.deactivate",
        model_label="finance_accounts.FinancialAccount",
        object_id=str(account.pk),
        metadata={"is_active": False},
    )
    return account


@transaction.atomic
def save_category(
    *, household, actor, form, instance: Category | None = None
) -> Category:
    """Create or update a household category and record an AuditEvent."""
    is_new = instance is None
    category = form.save(commit=False)
    category.household = household
    if is_new:
        category.created_by = actor
    category.updated_by = actor
    category.full_clean()
    category.save()

    AuditEvent.objects.create(
        household=household,
        actor=actor,
        action="category.create" if is_new else "category.update",
        model_label="finance_accounts.Category",
        object_id=str(category.pk),
        metadata={
            "category_type": category.category_type,
            "is_active": category.is_active,
            "changed_fields": list(form.changed_data) if not is_new else [],
        },
    )
    return category


@transaction.atomic
def deactivate_category(*, household, actor, category: Category) -> Category:
    """Deactivate a category instead of deleting referenced records."""
    if category.household_id != household.id:
        raise ValidationError("Category does not belong to this household.")
    if not category.is_active:
        return category
    category.is_active = False
    category.updated_by = actor
    category.save(update_fields=["is_active", "updated_by", "updated_at"])
    AuditEvent.objects.create(
        household=household,
        actor=actor,
        action="category.deactivate",
        model_label="finance_accounts.Category",
        object_id=str(category.pk),
        metadata={"category_type": category.category_type, "is_active": False},
    )
    return category


@transaction.atomic
def record_balance_adjustment(
    *,
    household,
    actor,
    account: FinancialAccount,
    adjustment_date: date,
    amount: Decimal,
    reason: str,
) -> BalanceAdjustment:
    """Record an immutable signed balance adjustment with an AuditEvent."""
    if account.household_id != household.id:
        raise ValidationError("Account does not belong to this household.")
    adjustment = BalanceAdjustment(
        household=household,
        account=account,
        adjustment_date=adjustment_date,
        amount=quantize_inr(amount),
        reason=reason,
        created_by=actor,
    )
    adjustment.save()

    AuditEvent.objects.create(
        household=household,
        actor=actor,
        action="balance_adjustment.create",
        model_label="finance_accounts.BalanceAdjustment",
        object_id=str(adjustment.pk),
        metadata={
            "account_id": account.pk,
            "adjustment_date": adjustment.adjustment_date.isoformat(),
        },
    )
    return adjustment


def _aggregate_account_movements(
    household,
    *,
    account: FinancialAccount | None = None,
    as_of_date: date | None = None,
):
    """Aggregate income, cash/bank expenses, and adjustments on/after opening date."""
    income_qs = IncomeEntry.objects.filter(
        household=household,
        is_void=False,
        transaction_date__gte=F("account__opening_balance_date"),
    )
    expense_qs = ExpenseEntry.objects.filter(
        household=household,
        is_void=False,
        account__isnull=False,
        transaction_date__gte=F("account__opening_balance_date"),
    ).exclude(payment_method=ExpenseEntry.PaymentMethod.CREDIT_CARD)
    adjustment_qs = BalanceAdjustment.objects.filter(
        household=household,
        adjustment_date__gte=F("account__opening_balance_date"),
    )

    if account is not None:
        income_qs = income_qs.filter(account=account)
        expense_qs = expense_qs.filter(account=account)
        adjustment_qs = adjustment_qs.filter(account=account)

    if as_of_date is not None:
        income_qs = income_qs.filter(transaction_date__lte=as_of_date)
        expense_qs = expense_qs.filter(transaction_date__lte=as_of_date)
        adjustment_qs = adjustment_qs.filter(adjustment_date__lte=as_of_date)

    income_by_account = {
        row["account_id"]: quantize_inr(row["total"])
        for row in income_qs.values("account_id").annotate(total=Sum("amount"))
        if row["total"] is not None
    }
    expense_by_account = {
        row["account_id"]: quantize_inr(row["total"])
        for row in expense_qs.values("account_id").annotate(total=Sum("amount"))
        if row["total"] is not None
    }
    adjustment_by_account = {
        row["account_id"]: quantize_inr(row["total"])
        for row in adjustment_qs.values("account_id").annotate(total=Sum("amount"))
        if row["total"] is not None
    }

    other_inflow_by_account: dict[int, Decimal] = {}
    other_outflow_by_account: dict[int, Decimal] = {}

    if apps.is_installed("loans"):
        LoanPayment = apps.get_model("loans", "LoanPayment")
        loan_pay_qs = LoanPayment.objects.filter(
            household=household,
            is_void=False,
            source_account__isnull=False,
            payment_date__gte=F("source_account__opening_balance_date"),
        )
        if account is not None:
            loan_pay_qs = loan_pay_qs.filter(source_account=account)
        if as_of_date is not None:
            loan_pay_qs = loan_pay_qs.filter(payment_date__lte=as_of_date)
        for row in loan_pay_qs.values("source_account_id").annotate(
            total=Sum("amount")
        ):
            if row["total"] is not None:
                acct_id = row["source_account_id"]
                other_outflow_by_account[acct_id] = quantize_inr(
                    other_outflow_by_account.get(acct_id, ZERO_INR)
                    + quantize_inr(row["total"])
                )

    if apps.is_installed("cards"):
        CardPayment = apps.get_model("cards", "CardPayment")
        card_pay_qs = CardPayment.objects.filter(
            household=household,
            is_void=False,
            payment_date__gte=F("source_account__opening_balance_date"),
        )
        if account is not None:
            card_pay_qs = card_pay_qs.filter(source_account=account)
        if as_of_date is not None:
            card_pay_qs = card_pay_qs.filter(payment_date__lte=as_of_date)
        for row in card_pay_qs.values("source_account_id").annotate(
            total=Sum("amount")
        ):
            if row["total"] is not None:
                acct_id = row["source_account_id"]
                other_outflow_by_account[acct_id] = quantize_inr(
                    other_outflow_by_account.get(acct_id, ZERO_INR)
                    + quantize_inr(row["total"])
                )

    if apps.is_installed("investments"):
        InvestmentActivity = apps.get_model("investments", "InvestmentActivity")
        inv_base_qs = InvestmentActivity.objects.filter(
            household=household,
            is_void=False,
            source_account__isnull=False,
            activity_date__gte=F("source_account__opening_balance_date"),
        )
        if account is not None:
            inv_base_qs = inv_base_qs.filter(source_account=account)
        if as_of_date is not None:
            inv_base_qs = inv_base_qs.filter(activity_date__lte=as_of_date)

        for row in (
            inv_base_qs.filter(activity_type__in=list(InvestmentActivity.OUTFLOW_TYPES))
            .values("source_account_id")
            .annotate(total=Sum("amount"))
        ):
            if row["total"] is not None:
                acct_id = row["source_account_id"]
                other_outflow_by_account[acct_id] = quantize_inr(
                    other_outflow_by_account.get(acct_id, ZERO_INR)
                    + quantize_inr(row["total"])
                )

        for row in (
            inv_base_qs.filter(activity_type__in=list(InvestmentActivity.INFLOW_TYPES))
            .values("source_account_id")
            .annotate(total=Sum("amount"))
        ):
            if row["total"] is not None:
                acct_id = row["source_account_id"]
                other_inflow_by_account[acct_id] = quantize_inr(
                    other_inflow_by_account.get(acct_id, ZERO_INR)
                    + quantize_inr(row["total"])
                )

    return (
        income_by_account,
        expense_by_account,
        adjustment_by_account,
        other_inflow_by_account,
        other_outflow_by_account,
    )


def _build_account_summary(
    account: FinancialAccount,
    income_by_account: dict[int, Decimal],
    expense_by_account: dict[int, Decimal],
    adjustment_by_account: dict[int, Decimal],
    other_inflow_by_account: dict[int, Decimal],
    other_outflow_by_account: dict[int, Decimal],
    *,
    as_of_date: date | None = None,
) -> AccountBalanceSummary:
    if as_of_date is not None and as_of_date < account.opening_balance_date:
        return AccountBalanceSummary(
            account=account,
            opening_balance=ZERO_INR,
            income_total=ZERO_INR,
            cash_bank_expense_total=ZERO_INR,
            adjustment_total=ZERO_INR,
            tracked_balance=ZERO_INR,
        )

    opening = quantize_inr(account.opening_balance)
    income_total = income_by_account.get(account.pk, ZERO_INR)
    expense_total = expense_by_account.get(account.pk, ZERO_INR)
    adjustment_total = adjustment_by_account.get(account.pk, ZERO_INR)
    other_inflow_total = other_inflow_by_account.get(account.pk, ZERO_INR)
    other_outflow_total = other_outflow_by_account.get(account.pk, ZERO_INR)
    tracked_balance = quantize_inr(
        opening
        + income_total
        + other_inflow_total
        - expense_total
        - other_outflow_total
        + adjustment_total
    )
    return AccountBalanceSummary(
        account=account,
        opening_balance=opening,
        income_total=income_total,
        cash_bank_expense_total=expense_total,
        adjustment_total=adjustment_total,
        tracked_balance=tracked_balance,
        other_inflow_total=other_inflow_total,
        other_outflow_total=other_outflow_total,
    )


def calculate_account_balance(
    account: FinancialAccount, *, as_of_date: date | None = None
) -> AccountBalanceSummary:
    """
    Calculate tracked account balance using Decimal arithmetic:

        opening_balance
        + non-void income received into account (on/after opening_balance_date)
        + non-void investment cash inflows (on/after opening_balance_date)
        - non-void cash/bank expenses paid from account (excluding CREDIT_CARD)
        - non-void loan/card/investment cash outflows from account
        + balance adjustments (on/after opening_balance_date)
    """
    (
        income_map,
        expense_map,
        adjustment_map,
        other_inflow_map,
        other_outflow_map,
    ) = _aggregate_account_movements(
        account.household,
        account=account,
        as_of_date=as_of_date,
    )
    return _build_account_summary(
        account,
        income_map,
        expense_map,
        adjustment_map,
        other_inflow_map,
        other_outflow_map,
        as_of_date=as_of_date,
    )


def calculate_household_cash_summary(
    household, *, as_of_date: date | None = None
) -> HouseholdCashSummary:
    """Calculate tracked balances for all household accounts and active cash total."""
    accounts = list(
        FinancialAccount.objects.filter(household=household).order_by(
            "-is_active", "name"
        )
    )
    (
        income_map,
        expense_map,
        adjustment_map,
        other_inflow_map,
        other_outflow_map,
    ) = _aggregate_account_movements(
        household,
        as_of_date=as_of_date,
    )
    summaries = tuple(
        _build_account_summary(
            account,
            income_map,
            expense_map,
            adjustment_map,
            other_inflow_map,
            other_outflow_map,
            as_of_date=as_of_date,
        )
        for account in accounts
    )
    active_total = quantize_inr(
        sum(
            (s.tracked_balance for s in summaries if s.account.is_active),
            ZERO_INR,
        )
    )
    return HouseholdCashSummary(
        account_summaries=summaries,
        active_tracked_cash=active_total,
    )


@dataclass(frozen=True)
class MonthlyCashflowSummary:
    """Phase 3B monthly household cashflow and tracked cash summary."""

    selected_month: str
    period_start: date
    period_end: date
    total_income: Decimal
    total_expenses: Decimal
    cash_bank_expenses: Decimal
    credit_card_expenses: Decimal
    net_cash_flow: Decimal
    active_tracked_cash: Decimal
    has_active_accounts: bool
    income_breakdown: list
    expense_breakdown: list
    recent_income: list
    recent_expenses: list


def get_monthly_cashflow_summary(
    household, year: int, month: int
) -> MonthlyCashflowSummary:
    """Compute monthly income, expenses (cash + card), net flow, and tracked cash."""
    period_start, period_end = month_bounds(year, month)
    income_qs = IncomeEntry.objects.filter(
        household=household,
        is_void=False,
        transaction_date__range=(period_start, period_end),
    )
    expense_qs = ExpenseEntry.objects.filter(
        household=household,
        is_void=False,
        transaction_date__range=(period_start, period_end),
    )

    raw_income = income_qs.aggregate(total=Sum("amount"))["total"]
    raw_expenses = expense_qs.aggregate(total=Sum("amount"))["total"]
    raw_card = expense_qs.filter(
        payment_method=ExpenseEntry.PaymentMethod.CREDIT_CARD
    ).aggregate(total=Sum("amount"))["total"]
    raw_cash_bank = expense_qs.exclude(
        payment_method=ExpenseEntry.PaymentMethod.CREDIT_CARD
    ).aggregate(total=Sum("amount"))["total"]

    total_income = quantize_inr(raw_income) if raw_income is not None else ZERO_INR
    total_expenses = (
        quantize_inr(raw_expenses) if raw_expenses is not None else ZERO_INR
    )
    credit_card_expenses = quantize_inr(raw_card) if raw_card is not None else ZERO_INR
    cash_bank_expenses = (
        quantize_inr(raw_cash_bank) if raw_cash_bank is not None else ZERO_INR
    )
    net_cash_flow = quantize_inr(total_income - total_expenses)

    cash_summary = calculate_household_cash_summary(household)
    has_active_accounts = any(
        item.account.is_active for item in cash_summary.account_summaries
    )

    income_breakdown = [
        {
            "category_id": row["category_id"],
            "category_name": row["category__name"],
            "total": quantize_inr(row["total"]),
        }
        for row in income_qs.values("category_id", "category__name")
        .annotate(total=Sum("amount"))
        .order_by("-total", "category__name")
        if row["total"] is not None
    ]
    expense_breakdown = [
        {
            "category_id": row["category_id"],
            "category_name": row["category__name"],
            "total": quantize_inr(row["total"]),
        }
        for row in expense_qs.values("category_id", "category__name")
        .annotate(total=Sum("amount"))
        .order_by("-total", "category__name")
        if row["total"] is not None
    ]

    return MonthlyCashflowSummary(
        selected_month=f"{year:04d}-{month:02d}",
        period_start=period_start,
        period_end=period_end,
        total_income=total_income,
        total_expenses=total_expenses,
        cash_bank_expenses=cash_bank_expenses,
        credit_card_expenses=credit_card_expenses,
        net_cash_flow=net_cash_flow,
        active_tracked_cash=cash_summary.active_tracked_cash,
        has_active_accounts=has_active_accounts,
        income_breakdown=income_breakdown,
        expense_breakdown=expense_breakdown,
        recent_income=list(income_qs.select_related("category", "account")[:5]),
        recent_expenses=list(expense_qs.select_related("category", "account")[:5]),
    )
