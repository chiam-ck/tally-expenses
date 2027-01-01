"""Read-only cash scenarios, separate from the posted ledger."""
from datetime import date, timedelta
from calendar import monthrange
from decimal import Decimal, InvalidOperation

DEFAULT_PAYDAY_DAY = 25
DEFAULT_DAILY_SPEND = Decimal("125.00")
MAX_FORECAST_DAYS = 90
CENTS = Decimal("0.01")


def parse_daily_spend(value: str) -> Decimal:
    """Reject non-finite, negative, overly precise and unbounded inputs."""
    try:
        amount = Decimal(value)
        if not amount.is_finite() or not 0 <= amount <= 100000 or amount != amount.quantize(CENTS):
            raise ValueError
        return amount.quantize(CENTS)
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError("Daily spend must be between S$0 and S$100,000 (up to two decimals).") from None


def validate_payday_day(day: int) -> int:
    if type(day) is not int or not 1 <= day <= 31:
        raise ValueError("Payday must be a whole day of month from 1 to 31.")
    return day


def _monthly_payday(month: date, payday_day: int) -> date:
    day = validate_payday_day(payday_day)
    return month.replace(day=min(day, monthrange(month.year, month.month)[1]))


def next_payday(today: date, payday_day: int = DEFAULT_PAYDAY_DAY) -> date:
    """Next configured payday; on payday, forecast to the following month."""
    this = _monthly_payday(today, payday_day)
    if today < this:
        return this
    return _monthly_payday(today.replace(day=28) + timedelta(days=4), payday_day)


def default_end(today: date, payday_day: int = DEFAULT_PAYDAY_DAY) -> date:
    """Forecast only through the evening before the next salary date."""
    return next_payday(today, payday_day) - timedelta(days=1)


def cycle_start(today: date, payday_day: int = DEFAULT_PAYDAY_DAY) -> date:
    """Most recent configured payday, clamped to month-end in short months."""
    this = _monthly_payday(today, payday_day)
    if today >= this:
        return this
    return _monthly_payday(today.replace(day=1) - timedelta(days=1), payday_day)


def parse_end(value: str, today: date) -> date:
    try:
        end = date.fromisoformat(value)
    except ValueError:
        raise ValueError("Choose a valid forecast end date.") from None
    if not 1 <= (end - today).days <= MAX_FORECAST_DAYS:
        raise ValueError(f"Forecast end must be between tomorrow and {MAX_FORECAST_DAYS} days from today.")
    return end


def project(today: date, end: date, current: Decimal, daily_spend: Decimal,
            planned: dict[date, Decimal]) -> dict:
    """Anchor at today's actual cash; deduct future unplanned and planned expenses.
    Future transfers and unposted income are not assumed. No writes occur.
    """
    days = (end - today).days
    if not 0 <= days <= MAX_FORECAST_DAYS:
        raise ValueError("Invalid forecast period")
    balance = current
    points = [{"date": today, "balance": balance.quantize(CENTS), "planned": Decimal("0.00")}]
    planned_total = Decimal("0.00")
    for offset in range(1, days + 1):
        day = today + timedelta(days=offset)
        scheduled = planned.get(day, Decimal("0.00"))
        planned_total += scheduled
        balance -= daily_spend + scheduled
        points.append({"date": day, "balance": balance.quantize(CENTS), "planned": scheduled.quantize(CENTS)})
    return {"points": points, "end": end, "days": days, "daily_spend": daily_spend,
            "unplanned_total": (daily_spend * days).quantize(CENTS),
            "planned_total": planned_total.quantize(CENTS),
            "ending_balance": balance.quantize(CENTS)}
