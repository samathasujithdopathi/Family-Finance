from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum

from core.models import AuditEvent
from finance_accounts.services import ZERO_INR, quantize_inr

from .models import InvestmentAccount, InvestmentActivity, InvestmentValuation


@transaction.atomic
def save_investment_account(
    *, household, actor, form, instance: InvestmentAccount | None = None
) -> InvestmentAccount:
    is_new = instance is None
    inv = form.save(commit=False)
    inv.household = household
    if is_new:
        inv.created_by = actor
    else:
        inv.created_by = instance.created_by
    inv.updated_by = actor
    inv.full_clean()
    inv.save()
    AuditEvent.objects.create(
        household=household,
        actor=actor,
        action="investment_account.create" if is_new else "investment_account.update",
        model_label="investments.InvestmentAccount",
        object_id=str(inv.pk),
        metadata={
            "asset_type": inv.asset_type,
            "is_sip": inv.is_sip,
            "is_active": inv.is_active,
        },
    )
    return inv


@transaction.atomic
def record_investment_activity(
    *,
    household,
    actor,
    investment: InvestmentAccount,
    form,
) -> InvestmentActivity:
    if investment.household_id != household.id:
        raise ValidationError("Investment does not belong to this household.")
    act = form.save(commit=False)
    act.household = household
    act.investment = investment
    act.created_by = actor
    act.updated_by = actor
    act.full_clean()
    act.save()
    AuditEvent.objects.create(
        household=household,
        actor=actor,
        action="investment_activity.create",
        model_label="investments.InvestmentActivity",
        object_id=str(act.pk),
        metadata={
            "investment_id": investment.pk,
            "activity_type": act.activity_type,
            "activity_date": act.activity_date.isoformat(),
        },
    )
    return act


@transaction.atomic
def void_investment_activity(
    *, household, actor, activity: InvestmentActivity, reason: str
) -> InvestmentActivity:
    if activity.household_id != household.id:
        raise ValidationError("Activity does not belong to this household.")
    if activity.is_void:
        raise ValidationError("This investment activity is already voided.")
    cleaned_reason = (reason or "").strip()
    if not cleaned_reason:
        raise ValidationError("A void reason is required.")

    activity.is_void = True
    activity.void_reason = cleaned_reason
    activity.updated_by = actor
    activity.save(update_fields=["is_void", "void_reason", "updated_by", "updated_at"])

    AuditEvent.objects.create(
        household=household,
        actor=actor,
        action="investment_activity.void",
        model_label="investments.InvestmentActivity",
        object_id=str(activity.pk),
        metadata={
            "investment_id": activity.investment_id,
            "void_reason_recorded": True,
        },
    )
    return activity


@transaction.atomic
def record_investment_valuation(
    *,
    household,
    actor,
    investment: InvestmentAccount,
    valuation_date: date,
    market_value: Decimal,
    units: Decimal | None,
    unit_price: Decimal | None,
    source_note: str,
) -> InvestmentValuation:
    if investment.household_id != household.id:
        raise ValidationError("Investment does not belong to this household.")
    val = InvestmentValuation(
        household=household,
        investment=investment,
        valuation_date=valuation_date,
        market_value=quantize_inr(market_value),
        units=units,
        unit_price=unit_price,
        source_note=source_note,
        created_by=actor,
    )
    val.full_clean()
    val.save()
    AuditEvent.objects.create(
        household=household,
        actor=actor,
        action="investment_valuation.create",
        model_label="investments.InvestmentValuation",
        object_id=str(val.pk),
        metadata={
            "investment_id": investment.pk,
            "valuation_date": val.valuation_date.isoformat(),
        },
    )
    return val


@dataclass(frozen=True)
class InvestmentSummary:
    investment: InvestmentAccount
    contributions: Decimal
    withdrawals: Decimal
    dividends_interest: Decimal
    fees: Decimal
    net_contributions: Decimal
    realised_gain_loss: Decimal
    latest_valuation: InvestmentValuation | None
    unrealised_gain_loss: Decimal | None


@dataclass(frozen=True)
class PortfolioSummary:
    summaries: tuple[InvestmentSummary, ...]
    total_contributions: Decimal
    total_withdrawals: Decimal
    net_contributions: Decimal
    total_dividends_interest: Decimal
    total_fees: Decimal
    total_realised_gain_loss: Decimal
    total_entered_valuation: Decimal
    total_unrealised_gain_loss: Decimal | None
    valued_count: int
    unvalued_count: int
    annual_contributions: list[dict]
    asset_allocation: list[dict]


def calculate_investment_summary(
    investment: InvestmentAccount, *, as_of_date: date | None = None
) -> InvestmentSummary:
    """
    Calculate contribution/withdrawal cost basis and simple manual gain/loss.

    Note: unrealised_gain_loss = latest manually entered valuation - net_contributions.
    This is a simple point-in-time difference, not a time-weighted return.
    """
    acts = investment.activities.filter(is_void=False)
    vals = investment.valuations.all()
    if as_of_date is not None:
        acts = acts.filter(activity_date__lte=as_of_date)
        vals = vals.filter(valuation_date__lte=as_of_date)

    totals_by_type = {
        row["activity_type"]: quantize_inr(row["total"])
        for row in acts.values("activity_type").annotate(total=Sum("amount"))
        if row["total"] is not None
    }
    contributions = quantize_inr(
        totals_by_type.get(InvestmentActivity.ActivityType.CONTRIBUTION, ZERO_INR)
        + totals_by_type.get(InvestmentActivity.ActivityType.PURCHASE, ZERO_INR)
    )
    withdrawals = totals_by_type.get(
        InvestmentActivity.ActivityType.WITHDRAWAL, ZERO_INR
    )
    dividends = totals_by_type.get(
        InvestmentActivity.ActivityType.DIVIDEND_INTEREST, ZERO_INR
    )
    fees = totals_by_type.get(InvestmentActivity.ActivityType.FEE, ZERO_INR)
    net_contributions = quantize_inr(contributions - withdrawals)

    raw_realised = acts.aggregate(total=Sum("realised_gain_loss"))["total"]
    realised = quantize_inr(raw_realised) if raw_realised is not None else ZERO_INR

    latest_val = vals.order_by("-valuation_date", "-pk").first()
    unrealised = (
        quantize_inr(latest_val.market_value - net_contributions)
        if latest_val is not None
        else None
    )
    return InvestmentSummary(
        investment=investment,
        contributions=contributions,
        withdrawals=withdrawals,
        dividends_interest=dividends,
        fees=fees,
        net_contributions=net_contributions,
        realised_gain_loss=realised,
        latest_valuation=latest_val,
        unrealised_gain_loss=unrealised,
    )


def get_portfolio_summary(
    household, *, as_of_date: date | None = None
) -> PortfolioSummary:
    """Build household portfolio summary, annual contributions, and asset allocation."""
    accounts = list(
        InvestmentAccount.objects.filter(household=household).order_by(
            "-is_active", "name"
        )
    )
    summaries = tuple(
        calculate_investment_summary(inv, as_of_date=as_of_date) for inv in accounts
    )

    total_contrib = quantize_inr(sum((s.contributions for s in summaries), ZERO_INR))
    total_withdraw = quantize_inr(sum((s.withdrawals for s in summaries), ZERO_INR))
    net_contrib = quantize_inr(total_contrib - total_withdraw)
    total_div = quantize_inr(sum((s.dividends_interest for s in summaries), ZERO_INR))
    total_fees = quantize_inr(sum((s.fees for s in summaries), ZERO_INR))
    total_realised = quantize_inr(
        sum((s.realised_gain_loss for s in summaries), ZERO_INR)
    )

    valued = [s for s in summaries if s.latest_valuation is not None]
    unvalued_count = len(summaries) - len(valued)
    total_val = quantize_inr(
        sum((s.latest_valuation.market_value for s in valued), ZERO_INR)
    )
    if valued:
        valued_net = quantize_inr(sum((s.net_contributions for s in valued), ZERO_INR))
        total_unrealised = quantize_inr(total_val - valued_net)
    else:
        total_unrealised = None

    # Annual contributions (calendar year).
    acts_qs = InvestmentActivity.objects.filter(
        household=household,
        is_void=False,
        activity_type__in=list(InvestmentActivity.CONTRIBUTION_TYPES),
    )
    if as_of_date is not None:
        acts_qs = acts_qs.filter(activity_date__lte=as_of_date)
    annual_map: dict[int, Decimal] = defaultdict(lambda: ZERO_INR)
    for row in acts_qs.values("activity_date__year").annotate(total=Sum("amount")):
        if row["total"] is not None:
            annual_map[row["activity_date__year"]] = quantize_inr(
                annual_map[row["activity_date__year"]] + quantize_inr(row["total"])
            )
    annual_contributions = [
        {"year": yr, "total": annual_map[yr]}
        for yr in sorted(annual_map.keys(), reverse=True)
    ]

    # Asset allocation (manual valuation if entered, else net contributions).
    alloc_map: dict[str, dict] = {}
    for s in summaries:
        key = s.investment.get_asset_type_display()
        basis = (
            s.latest_valuation.market_value
            if s.latest_valuation is not None
            else max(s.net_contributions, ZERO_INR)
        )
        entry = alloc_map.setdefault(
            key,
            {
                "asset_type": key,
                "net_contributions": ZERO_INR,
                "latest_valuation": ZERO_INR,
                "allocation_basis": ZERO_INR,
            },
        )
        entry["net_contributions"] = quantize_inr(
            entry["net_contributions"] + s.net_contributions
        )
        if s.latest_valuation is not None:
            entry["latest_valuation"] = quantize_inr(
                entry["latest_valuation"] + s.latest_valuation.market_value
            )
        entry["allocation_basis"] = quantize_inr(entry["allocation_basis"] + basis)

    total_alloc = quantize_inr(
        sum((item["allocation_basis"] for item in alloc_map.values()), ZERO_INR)
    )
    allocation_rows = []
    for item in sorted(
        alloc_map.values(), key=lambda x: x["allocation_basis"], reverse=True
    ):
        pct = (
            quantize_inr((item["allocation_basis"] / total_alloc) * Decimal("100"))
            if total_alloc > ZERO_INR
            else ZERO_INR
        )
        item["share_percent"] = pct
        allocation_rows.append(item)

    return PortfolioSummary(
        summaries=summaries,
        total_contributions=total_contrib,
        total_withdrawals=total_withdraw,
        net_contributions=net_contrib,
        total_dividends_interest=total_div,
        total_fees=total_fees,
        total_realised_gain_loss=total_realised,
        total_entered_valuation=total_val,
        total_unrealised_gain_loss=total_unrealised,
        valued_count=len(valued),
        unvalued_count=unvalued_count,
        annual_contributions=annual_contributions,
        asset_allocation=allocation_rows,
    )
