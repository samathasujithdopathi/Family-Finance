import csv
import hashlib
import io
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from core.dates import clamp_due_date, month_bounds, parse_date_param
from core.models import AuditEvent
from expenses.models import ExpenseEntry
from finance_accounts.models import Category
from finance_accounts.services import ZERO_INR, quantize_inr

from .models import CardPayment, CardStatement, CreditCard


def compute_cycle_dates(
    card: CreditCard, period_end_year: int, period_end_month: int
) -> tuple[date, date, date, date]:
    """
    Compute (period_start, period_end, generation_date, due_date) from card cycle rules.

    Safe across 28/29/30/31 month ends and leap years.
    """
    period_end = clamp_due_date(period_end_year, period_end_month, card.statement_day)
    if period_end_month == 1:
        prev_year, prev_month = period_end_year - 1, 12
    else:
        prev_year, prev_month = period_end_year, period_end_month - 1
    prev_end = clamp_due_date(prev_year, prev_month, card.statement_day)
    period_start = prev_end + timedelta(days=1)
    generation_date = period_end

    if card.due_day >= card.statement_day:
        due_date = clamp_due_date(period_end_year, period_end_month, card.due_day)
        if due_date < generation_date:
            due_date = generation_date
    else:
        if period_end_month == 12:
            due_year, due_month = period_end_year + 1, 1
        else:
            due_year, due_month = period_end_year, period_end_month + 1
        due_date = clamp_due_date(due_year, due_month, card.due_day)

    return period_start, period_end, generation_date, due_date


@transaction.atomic
def save_credit_card(*, household, actor, form, instance: CreditCard | None = None):
    is_new = instance is None
    card = form.save(commit=False)
    card.household = household
    if is_new:
        card.created_by = actor
    else:
        card.created_by = instance.created_by
    card.updated_by = actor
    card.full_clean()
    card.save()
    AuditEvent.objects.create(
        household=household,
        actor=actor,
        action="credit_card.create" if is_new else "credit_card.update",
        model_label="cards.CreditCard",
        object_id=str(card.pk),
        metadata={
            "last_four": card.last_four,
            "status": card.status,
            "changed_fields": list(form.changed_data) if not is_new else [],
        },
    )
    return card


def _recompute_statement_status(statement: CardStatement) -> None:
    paid = (
        statement.payments.filter(is_void=False).aggregate(total=Sum("amount"))["total"]
        or ZERO_INR
    )
    statement.amount_paid = quantize_inr(paid)
    today = timezone.localdate()
    if statement.amount_paid >= statement.total_amount_due:
        statement.status = CardStatement.Status.PAID
    elif statement.due_date < today:
        statement.status = CardStatement.Status.OVERDUE
    elif statement.amount_paid > ZERO_INR:
        statement.status = CardStatement.Status.PARTIAL
    else:
        statement.status = CardStatement.Status.GENERATED
    statement.save(update_fields=["amount_paid", "status", "updated_at"])


@transaction.atomic
def save_card_statement(
    *, household, actor, card: CreditCard, form, instance: CardStatement | None = None
) -> CardStatement:
    if card.household_id != household.id:
        raise ValidationError("Card does not belong to this household.")
    is_new = instance is None
    stmt = form.save(commit=False)
    stmt.household = household
    stmt.card = card
    if is_new:
        stmt.created_by = actor
    else:
        stmt.created_by = instance.created_by
    stmt.updated_by = actor
    stmt.full_clean()
    stmt.save()
    _recompute_statement_status(stmt)

    # Link unbilled card expenses falling inside this statement period when itemised.
    if stmt.is_itemised:
        ExpenseEntry.objects.filter(
            household=household,
            credit_card=card,
            card_statement__isnull=True,
            is_void=False,
            transaction_date__range=(
                stmt.billing_period_start,
                stmt.billing_period_end,
            ),
        ).update(card_statement=stmt)

    AuditEvent.objects.create(
        household=household,
        actor=actor,
        action="card_statement.create" if is_new else "card_statement.update",
        model_label="cards.CardStatement",
        object_id=str(stmt.pk),
        metadata={
            "card_id": card.pk,
            "generation_date": stmt.generation_date.isoformat(),
            "due_date": stmt.due_date.isoformat(),
            "is_itemised": stmt.is_itemised,
        },
    )
    return stmt


@transaction.atomic
def record_card_payment(
    *,
    household,
    actor,
    card: CreditCard,
    statement: CardStatement | None,
    payment_date: date,
    amount: Decimal,
    source_account,
    reference: str = "",
    notes: str = "",
) -> CardPayment:
    """
    Record a credit-card bill settlement.

    This reduces the source bank/cash account tracked cash and lowers card
    statement due, and NEVER creates an ExpenseEntry (prevents double-counting).
    """
    if card.household_id != household.id:
        raise ValidationError("Credit card does not belong to this household.")
    if statement is not None and statement.card_id != card.pk:
        raise ValidationError("Statement does not belong to the selected card.")
    if source_account.household_id != household.id:
        raise ValidationError("Source account does not belong to this household.")

    payment = CardPayment(
        household=household,
        card=card,
        statement=statement,
        payment_date=payment_date,
        amount=quantize_inr(amount),
        source_account=source_account,
        reference=reference,
        notes=notes,
        created_by=actor,
        updated_by=actor,
    )
    payment.full_clean()
    payment.save()

    if statement is not None:
        _recompute_statement_status(statement)

    AuditEvent.objects.create(
        household=household,
        actor=actor,
        action="card_payment.create",
        model_label="cards.CardPayment",
        object_id=str(payment.pk),
        metadata={
            "card_id": card.pk,
            "statement_id": statement.pk if statement else None,
            "payment_date": payment.payment_date.isoformat(),
        },
    )
    return payment


@transaction.atomic
def void_card_payment(
    *, household, actor, payment: CardPayment, reason: str
) -> CardPayment:
    if payment.household_id != household.id:
        raise ValidationError("Payment does not belong to this household.")
    if payment.is_void:
        raise ValidationError("This card payment is already voided.")
    cleaned_reason = (reason or "").strip()
    if not cleaned_reason:
        raise ValidationError("A void reason is required.")

    payment.is_void = True
    payment.void_reason = cleaned_reason
    payment.updated_by = actor
    payment.save(update_fields=["is_void", "void_reason", "updated_by", "updated_at"])

    if payment.statement_id is not None:
        _recompute_statement_status(payment.statement)

    AuditEvent.objects.create(
        household=household,
        actor=actor,
        action="card_payment.void",
        model_label="cards.CardPayment",
        object_id=str(payment.pk),
        metadata={"card_id": payment.card_id, "void_reason_recorded": True},
    )
    return payment


@dataclass(frozen=True)
class CardBalanceSummary:
    card: CreditCard
    statement_due: Decimal
    unbilled_spend: Decimal
    unallocated_payments: Decimal
    outstanding_balance: Decimal


def calculate_card_balance(card: CreditCard) -> CardBalanceSummary:
    """Calculate statement due + unbilled purchases - unallocated payments."""
    stmt_due = ZERO_INR
    for stmt in card.statements.all():
        stmt_due = quantize_inr(stmt_due + stmt.remaining_due)

    raw_unbilled = ExpenseEntry.objects.filter(
        household=card.household,
        credit_card=card,
        card_statement__isnull=True,
        is_void=False,
    ).aggregate(total=Sum("amount"))["total"]
    unbilled = quantize_inr(raw_unbilled) if raw_unbilled is not None else ZERO_INR

    raw_unalloc = card.payments.filter(is_void=False, statement__isnull=True).aggregate(
        total=Sum("amount")
    )["total"]
    unallocated = quantize_inr(raw_unalloc) if raw_unalloc is not None else ZERO_INR

    outstanding = quantize_inr(max(stmt_due + unbilled - unallocated, ZERO_INR))
    return CardBalanceSummary(
        card=card,
        statement_due=stmt_due,
        unbilled_spend=unbilled,
        unallocated_payments=unallocated,
        outstanding_balance=outstanding,
    )


def get_monthly_card_spending_report(household, year: int, month: int) -> dict:
    """Summarize monthly credit-card purchases (not payments) by card and category."""
    start_day, end_day = month_bounds(year, month)
    qs = ExpenseEntry.objects.filter(
        household=household,
        is_void=False,
        payment_method=ExpenseEntry.PaymentMethod.CREDIT_CARD,
        transaction_date__range=(start_day, end_day),
    )
    raw_total = qs.aggregate(total=Sum("amount"))["total"]
    total_spend = quantize_inr(raw_total) if raw_total is not None else ZERO_INR
    by_card = [
        {
            "card_id": row["credit_card_id"],
            "card_name": row["credit_card__nickname"] or "Unassigned card",
            "total": quantize_inr(row["total"]),
        }
        for row in qs.values("credit_card_id", "credit_card__nickname")
        .annotate(total=Sum("amount"))
        .order_by("-total")
        if row["total"] is not None
    ]
    by_category = [
        {
            "category_name": row["category__name"],
            "total": quantize_inr(row["total"]),
        }
        for row in qs.values("category__name")
        .annotate(total=Sum("amount"))
        .order_by("-total")
        if row["total"] is not None
    ]
    unitemised_statements = list(
        CardStatement.objects.filter(
            household=household,
            is_itemised=False,
            generation_date__range=(start_day, end_day),
        ).select_related("card")
    )
    return {
        "selected_month": f"{year:04d}-{month:02d}",
        "total_spend": total_spend,
        "by_card": by_card,
        "by_category": by_category,
        "unitemised_statements": unitemised_statements,
    }


def compute_card_expense_fingerprint(
    *,
    household_id: int,
    card_id: int,
    transaction_date: date,
    amount: Decimal,
    merchant: str,
    description: str,
) -> str:
    payload = "|".join(
        [
            str(household_id),
            str(card_id),
            transaction_date.isoformat(),
            str(quantize_inr(amount)),
            merchant.strip().lower(),
            description.strip().lower(),
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class CardCsvPreviewRow:
    row_number: int
    transaction_date: date | None
    amount: Decimal | None
    category: Category | None
    merchant: str
    description: str
    fingerprint: str
    is_duplicate: bool
    errors: tuple[str, ...]


def preview_card_csv_import(
    *, household, card: CreditCard, csv_text: str
) -> list[CardCsvPreviewRow]:
    """
    Parse and validate credit-card transaction CSV rows without saving.

    Required CSV columns: date, amount, category. Optional: merchant, description.
    """
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    if not reader.fieldnames:
        raise ValidationError("CSV file is empty or missing a header row.")

    normalized_headers = {h.strip().lower() for h in reader.fieldnames if h}
    required = {"date", "amount", "category"}
    missing = sorted(required - normalized_headers)
    if missing:
        raise ValidationError(f"Missing required CSV column(s): {', '.join(missing)}.")

    categories_by_name = {
        c.name.strip().lower(): c
        for c in household.categories.filter(
            category_type=Category.CategoryType.EXPENSE, is_active=True
        )
    }
    existing_fps = set(
        ExpenseEntry.objects.filter(
            household=household,
            credit_card=card,
            is_void=False,
        )
        .exclude(import_fingerprint="")
        .values_list("import_fingerprint", flat=True)
    )

    rows: list[CardCsvPreviewRow] = []
    seen_in_file: set[str] = set()
    for idx, raw_row in enumerate(reader, start=2):
        norm = {
            (k.strip().lower() if k else ""): (v.strip() if v else "")
            for k, v in raw_row.items()
        }
        row_errors: list[str] = []

        parsed_date = parse_date_param(norm.get("date"))
        if parsed_date is None:
            row_errors.append("Invalid date (expected YYYY-MM-DD).")

        parsed_amount: Decimal | None = None
        try:
            parsed_amount = quantize_inr(Decimal(norm.get("amount", "")))
            if parsed_amount <= ZERO_INR:
                row_errors.append("Amount must be greater than zero.")
        except (InvalidOperation, ValueError):
            row_errors.append("Invalid numeric amount.")

        cat_name = norm.get("category", "")
        category = categories_by_name.get(cat_name.lower())
        if category is None:
            row_errors.append(f"Unknown active expense category '{cat_name}'.")

        merchant = norm.get("merchant", "")[:200]
        description = norm.get("description", "")[:200]

        fingerprint = ""
        is_duplicate = False
        if parsed_date and parsed_amount and parsed_amount > ZERO_INR:
            fingerprint = compute_card_expense_fingerprint(
                household_id=household.id,
                card_id=card.pk,
                transaction_date=parsed_date,
                amount=parsed_amount,
                merchant=merchant,
                description=description,
            )
            if fingerprint in existing_fps or fingerprint in seen_in_file:
                is_duplicate = True
            seen_in_file.add(fingerprint)

        rows.append(
            CardCsvPreviewRow(
                row_number=idx,
                transaction_date=parsed_date,
                amount=parsed_amount,
                category=category,
                merchant=merchant,
                description=description,
                fingerprint=fingerprint,
                is_duplicate=is_duplicate,
                errors=tuple(row_errors),
            )
        )
    return rows


@transaction.atomic
def commit_card_csv_import(
    *,
    household,
    actor,
    card: CreditCard,
    statement: CardStatement | None,
    csv_text: str,
    allow_duplicates: bool = False,
) -> int:
    """Validate and commit card CSV rows atomically as ExpenseEntry items."""
    if card.household_id != household.id:
        raise ValidationError("Card does not belong to this household.")
    if statement is not None and statement.card_id != card.pk:
        raise ValidationError("Statement does not belong to this card.")

    preview_rows = preview_card_csv_import(
        household=household, card=card, csv_text=csv_text
    )
    invalid = [r for r in preview_rows if r.errors]
    if invalid:
        raise ValidationError(
            f"Import aborted: {len(invalid)} row(s) contain validation errors."
        )
    duplicates = [r for r in preview_rows if r.is_duplicate]
    if duplicates and not allow_duplicates:
        raise ValidationError(
            f"{len(duplicates)} potential duplicate row(s) detected; confirm "
            "duplicates before importing."
        )

    created_count = 0
    for row in preview_rows:
        entry = ExpenseEntry(
            household=household,
            transaction_date=row.transaction_date,
            amount=row.amount,
            category=row.category,
            account=None,
            payment_method=ExpenseEntry.PaymentMethod.CREDIT_CARD,
            credit_card=card,
            card_statement=statement,
            merchant=row.merchant,
            description=row.description,
            import_fingerprint=row.fingerprint,
            created_by=actor,
            updated_by=actor,
        )
        entry.full_clean()
        entry.save()
        created_count += 1

    AuditEvent.objects.create(
        household=household,
        actor=actor,
        action="card_csv.import",
        model_label="cards.CreditCard",
        object_id=str(card.pk),
        metadata={"imported_count": created_count},
    )
    return created_count
