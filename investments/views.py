from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render

from core.access import get_household_object, household_member_required

from .forms import (
    InvestmentAccountForm,
    InvestmentActivityForm,
    InvestmentValuationForm,
)
from .models import InvestmentAccount, InvestmentActivity
from .services import (
    calculate_investment_summary,
    get_portfolio_summary,
    record_investment_activity,
    record_investment_valuation,
    save_investment_account,
    void_investment_activity,
)


@household_member_required
def investment_list(request):
    membership = request.household_membership
    portfolio = get_portfolio_summary(membership.household)
    return render(
        request,
        "investments/list.html",
        {"portfolio": portfolio},
    )


@household_member_required
def investment_edit(request, pk=None):
    membership = request.household_membership
    inv = get_household_object(request.user, InvestmentAccount, pk=pk) if pk else None
    form = InvestmentAccountForm(
        request.POST or None, instance=inv, household=membership.household
    )
    if request.method == "POST" and form.is_valid():
        saved = save_investment_account(
            household=membership.household,
            actor=request.user,
            form=form,
            instance=inv,
        )
        messages.success(
            request,
            f"Investment '{saved.name}' updated."
            if inv
            else f"Investment '{saved.name}' added.",
        )
        return redirect("investment_detail", pk=saved.pk)
    return render(request, "investments/form.html", {"form": form, "investment": inv})


@household_member_required
def investment_detail(request, pk):
    membership = request.household_membership
    inv = get_household_object(request.user, InvestmentAccount, pk=pk)
    summary = calculate_investment_summary(inv)
    activities = inv.activities.select_related("source_account", "created_by").order_by(
        "-activity_date", "-pk"
    )
    valuations = inv.valuations.select_related("created_by").order_by(
        "-valuation_date", "-pk"
    )
    activity_form = InvestmentActivityForm(
        household=membership.household, investment=inv, auto_id="id_act_%s"
    )
    valuation_form = InvestmentValuationForm(
        household=membership.household, investment=inv, auto_id="id_val_%s"
    )
    return render(
        request,
        "investments/detail.html",
        {
            "investment": inv,
            "summary": summary,
            "activities": activities,
            "valuations": valuations,
            "activity_form": activity_form,
            "valuation_form": valuation_form,
        },
    )


@household_member_required
def investment_record_activity(request, pk):
    membership = request.household_membership
    inv = get_household_object(request.user, InvestmentAccount, pk=pk)
    if request.method != "POST":
        return redirect("investment_detail", pk=inv.pk)
    form = InvestmentActivityForm(
        request.POST, household=membership.household, investment=inv
    )
    if form.is_valid():
        try:
            record_investment_activity(
                household=membership.household,
                actor=request.user,
                investment=inv,
                form=form,
            )
            messages.success(request, "Investment transaction recorded.")
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
    else:
        for errs in form.errors.values():
            for err in errs:
                messages.error(request, err)
    return redirect("investment_detail", pk=inv.pk)


@household_member_required
def investment_activity_void(request, pk):
    membership = request.household_membership
    activity = get_household_object(request.user, InvestmentActivity, pk=pk)
    if activity.is_void:
        messages.info(request, "This investment activity is already voided.")
        return redirect("investment_detail", pk=activity.investment_id)
    if request.method == "POST":
        reason = request.POST.get("reason", "")
        try:
            void_investment_activity(
                household=membership.household,
                actor=request.user,
                activity=activity,
                reason=reason,
            )
            messages.success(request, "Investment activity voided.")
            return redirect("investment_detail", pk=activity.investment_id)
        except ValidationError as exc:
            return render(
                request,
                "investments/activity_void.html",
                {"activity": activity, "error": " ".join(exc.messages)},
            )
    return render(request, "investments/activity_void.html", {"activity": activity})


@household_member_required
def investment_record_valuation(request, pk):
    membership = request.household_membership
    inv = get_household_object(request.user, InvestmentAccount, pk=pk)
    if request.method != "POST":
        return redirect("investment_detail", pk=inv.pk)
    form = InvestmentValuationForm(
        request.POST, household=membership.household, investment=inv
    )
    if form.is_valid():
        record_investment_valuation(
            household=membership.household,
            actor=request.user,
            investment=inv,
            valuation_date=form.cleaned_data["valuation_date"],
            market_value=form.cleaned_data["market_value"],
            units=form.cleaned_data["units"],
            unit_price=form.cleaned_data["unit_price"],
            source_note=form.cleaned_data["source_note"],
        )
        messages.success(request, "Manual valuation snapshot saved.")
    else:
        for errs in form.errors.values():
            for err in errs:
                messages.error(request, err)
    return redirect("investment_detail", pk=inv.pk)
