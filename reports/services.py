import csv
import hashlib
import io
import json
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from cards.models import CardPayment, CardStatement, CreditCard
from cards.services import calculate_card_balance, compute_cycle_dates
from core.dates import (
    clamp_due_date,
    month_bounds,
    parse_date_param,
)
from core.models import AuditEvent
from expenses.models import BudgetCategoryLimit, ExpenseEntry, MonthlyBudget
from expenses.services import (
    _compute_utilisation_and_alert,
    _expense_totals_for_month,
    get_monthly_budget_report,
    previous_year_month,
)
from finance_accounts.models import BalanceAdjustment, Category, FinancialAccount
from finance_accounts.services import (
    ZERO_INR,
    calculate_household_cash_summary,
    quantize_inr,
)
from income.models import IncomeEntry
from investments.models import (
    InvestmentAccount,
    InvestmentActivity,
    InvestmentValuation,
)
from investments.services import get_portfolio_summary
from loans.models import Loan, LoanBalanceSnapshot, LoanInstallment, LoanPayment

from .models import ReminderDismissal


def resolve_dashboard_period(params, *, today: date | None = None) -> dict:
    """Resolve month, quarter, calendar year, or India April-March FY bounds."""
    today = today or timezone.localdate()
    period_type = (params.get("period") or "month").strip().lower()
    if period_type not in {"month", "quarter", "year", "fy"}:
        period_type = "month"

    raw_year = (params.get("year") or "").strip()
    try:
        year = int(raw_year) if raw_year else today.year
        if not (1900 <= year <= 2200):
            year = today.year
    except ValueError:
        year = today.year

    if period_type == "quarter":
        raw_q = (params.get("quarter") or "").strip()
        try:
            quarter = int(raw_q) if raw_q else ((today.month - 1) // 3 + 1)
            if quarter not in (1, 2, 3, 4):
                quarter = (today.month - 1) // 3 + 1
        except ValueError:
            quarter = (today.month - 1) // 3 + 1
        start_month = (quarter - 1) * 3 + 1
        start_day = date(year, start_month, 1)
        _, end_day = month_bounds(year, start_month + 2)
        label = f"{year} Q{quarter}"
        return {
            "period_type": "quarter",
            "year": year,
            "month": start_month,
            "quarter": quarter,
            "fy": year if today.month >= 4 else year - 1,
            "selected_month": f"{year:04d}-{start_month:02d}",
            "start_date": start_day,
            "end_date": end_day,
            "label": label,
            "is_partial": end_day > today >= start_day,
        }

    if period_type == "year":
        start_day = date(year, 1, 1)
        end_day = date(year, 12, 31)
        return {
            "period_type": "year",
            "year": year,
            "month": 1,
            "quarter": 1,
            "fy": year,
            "selected_month": f"{year:04d}-01",
            "start_date": start_day,
            "end_date": end_day,
            "label": f"Calendar Year {year}",
            "is_partial": end_day > today >= start_day,
        }

    if period_type == "fy":
        raw_fy = (params.get("fy") or "").strip()
        default_fy = today.year if today.month >= 4 else today.year - 1
        try:
            fy_start_year = int(raw_fy) if raw_fy else default_fy
            if not (1900 <= fy_start_year <= 2200):
                fy_start_year = default_fy
        except ValueError:
            fy_start_year = default_fy
        start_day = date(fy_start_year, 4, 1)
        end_day = date(fy_start_year + 1, 3, 31)
        return {
            "period_type": "fy",
            "year": fy_start_year,
            "month": 4,
            "quarter": 1,
            "fy": fy_start_year,
            "selected_month": f"{fy_start_year:04d}-04",
            "start_date": start_day,
            "end_date": end_day,
            "label": f"FY {fy_start_year}-{str(fy_start_year + 1)[-2:]} (Apr-Mar)",
            "is_partial": end_day > today >= start_day,
        }

    # Monthly default.
    raw_month = (params.get("month") or "").strip()
    m_year, m_num = today.year, today.month
    was_invalid = False
    if raw_month:
        parts = raw_month.split("-", 1)
        if len(parts) == 2:
            try:
                cand_y, cand_m = int(parts[0]), int(parts[1])
                if 1900 <= cand_y <= 2200 and 1 <= cand_m <= 12:
                    m_year, m_num = cand_y, cand_m
                else:
                    was_invalid = True
            except ValueError:
                was_invalid = True
        else:
            was_invalid = True
    start_day, end_day = month_bounds(m_year, m_num)
    return {
        "period_type": "month",
        "year": m_year,
        "month": m_num,
        "quarter": (m_num - 1) // 3 + 1,
        "fy": m_year if m_num >= 4 else m_year - 1,
        "selected_month": f"{m_year:04d}-{m_num:02d}",
        "start_date": start_day,
        "end_date": end_day,
        "label": f"{m_year:04d}-{m_num:02d}",
        "is_partial": end_day > today >= start_day,
        "was_invalid": was_invalid,
    }


@dataclass(frozen=True)
class ReminderItem:
    reminder_key: str
    category: str
    title: str
    due_date: date
    amount: Decimal | None
    state: str  # OVERDUE, DUE_TODAY, UPCOMING, PAID, DISMISSED
    url_name: str
    url_pk: int | None = None


def get_household_reminders(
    household,
    *,
    as_of: date | None = None,
    include_dismissed: bool = False,
    horizon_days: int = 14,
) -> list[ReminderItem]:
    """Derive deduplicated in-app financial reminders for a household."""
    today = as_of or timezone.localdate()
    horizon_end = today + timedelta(days=horizon_days)
    dismissed_keys = set(
        ReminderDismissal.objects.filter(household=household).values_list(
            "reminder_key", flat=True
        )
    )
    items: list[ReminderItem] = []

    # 1. Loan EMI reminders.
    installments = (
        LoanInstallment.objects.filter(
            household=household,
            is_superseded=False,
            loan__status=Loan.Status.ACTIVE,
            due_date__lte=horizon_end,
        )
        .exclude(status=LoanInstallment.Status.SKIPPED)
        .select_related("loan")
        .order_by("due_date", "loan__name")
    )
    for inst in installments:
        eff = inst.effective_status(as_of=today)
        if eff == LoanInstallment.Status.PAID and inst.due_date < (
            today - timedelta(days=7)
        ):
            continue
        key = f"emi:{inst.pk}"
        if key in dismissed_keys:
            state = "DISMISSED"
        elif eff == LoanInstallment.Status.PAID:
            state = "PAID"
        elif inst.due_date < today:
            state = "OVERDUE"
        elif inst.due_date == today:
            state = "DUE_TODAY"
        else:
            state = "UPCOMING"
        if state == "DISMISSED" and not include_dismissed:
            continue
        items.append(
            ReminderItem(
                reminder_key=key,
                category="EMI",
                title=f"{inst.loan.name} EMI #{inst.installment_number}",
                due_date=inst.due_date,
                amount=inst.remaining_amount if eff != "PAID" else inst.expected_amount,
                state=state,
                url_name="loan_detail",
                url_pk=inst.loan_id,
            )
        )

    # 2. Credit card payment reminders.
    statements = (
        CardStatement.objects.filter(
            household=household,
            due_date__lte=horizon_end,
        )
        .select_related("card")
        .order_by("due_date", "card__nickname")
    )
    for stmt in statements:
        eff = stmt.effective_status(as_of=today)
        if eff == CardStatement.Status.PAID and stmt.due_date < (
            today - timedelta(days=7)
        ):
            continue
        key = f"card_due:{stmt.pk}"
        if key in dismissed_keys:
            state = "DISMISSED"
        elif eff == CardStatement.Status.PAID:
            state = "PAID"
        elif stmt.due_date < today:
            state = "OVERDUE"
        elif stmt.due_date == today:
            state = "DUE_TODAY"
        else:
            state = "UPCOMING"
        if state == "DISMISSED" and not include_dismissed:
            continue
        items.append(
            ReminderItem(
                reminder_key=key,
                category="CARD_PAYMENT",
                title=f"{stmt.card.nickname} bill due",
                due_date=stmt.due_date,
                amount=stmt.remaining_due if eff != "PAID" else stmt.total_amount_due,
                state=state,
                url_name="card_detail",
                url_pk=stmt.card_id,
            )
        )

    # 3. Credit card statement generation reminders (current month cycle).
    active_cards = CreditCard.objects.filter(
        household=household, status=CreditCard.Status.ACTIVE
    )
    for card in active_cards:
        _, _, gen_date, _ = compute_cycle_dates(card, today.year, today.month)
        if today - timedelta(days=7) <= gen_date <= horizon_end:
            has_stmt = CardStatement.objects.filter(
                card=card, generation_date=gen_date
            ).exists()
            if not has_stmt:
                key = f"card_gen:{card.pk}:{gen_date.isoformat()}"
                if key in dismissed_keys:
                    if not include_dismissed:
                        continue
                    state = "DISMISSED"
                elif gen_date < today:
                    state = "OVERDUE"
                elif gen_date == today:
                    state = "DUE_TODAY"
                else:
                    state = "UPCOMING"
                items.append(
                    ReminderItem(
                        reminder_key=key,
                        category="CARD_STATEMENT",
                        title=f"Generate/record statement for {card.nickname}",
                        due_date=gen_date,
                        amount=None,
                        state=state,
                        url_name="card_statement_add",
                        url_pk=card.pk,
                    )
                )

    # 4. Budget threshold alerts (current month).
    budget_report = get_monthly_budget_report(household, today.year, today.month)
    if budget_report.budget and budget_report.alert_status in (
        "APPROACHING",
        "EXCEEDED",
    ):
        key = f"budget:{today.year:04d}-{today.month:02d}"
        if key not in dismissed_keys or include_dismissed:
            items.append(
                ReminderItem(
                    reminder_key=key,
                    category="BUDGET",
                    title=(
                        f"Monthly budget {budget_report.alert_status.lower()} "
                        f"({budget_report.utilisation_percent}%)"
                    ),
                    due_date=today,
                    amount=budget_report.remaining_total,
                    state="DISMISSED" if key in dismissed_keys else "DUE_TODAY",
                    url_name="budget_detail",
                    url_pk=None,
                )
            )

    # 5. Upcoming SIP reminders (active SIPs without a contribution this month).
    month_start, month_end = month_bounds(today.year, today.month)
    sips = InvestmentAccount.objects.filter(
        household=household, is_active=True, is_sip=True, sip_day__isnull=False
    )
    for sip in sips:
        sip_date = clamp_due_date(today.year, today.month, sip.sip_day)
        if today <= sip_date <= horizon_end:
            done = InvestmentActivity.objects.filter(
                investment=sip,
                is_void=False,
                activity_type=InvestmentActivity.ActivityType.CONTRIBUTION,
                activity_date__range=(month_start, month_end),
            ).exists()
            if not done:
                key = f"sip:{sip.pk}:{today.year:04d}-{today.month:02d}"
                if key in dismissed_keys and not include_dismissed:
                    continue
                items.append(
                    ReminderItem(
                        reminder_key=key,
                        category="SIP",
                        title=f"SIP due: {sip.name}",
                        due_date=sip_date,
                        amount=sip.sip_amount,
                        state=(
                            "DISMISSED"
                            if key in dismissed_keys
                            else ("DUE_TODAY" if sip_date == today else "UPCOMING")
                        ),
                        url_name="investment_detail",
                        url_pk=sip.pk,
                    )
                )

    state_rank = {
        "OVERDUE": 0,
        "DUE_TODAY": 1,
        "UPCOMING": 2,
        "PAID": 3,
        "DISMISSED": 4,
    }
    items.sort(key=lambda r: (state_rank.get(r.state, 9), r.due_date, r.title))
    return items


@transaction.atomic
def dismiss_reminder(*, household, actor, reminder_key: str, due_date: date) -> None:
    ReminderDismissal.objects.get_or_create(
        household=household,
        reminder_key=reminder_key,
        defaults={"due_date": due_date, "dismissed_by": actor},
    )
    AuditEvent.objects.create(
        household=household,
        actor=actor,
        action="reminder.dismiss",
        model_label="reports.ReminderDismissal",
        object_id=reminder_key,
    )


@transaction.atomic
def restore_reminder(*, household, actor, reminder_key: str) -> None:
    deleted, _ = ReminderDismissal.objects.filter(
        household=household, reminder_key=reminder_key
    ).delete()
    if deleted:
        AuditEvent.objects.create(
            household=household,
            actor=actor,
            action="reminder.restore",
            model_label="reports.ReminderDismissal",
            object_id=reminder_key,
        )


def get_complete_dashboard_summary(household, params) -> dict:
    """
    Build the complete Module F household dashboard across Month/Quarter/Year/FY.

    Avoids double-counting:
      - Credit-card purchases count in expenses once; card bill payments do NOT.
      - EMI payments are debt outflows, separate from expenses.
      - Investment contributions are investment outflows, separate from expenses.
      - Estimated surplus = income - expenses - EMIs - investment contributions.
      - Net worth = tracked cash + entered valuations - loans - cards.
    """
    today = timezone.localdate()
    period = resolve_dashboard_period(params, today=today)
    start_day = period["start_date"]
    end_day = period["end_date"]

    income_qs = IncomeEntry.objects.filter(
        household=household,
        is_void=False,
        transaction_date__range=(start_day, end_day),
    )
    expense_qs = ExpenseEntry.objects.filter(
        household=household,
        is_void=False,
        transaction_date__range=(start_day, end_day),
    )
    emi_paid_qs = LoanPayment.objects.filter(
        household=household,
        is_void=False,
        payment_date__range=(start_day, end_day),
    )
    emi_due_qs = LoanInstallment.objects.filter(
        household=household,
        is_superseded=False,
        due_date__range=(start_day, end_day),
    ).exclude(status=LoanInstallment.Status.SKIPPED)
    inv_contrib_qs = InvestmentActivity.objects.filter(
        household=household,
        is_void=False,
        activity_type__in=list(InvestmentActivity.CONTRIBUTION_TYPES),
        activity_date__range=(start_day, end_day),
    )

    def _sum_decimal(qs, field):
        val = qs.aggregate(total=Sum(field))["total"]
        return quantize_inr(val) if val is not None else ZERO_INR

    total_income = _sum_decimal(income_qs, "amount")
    total_expenses = _sum_decimal(expense_qs, "amount")
    cash_bank_expenses = _sum_decimal(
        expense_qs.exclude(payment_method=ExpenseEntry.PaymentMethod.CREDIT_CARD),
        "amount",
    )
    credit_card_expenses = _sum_decimal(
        expense_qs.filter(payment_method=ExpenseEntry.PaymentMethod.CREDIT_CARD),
        "amount",
    )
    net_cash_flow = quantize_inr(total_income - total_expenses)

    emi_paid_total = _sum_decimal(emi_paid_qs, "amount")
    emi_scheduled_total = _sum_decimal(emi_due_qs, "expected_amount")
    inv_contrib_period = _sum_decimal(inv_contrib_qs, "amount")
    estimated_surplus = quantize_inr(
        total_income - total_expenses - emi_paid_total - inv_contrib_period
    )

    # Current balance sheet positions.
    cash_summary = calculate_household_cash_summary(household)
    tracked_cash = cash_summary.active_tracked_cash
    has_active_accounts = any(
        s.account.is_active for s in cash_summary.account_summaries
    )

    active_loans = Loan.objects.filter(household=household, status=Loan.Status.ACTIVE)
    total_loan_outstanding = quantize_inr(
        sum((loan.current_outstanding_principal for loan in active_loans), ZERO_INR)
    )

    card_balances = [
        calculate_card_balance(card)
        for card in CreditCard.objects.filter(household=household)
    ]
    credit_card_outstanding = quantize_inr(
        sum((cb.outstanding_balance for cb in card_balances), ZERO_INR)
    )
    upcoming_card_bills = [
        stmt
        for stmt in CardStatement.objects.filter(household=household)
        .select_related("card")
        .order_by("due_date")
        if stmt.remaining_due > ZERO_INR
    ]

    portfolio = get_portfolio_summary(household)
    net_worth = quantize_inr(
        tracked_cash
        + portfolio.total_entered_valuation
        - total_loan_outstanding
        - credit_card_outstanding
    )

    # Budget summary for selected period.
    if period["period_type"] == "month":
        budget_report = get_monthly_budget_report(
            household, period["year"], period["month"]
        )
        budget_planned = budget_report.effective_total
        budget_remaining = budget_report.remaining_total
        has_budget = budget_report.budget is not None
        budget_status = budget_report.alert_status
        budget_carry_forward = budget_report.carry_forward_amount
        budget_actual_applicable = (
            budget_report.actual_total if has_budget else ZERO_INR
        )
        budget_unbudgeted_expenses = ZERO_INR if has_budget else total_expenses
        budget_budgeted_months = 1 if has_budget else 0
        budget_total_months = 1
        budget_is_partial = False
    else:
        multi_budget = _compute_multi_month_budget_summary(
            household=household,
            start_day=start_day,
            end_day=end_day,
            expense_qs=expense_qs,
            total_expenses=total_expenses,
        )
        has_budget = multi_budget["has_budget"]
        budget_planned = multi_budget["budget_planned"]
        budget_remaining = multi_budget["budget_remaining"]
        budget_status = multi_budget["budget_status"]
        budget_carry_forward = multi_budget["budget_carry_forward"]
        budget_actual_applicable = multi_budget["budget_actual_applicable"]
        budget_unbudgeted_expenses = multi_budget["budget_unbudgeted_expenses"]
        budget_budgeted_months = multi_budget["budget_budgeted_months"]
        budget_total_months = multi_budget["budget_total_months"]
        budget_is_partial = multi_budget["budget_is_partial"]

    income_breakdown = [
        {
            "category_id": r["category_id"],
            "category_name": r["category__name"],
            "total": quantize_inr(r["total"]),
        }
        for r in income_qs.values("category_id", "category__name")
        .annotate(total=Sum("amount"))
        .order_by("-total")
        if r["total"] is not None
    ]
    expense_breakdown = [
        {
            "category_id": r["category_id"],
            "category_name": r["category__name"],
            "total": quantize_inr(r["total"]),
        }
        for r in expense_qs.values("category_id", "category__name")
        .annotate(total=Sum("amount"))
        .order_by("-total")
        if r["total"] is not None
    ]

    reminders = get_household_reminders(household, as_of=today)[:8]

    return {
        "period": period,
        "selected_month": period["selected_month"],
        "total_income": total_income,
        "total_expenses": total_expenses,
        "cash_bank_expenses": cash_bank_expenses,
        "credit_card_expenses": credit_card_expenses,
        "net_cash_flow": net_cash_flow,
        "estimated_surplus": estimated_surplus,
        "emi_paid_total": emi_paid_total,
        "emi_scheduled_total": emi_scheduled_total,
        "total_loan_outstanding": total_loan_outstanding,
        "credit_card_outstanding": credit_card_outstanding,
        "upcoming_card_bills": upcoming_card_bills[:5],
        "investment_contributions_period": inv_contrib_period,
        "total_investment_contributions": portfolio.total_contributions,
        "current_investment_valuation": portfolio.total_entered_valuation,
        "investment_valued_count": portfolio.valued_count,
        "investment_unvalued_count": portfolio.unvalued_count,
        "active_tracked_cash": tracked_cash,
        "has_active_accounts": has_active_accounts,
        "has_budget": has_budget,
        "budget_planned": budget_planned,
        "budget_remaining": budget_remaining,
        "budget_status": budget_status,
        "budget_carry_forward": budget_carry_forward,
        "budget_actual_applicable": budget_actual_applicable,
        "budget_unbudgeted_expenses": budget_unbudgeted_expenses,
        "budget_budgeted_months": budget_budgeted_months,
        "budget_total_months": budget_total_months,
        "budget_is_partial": budget_is_partial,
        "net_worth": net_worth,
        "reminders": reminders,
        "income_breakdown": income_breakdown,
        "expense_breakdown": expense_breakdown,
        "recent_income": list(income_qs.select_related("category", "account")[:5]),
        "recent_expenses": list(expense_qs.select_related("category", "account")[:5]),
    }


def _iter_period_months(start_day: date, end_day: date) -> list[tuple[int, int]]:
    months: list[tuple[int, int]] = []
    year, month = start_day.year, start_day.month
    while date(year, month, 1) <= end_day:
        months.append((year, month))
        month += 1
        if month == 13:
            year += 1
            month = 1
    return months


def _compute_multi_month_budget_summary(
    *, household, start_day: date, end_day: date, expense_qs, total_expenses: Decimal
) -> dict:
    """
    Compute quarterly/yearly budget figures without double-counting carry-forward
    or charging expenses from unbudgeted months against configured limits.
    """
    period_months = _iter_period_months(start_day, end_day)
    budgets_in_range = MonthlyBudget.objects.filter(
        household=household,
        year__gte=start_day.year,
        year__lte=end_day.year,
    )
    matched_map = {
        (b.year, b.month): b
        for b in budgets_in_range
        if start_day <= date(b.year, b.month, 1) <= end_day
    }
    if not matched_map:
        return {
            "has_budget": False,
            "budget_planned": ZERO_INR,
            "budget_remaining": ZERO_INR,
            "budget_status": "UNCONFIGURED",
            "budget_carry_forward": ZERO_INR,
            "budget_actual_applicable": ZERO_INR,
            "budget_unbudgeted_expenses": total_expenses,
            "budget_budgeted_months": 0,
            "budget_total_months": len(period_months),
            "budget_is_partial": False,
        }

    actual_by_month: dict[tuple[int, int], Decimal] = {}
    for tx_date, amt in expense_qs.values_list("transaction_date", "amount"):
        key = (tx_date.year, tx_date.month)
        actual_by_month[key] = quantize_inr(
            actual_by_month.get(key, ZERO_INR) + quantize_inr(amt)
        )

    planned_sum = ZERO_INR
    external_cf = ZERO_INR
    budget_actual_applicable = ZERO_INR
    prior_cache: dict[tuple[int, int], tuple[MonthlyBudget | None, Decimal]] = {}

    for ym, budget in matched_map.items():
        planned_sum = quantize_inr(planned_sum + quantize_inr(budget.total_limit))
        budget_actual_applicable = quantize_inr(
            budget_actual_applicable + actual_by_month.get(ym, ZERO_INR)
        )
        if budget.carry_forward_enabled:
            py, pm = previous_year_month(ym[0], ym[1])
            # Only carry forward from a prior month outside matched_map so unused limit
            # from an already-counted in-period month is never double-counted.
            if (py, pm) not in matched_map:
                if (py, pm) not in prior_cache:
                    pb = MonthlyBudget.objects.filter(
                        household=household, year=py, month=pm
                    ).first()
                    if pb is not None:
                        if date(py, pm, 1) >= start_day:
                            p_actual = actual_by_month.get((py, pm), ZERO_INR)
                        else:
                            p_actual, _ = _expense_totals_for_month(household, py, pm)
                    else:
                        p_actual = ZERO_INR
                    prior_cache[(py, pm)] = (pb, p_actual)
                pb, p_actual = prior_cache[(py, pm)]
                if pb is not None:
                    external_cf = quantize_inr(
                        external_cf + max(pb.total_limit - p_actual, ZERO_INR)
                    )

    effective_total = quantize_inr(planned_sum + external_cf)
    remaining = quantize_inr(effective_total - budget_actual_applicable)
    unbudgeted_expenses = quantize_inr(total_expenses - budget_actual_applicable)
    threshold = min(b.alert_threshold_percent for b in matched_map.values())
    _, status = _compute_utilisation_and_alert(
        budget_actual_applicable, effective_total, threshold
    )
    return {
        "has_budget": True,
        "budget_planned": effective_total,
        "budget_remaining": remaining,
        "budget_status": status,
        "budget_carry_forward": external_cf,
        "budget_actual_applicable": budget_actual_applicable,
        "budget_unbudgeted_expenses": unbudgeted_expenses,
        "budget_budgeted_months": len(matched_map),
        "budget_total_months": len(period_months),
        "budget_is_partial": len(matched_map) < len(period_months),
    }


def _loan_principal_paid_window(
    loan: Loan, *, after_date: date | None, up_to_date: date
) -> Decimal:
    """Sum recorded principal reductions without fabricating EMI splits."""
    qs = loan.payments.filter(is_void=False, payment_date__lte=up_to_date)
    if after_date is not None:
        qs = qs.filter(payment_date__gt=after_date)
    paid_principal = (
        qs.filter(principal_paid__isnull=False).aggregate(total=Sum("principal_paid"))[
            "total"
        ]
        or ZERO_INR
    )
    prepaid = (
        qs.filter(
            is_prepayment=True,
            principal_paid__isnull=True,
            interest_paid__isnull=True,
        ).aggregate(total=Sum("amount"))["total"]
        or ZERO_INR
    )
    return quantize_inr(quantize_inr(paid_principal) + quantize_inr(prepaid))


def _loan_outstanding_as_of(household, as_of_date: date) -> Decimal:
    """Estimate historical loan principal as of a past date from snapshots."""
    total = ZERO_INR
    for loan in Loan.objects.filter(household=household, start_date__lte=as_of_date):
        snap = (
            loan.balance_snapshots.filter(snapshot_date__lte=as_of_date)
            .order_by("-snapshot_date", "-pk")
            .first()
        )
        if snap is not None:
            post_snap_principal = _loan_principal_paid_window(
                loan, after_date=snap.snapshot_date, up_to_date=as_of_date
            )
            bal = max(
                quantize_inr(snap.outstanding_principal - post_snap_principal),
                ZERO_INR,
            )
            total = quantize_inr(total + bal)
        else:
            paid = _loan_principal_paid_window(
                loan, after_date=None, up_to_date=as_of_date
            )
            bal = max(quantize_inr(loan.original_principal - paid), ZERO_INR)
            total = quantize_inr(total + bal)
    return total


def _card_outstanding_as_of(household, as_of_date: date) -> Decimal:
    total = ZERO_INR
    for card in CreditCard.objects.filter(household=household):
        stmt_due = (
            card.statements.filter(generation_date__lte=as_of_date).aggregate(
                total=Sum("total_amount_due")
            )["total"]
            or ZERO_INR
        )
        # Expenses assigned to statements generated AFTER as_of_date were still
        # unbilled card liabilities as of as_of_date.
        unbilled = (
            ExpenseEntry.objects.filter(
                household=household,
                credit_card=card,
                is_void=False,
                transaction_date__lte=as_of_date,
            )
            .filter(
                Q(card_statement__isnull=True)
                | Q(card_statement__generation_date__gt=as_of_date)
            )
            .aggregate(total=Sum("amount"))["total"]
            or ZERO_INR
        )
        paid = (
            card.payments.filter(is_void=False, payment_date__lte=as_of_date).aggregate(
                total=Sum("amount")
            )["total"]
            or ZERO_INR
        )
        card_bal = max(
            quantize_inr(stmt_due) + quantize_inr(unbilled) - quantize_inr(paid),
            ZERO_INR,
        )
        total = quantize_inr(total + card_bal)
    return total


def get_historical_analytics(
    household, *, horizon_years: int = 5, today: date | None = None
) -> dict:
    """
    Build monthly, multi-year (5/10 year), FY (Apr-Mar), category, EMI, investment,
    and historical net-worth series using stored dated records only.
    """
    today = today or timezone.localdate()
    horizon_years = 10 if horizon_years == 10 else 5

    # Monthly series for last 12 months.
    monthly_rows = []
    cur_y, cur_m = today.year, today.month
    months_list: list[tuple[int, int]] = []
    for _ in range(12):
        months_list.append((cur_y, cur_m))
        if cur_m == 1:
            cur_y, cur_m = cur_y - 1, 12
        else:
            cur_m -= 1
    months_list.reverse()

    for y, m in months_list:
        s_day, e_day = month_bounds(y, m)
        inc = (
            IncomeEntry.objects.filter(
                household=household,
                is_void=False,
                transaction_date__range=(s_day, e_day),
            ).aggregate(total=Sum("amount"))["total"]
            or ZERO_INR
        )
        exp = (
            ExpenseEntry.objects.filter(
                household=household,
                is_void=False,
                transaction_date__range=(s_day, e_day),
            ).aggregate(total=Sum("amount"))["total"]
            or ZERO_INR
        )
        emi = (
            LoanPayment.objects.filter(
                household=household, is_void=False, payment_date__range=(s_day, e_day)
            ).aggregate(total=Sum("amount"))["total"]
            or ZERO_INR
        )
        inv = (
            InvestmentActivity.objects.filter(
                household=household,
                is_void=False,
                activity_type__in=list(InvestmentActivity.CONTRIBUTION_TYPES),
                activity_date__range=(s_day, e_day),
            ).aggregate(total=Sum("amount"))["total"]
            or ZERO_INR
        )
        inc_d, exp_d = quantize_inr(inc), quantize_inr(exp)
        savings = quantize_inr(inc_d - exp_d)
        savings_pct = (
            quantize_inr((savings / inc_d) * Decimal("100"))
            if inc_d > ZERO_INR
            else ZERO_INR
        )
        monthly_rows.append(
            {
                "label": f"{y:04d}-{m:02d}",
                "income": inc_d,
                "expenses": exp_d,
                "savings": savings,
                "savings_percent": savings_pct,
                "emi_paid": quantize_inr(emi),
                "investment_contributions": quantize_inr(inv),
                "is_partial": e_day > today >= s_day,
            }
        )

    # Multi-year comparisons (calendar years and India April-March FYs).
    annual_rows = []
    for y in range(today.year - horizon_years + 1, today.year + 1):
        s_day, e_day = date(y, 1, 1), date(y, 12, 31)
        inc = quantize_inr(
            IncomeEntry.objects.filter(
                household=household,
                is_void=False,
                transaction_date__range=(s_day, e_day),
            ).aggregate(total=Sum("amount"))["total"]
            or ZERO_INR
        )
        exp = quantize_inr(
            ExpenseEntry.objects.filter(
                household=household,
                is_void=False,
                transaction_date__range=(s_day, e_day),
            ).aggregate(total=Sum("amount"))["total"]
            or ZERO_INR
        )
        emi = quantize_inr(
            LoanPayment.objects.filter(
                household=household, is_void=False, payment_date__range=(s_day, e_day)
            ).aggregate(total=Sum("amount"))["total"]
            or ZERO_INR
        )
        inv = quantize_inr(
            InvestmentActivity.objects.filter(
                household=household,
                is_void=False,
                activity_type__in=list(InvestmentActivity.CONTRIBUTION_TYPES),
                activity_date__range=(s_day, e_day),
            ).aggregate(total=Sum("amount"))["total"]
            or ZERO_INR
        )
        sav = quantize_inr(inc - exp)
        sav_pct = (
            quantize_inr((sav / inc) * Decimal("100")) if inc > ZERO_INR else ZERO_INR
        )
        as_of = min(e_day, today)
        cash_as_of = calculate_household_cash_summary(
            household, as_of_date=as_of
        ).active_tracked_cash
        inv_as_of = get_portfolio_summary(
            household, as_of_date=as_of
        ).total_entered_valuation
        loan_as_of = _loan_outstanding_as_of(household, as_of)
        card_as_of = _card_outstanding_as_of(household, as_of)
        net_worth_as_of = quantize_inr(cash_as_of + inv_as_of - loan_as_of - card_as_of)
        annual_rows.append(
            {
                "year": y,
                "income": inc,
                "expenses": exp,
                "savings": sav,
                "savings_percent": sav_pct,
                "emi_paid": emi,
                "investment_contributions": inv,
                "net_worth": net_worth_as_of,
                "is_partial": e_day > today >= s_day,
            }
        )

    current_fy_start = today.year if today.month >= 4 else today.year - 1
    fy_rows = []
    for fy in range(current_fy_start - horizon_years + 1, current_fy_start + 1):
        s_day, e_day = date(fy, 4, 1), date(fy + 1, 3, 31)
        inc = quantize_inr(
            IncomeEntry.objects.filter(
                household=household,
                is_void=False,
                transaction_date__range=(s_day, e_day),
            ).aggregate(total=Sum("amount"))["total"]
            or ZERO_INR
        )
        exp = quantize_inr(
            ExpenseEntry.objects.filter(
                household=household,
                is_void=False,
                transaction_date__range=(s_day, e_day),
            ).aggregate(total=Sum("amount"))["total"]
            or ZERO_INR
        )
        sav = quantize_inr(inc - exp)
        sav_pct = (
            quantize_inr((sav / inc) * Decimal("100")) if inc > ZERO_INR else ZERO_INR
        )
        fy_rows.append(
            {
                "label": f"FY {fy}-{str(fy + 1)[-2:]}",
                "start_date": s_day,
                "end_date": e_day,
                "income": inc,
                "expenses": exp,
                "savings": sav,
                "savings_percent": sav_pct,
                "is_partial": e_day > today >= s_day,
            }
        )

    # Category spending across the last 12 months.
    range_start, _ = month_bounds(*months_list[0])
    _, range_end = month_bounds(*months_list[-1])
    category_trends = [
        {
            "category_name": r["category__name"],
            "total": quantize_inr(r["total"]),
        }
        for r in ExpenseEntry.objects.filter(
            household=household,
            is_void=False,
            transaction_date__range=(range_start, range_end),
        )
        .values("category__name")
        .annotate(total=Sum("amount"))
        .order_by("-total")
        if r["total"] is not None
    ]

    return {
        "horizon_years": horizon_years,
        "monthly_rows": monthly_rows,
        "annual_rows": annual_rows,
        "fy_rows": fy_rows,
        "category_trends": category_trends,
    }


def sanitize_csv_cell(value) -> str:
    """Neutralize spreadsheet formula injection on exported CSV text cells."""
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{text}"
    return text


def export_dataset_csv(household, dataset: str) -> tuple[str, str]:
    """Export a household-scoped dataset to CSV and return (filename, content)."""
    buf = io.StringIO()
    writer = csv.writer(buf)

    if dataset == "income":
        writer.writerow(
            [
                "date",
                "amount",
                "category",
                "account",
                "received_from",
                "description",
                "notes",
                "is_void",
                "void_reason",
            ]
        )
        for row in IncomeEntry.objects.filter(household=household).select_related(
            "category", "account"
        ):
            writer.writerow(
                [
                    row.transaction_date.isoformat(),
                    str(row.amount),
                    sanitize_csv_cell(row.category.name),
                    sanitize_csv_cell(row.account.name),
                    sanitize_csv_cell(row.received_from),
                    sanitize_csv_cell(row.description),
                    sanitize_csv_cell(row.notes),
                    "1" if row.is_void else "0",
                    sanitize_csv_cell(row.void_reason),
                ]
            )
        return "household_income.csv", buf.getvalue()

    if dataset == "expenses":
        writer.writerow(
            [
                "date",
                "settlement_date",
                "amount",
                "category",
                "payment_method",
                "account",
                "credit_card",
                "merchant",
                "description",
                "receipt_reference",
                "notes",
                "is_void",
                "void_reason",
            ]
        )
        for row in ExpenseEntry.objects.filter(household=household).select_related(
            "category", "account", "credit_card"
        ):
            writer.writerow(
                [
                    row.transaction_date.isoformat(),
                    row.settlement_date.isoformat() if row.settlement_date else "",
                    str(row.amount),
                    sanitize_csv_cell(row.category.name),
                    row.payment_method,
                    sanitize_csv_cell(row.account.name if row.account else ""),
                    sanitize_csv_cell(
                        row.credit_card.nickname if row.credit_card else ""
                    ),
                    sanitize_csv_cell(row.merchant),
                    sanitize_csv_cell(row.description),
                    sanitize_csv_cell(row.receipt_reference),
                    sanitize_csv_cell(row.notes),
                    "1" if row.is_void else "0",
                    sanitize_csv_cell(row.void_reason),
                ]
            )
        return "household_expenses.csv", buf.getvalue()

    if dataset == "accounts":
        writer.writerow(
            [
                "name",
                "account_type",
                "institution",
                "masked_reference",
                "opening_balance",
                "opening_balance_date",
                "is_active",
            ]
        )
        for acct in FinancialAccount.objects.filter(household=household):
            writer.writerow(
                [
                    sanitize_csv_cell(acct.name),
                    acct.account_type,
                    sanitize_csv_cell(acct.institution_name),
                    acct.masked_reference,
                    str(acct.opening_balance),
                    acct.opening_balance_date.isoformat(),
                    "1" if acct.is_active else "0",
                ]
            )
        return "household_accounts.csv", buf.getvalue()

    raise ValidationError("Unsupported CSV export dataset.")


def export_household_json(household) -> str:
    """Export complete household-scoped financial history as precision-safe JSON."""
    payload = {
        "schema_version": "1.0",
        "exported_at": timezone.now().isoformat(),
        "currency": "INR",
        "household": {"id": household.pk, "name": household.name},
        "accounts": [
            {
                "id": a.pk,
                "name": a.name,
                "account_type": a.account_type,
                "institution_name": a.institution_name,
                "masked_reference": a.masked_reference,
                "opening_balance": str(a.opening_balance),
                "opening_balance_date": a.opening_balance_date.isoformat(),
                "is_active": a.is_active,
            }
            for a in FinancialAccount.objects.filter(household=household)
        ],
        "balance_adjustments": [
            {
                "id": adj.pk,
                "account_id": adj.account_id,
                "adjustment_date": adj.adjustment_date.isoformat(),
                "amount": str(adj.amount),
                "reason": adj.reason,
            }
            for adj in BalanceAdjustment.objects.filter(household=household)
        ],
        "categories": [
            {
                "id": c.pk,
                "name": c.name,
                "category_type": c.category_type,
                "is_active": c.is_active,
            }
            for c in Category.objects.filter(household=household)
        ],
        "income": [
            {
                "id": i.pk,
                "transaction_date": i.transaction_date.isoformat(),
                "amount": str(i.amount),
                "category_id": i.category_id,
                "account_id": i.account_id,
                "description": i.description,
                "received_from": i.received_from,
                "notes": i.notes,
                "is_void": i.is_void,
                "void_reason": i.void_reason,
            }
            for i in IncomeEntry.objects.filter(household=household)
        ],
        "expenses": [
            {
                "id": e.pk,
                "transaction_date": e.transaction_date.isoformat(),
                "settlement_date": e.settlement_date.isoformat()
                if e.settlement_date
                else None,
                "amount": str(e.amount),
                "category_id": e.category_id,
                "payment_method": e.payment_method,
                "account_id": e.account_id,
                "credit_card_id": e.credit_card_id,
                "card_statement_id": e.card_statement_id,
                "description": e.description,
                "merchant": e.merchant,
                "receipt_reference": e.receipt_reference,
                "notes": e.notes,
                "is_void": e.is_void,
                "void_reason": e.void_reason,
            }
            for e in ExpenseEntry.objects.filter(household=household)
        ],
        "budgets": [
            {
                "id": b.pk,
                "year": b.year,
                "month": b.month,
                "total_limit": str(b.total_limit),
                "alert_threshold_percent": b.alert_threshold_percent,
                "carry_forward_enabled": b.carry_forward_enabled,
                "category_limits": [
                    {
                        "category_id": lim.category_id,
                        "limit_amount": str(lim.limit_amount),
                        "carry_forward_enabled": lim.carry_forward_enabled,
                    }
                    for lim in BudgetCategoryLimit.objects.filter(budget=b)
                ],
            }
            for b in MonthlyBudget.objects.filter(household=household)
        ],
        "loans": [
            {
                "id": ln.pk,
                "name": ln.name,
                "lender_name": ln.lender_name,
                "loan_type": ln.loan_type,
                "original_principal": str(ln.original_principal),
                "current_outstanding_principal": str(ln.current_outstanding_principal),
                "annual_interest_rate": (
                    str(ln.annual_interest_rate)
                    if ln.annual_interest_rate is not None
                    else None
                ),
                "interest_rate_type": ln.interest_rate_type,
                "start_date": ln.start_date.isoformat(),
                "tenure_months": ln.tenure_months,
                "emi_amount": str(ln.emi_amount),
                "due_day": ln.due_day,
                "status": ln.status,
                "payments": [
                    {
                        "id": p.pk,
                        "payment_date": p.payment_date.isoformat(),
                        "amount": str(p.amount),
                        "principal_paid": (
                            str(p.principal_paid)
                            if p.principal_paid is not None
                            else None
                        ),
                        "interest_paid": (
                            str(p.interest_paid)
                            if p.interest_paid is not None
                            else None
                        ),
                        "is_prepayment": p.is_prepayment,
                        "is_void": p.is_void,
                    }
                    for p in LoanPayment.objects.filter(loan=ln)
                ],
                "balance_snapshots": [
                    {
                        "snapshot_date": s.snapshot_date.isoformat(),
                        "outstanding_principal": str(s.outstanding_principal),
                        "source_note": s.source_note,
                    }
                    for s in LoanBalanceSnapshot.objects.filter(loan=ln)
                ],
            }
            for ln in Loan.objects.filter(household=household)
        ],
        "credit_cards": [
            {
                "id": c.pk,
                "nickname": c.nickname,
                "issuer": c.issuer,
                "last_four": c.last_four,
                "statement_day": c.statement_day,
                "due_day": c.due_day,
                "credit_limit": (
                    str(c.credit_limit) if c.credit_limit is not None else None
                ),
                "status": c.status,
                "statements": [
                    {
                        "id": st.pk,
                        "billing_period_start": st.billing_period_start.isoformat(),
                        "billing_period_end": st.billing_period_end.isoformat(),
                        "generation_date": st.generation_date.isoformat(),
                        "due_date": st.due_date.isoformat(),
                        "total_amount_due": str(st.total_amount_due),
                        "amount_paid": str(st.amount_paid),
                        "is_itemised": st.is_itemised,
                        "status": st.status,
                    }
                    for st in CardStatement.objects.filter(card=c)
                ],
                "payments": [
                    {
                        "id": cp.pk,
                        "payment_date": cp.payment_date.isoformat(),
                        "amount": str(cp.amount),
                        "source_account_id": cp.source_account_id,
                        "statement_id": cp.statement_id,
                        "is_void": cp.is_void,
                    }
                    for cp in CardPayment.objects.filter(card=c)
                ],
            }
            for c in CreditCard.objects.filter(household=household)
        ],
        "investments": [
            {
                "id": inv.pk,
                "name": inv.name,
                "asset_type": inv.asset_type,
                "provider_name": inv.provider_name,
                "is_sip": inv.is_sip,
                "is_active": inv.is_active,
                "activities": [
                    {
                        "id": act.pk,
                        "activity_type": act.activity_type,
                        "activity_date": act.activity_date.isoformat(),
                        "amount": str(act.amount),
                        "units": str(act.units) if act.units is not None else None,
                        "realised_gain_loss": (
                            str(act.realised_gain_loss)
                            if act.realised_gain_loss is not None
                            else None
                        ),
                        "is_void": act.is_void,
                    }
                    for act in InvestmentActivity.objects.filter(investment=inv)
                ],
                "valuations": [
                    {
                        "valuation_date": v.valuation_date.isoformat(),
                        "market_value": str(v.market_value),
                        "source_note": v.source_note,
                    }
                    for v in InvestmentValuation.objects.filter(investment=inv)
                ],
            }
            for inv in InvestmentAccount.objects.filter(household=household)
        ],
    }
    return json.dumps(payload, indent=2)


@dataclass(frozen=True)
class HouseholdCsvPreviewRow:
    row_number: int
    transaction_date: date | None
    amount: Decimal | None
    category: Category | None
    account: FinancialAccount | None
    payment_method: str
    counterparty: str
    description: str
    fingerprint: str
    is_duplicate: bool
    errors: tuple[str, ...]


def preview_household_csv_import(
    *, household, dataset: str, csv_text: str
) -> list[HouseholdCsvPreviewRow]:
    """Validate household CSV import (income or expenses) with duplicate detection."""
    if dataset not in {"income", "expenses"}:
        raise ValidationError("Select income or expenses import dataset.")

    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    if not reader.fieldnames:
        raise ValidationError("CSV is empty or missing headers.")
    headers = {h.strip().lower() for h in reader.fieldnames if h}
    required = {"date", "amount", "category"}
    missing = sorted(required - headers)
    if missing:
        raise ValidationError(f"Missing required CSV column(s): {', '.join(missing)}.")

    cat_type = (
        Category.CategoryType.INCOME
        if dataset == "income"
        else Category.CategoryType.EXPENSE
    )
    categories_map = {
        c.name.strip().lower(): c
        for c in household.categories.filter(category_type=cat_type, is_active=True)
    }
    accounts_map = {
        a.name.strip().lower(): a
        for a in household.financial_accounts.filter(is_active=True)
    }

    if dataset == "income":
        existing_fps = set(
            IncomeEntry.objects.filter(household=household, is_void=False)
            .exclude(import_fingerprint="")
            .values_list("import_fingerprint", flat=True)
        )
    else:
        existing_fps = set(
            ExpenseEntry.objects.filter(household=household, is_void=False)
            .exclude(import_fingerprint="")
            .values_list("import_fingerprint", flat=True)
        )

    valid_methods = {c[0] for c in ExpenseEntry.PaymentMethod.choices}
    rows: list[HouseholdCsvPreviewRow] = []
    seen: set[str] = set()

    for idx, raw_row in enumerate(reader, start=2):
        norm = {
            (k.strip().lower() if k else ""): (v.strip() if v else "")
            for k, v in raw_row.items()
        }
        errs: list[str] = []

        t_date = parse_date_param(norm.get("date"))
        if t_date is None:
            errs.append("Invalid date (YYYY-MM-DD).")

        amt: Decimal | None = None
        try:
            amt = quantize_inr(Decimal(norm.get("amount", "")))
            if amt <= ZERO_INR:
                errs.append("Amount must be greater than zero.")
        except (InvalidOperation, ValueError):
            errs.append("Invalid numeric amount.")

        cat_name = norm.get("category", "")
        category = categories_map.get(cat_name.lower())
        if category is None:
            errs.append(f"Unknown active category '{cat_name}'.")

        acct_name = norm.get("account", "")
        account = accounts_map.get(acct_name.lower()) if acct_name else None
        if acct_name and account is None:
            errs.append(f"Unknown active account '{acct_name}'.")

        payment_method = norm.get("payment_method", "").upper()
        if dataset == "income":
            if account is None:
                errs.append("Receiving account is required for income.")
            counterparty = norm.get("received_from", "")[:200]
        else:
            if not payment_method:
                payment_method = ExpenseEntry.PaymentMethod.CASH
            if payment_method not in valid_methods:
                errs.append(f"Invalid payment_method '{payment_method}'.")
            elif (
                payment_method == ExpenseEntry.PaymentMethod.CREDIT_CARD
                and account is not None
            ):
                errs.append("Credit card expenses cannot link to a cash/bank account.")
            elif (
                payment_method in ExpenseEntry.CASH_ACCOUNT_REQUIRED_METHODS
                and account is None
            ):
                errs.append("Cash/bank expenses require a valid active account.")
            counterparty = norm.get("merchant", "")[:200]

        description = norm.get("description", "")[:200]
        fp = ""
        is_dup = False
        if t_date and amt and amt > ZERO_INR:
            fp = hashlib.sha256(
                "|".join(
                    [
                        dataset,
                        str(household.id),
                        t_date.isoformat(),
                        str(amt),
                        cat_name.lower(),
                        acct_name.lower(),
                        payment_method,
                        counterparty.lower(),
                        description.lower(),
                    ]
                ).encode("utf-8")
            ).hexdigest()
            if fp in existing_fps or fp in seen:
                is_dup = True
            seen.add(fp)

        rows.append(
            HouseholdCsvPreviewRow(
                row_number=idx,
                transaction_date=t_date,
                amount=amt,
                category=category,
                account=account,
                payment_method=payment_method,
                counterparty=counterparty,
                description=description,
                fingerprint=fp,
                is_duplicate=is_dup,
                errors=tuple(errs),
            )
        )
    return rows


@transaction.atomic
def commit_household_csv_import(
    *,
    household,
    actor,
    dataset: str,
    csv_text: str,
    allow_duplicates: bool = False,
) -> int:
    rows = preview_household_csv_import(
        household=household, dataset=dataset, csv_text=csv_text
    )
    invalid = [r for r in rows if r.errors]
    if invalid:
        raise ValidationError(
            f"Import aborted: {len(invalid)} row(s) contain validation errors."
        )
    dups = [r for r in rows if r.is_duplicate]
    if dups and not allow_duplicates:
        raise ValidationError(
            f"{len(dups)} potential duplicate row(s) detected; confirm duplicates "
            "before importing."
        )

    for r in rows:
        if dataset == "income":
            entry = IncomeEntry(
                household=household,
                transaction_date=r.transaction_date,
                amount=r.amount,
                category=r.category,
                account=r.account,
                received_from=r.counterparty,
                description=r.description,
                import_fingerprint=r.fingerprint,
                created_by=actor,
                updated_by=actor,
            )
        else:
            entry = ExpenseEntry(
                household=household,
                transaction_date=r.transaction_date,
                amount=r.amount,
                category=r.category,
                account=r.account,
                payment_method=r.payment_method,
                merchant=r.counterparty,
                description=r.description,
                import_fingerprint=r.fingerprint,
                created_by=actor,
                updated_by=actor,
            )
        entry.full_clean()
        entry.save()

    AuditEvent.objects.create(
        household=household,
        actor=actor,
        action=f"csv_import.{dataset}",
        model_label="reports.ReminderDismissal",
        object_id=str(household.pk),
        metadata={"imported_count": len(rows)},
    )
    return len(rows)
