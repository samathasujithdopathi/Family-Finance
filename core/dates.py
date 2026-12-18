import calendar
from datetime import date

from django.utils import timezone


def parse_month_param(raw: str | None) -> tuple[int, int] | None:
    """Parse YYYY-MM strictly; return (year, month) or None if invalid."""
    if not raw:
        return None
    parts = raw.strip().split("-", 1)
    if len(parts) != 2:
        return None
    try:
        year = int(parts[0])
        month = int(parts[1])
    except ValueError:
        return None
    if not (1900 <= year <= 2200 and 1 <= month <= 12):
        return None
    return year, month


def parse_date_param(raw: str | None) -> date | None:
    """Parse YYYY-MM-DD strictly; return date or None if invalid."""
    if not raw:
        return None
    try:
        return date.fromisoformat(raw.strip())
    except ValueError:
        return None


def month_bounds(year: int, month: int) -> tuple[date, date]:
    """Return inclusive (first_day, last_day) for the given year and month."""
    _, last_day = calendar.monthrange(year, month)
    return date(year, month, 1), date(year, month, last_day)


def clamp_due_date(year: int, month: int, due_day: int) -> date:
    """Return a valid date clamping day (1-31) to the month's last day."""
    _, last_day = calendar.monthrange(year, month)
    return date(year, month, min(due_day, last_day))


def resolve_selected_month(raw: str | None) -> tuple[int, int, bool]:
    """Resolve YYYY-MM or default to local Asia/Kolkata current month."""
    parsed = parse_month_param(raw)
    if parsed is not None:
        return parsed[0], parsed[1], False
    today = timezone.localdate()
    return today.year, today.month, bool(raw and raw.strip())
