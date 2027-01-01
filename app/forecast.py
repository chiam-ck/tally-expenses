"""Read-only cash scenarios, separate from the posted ledger."""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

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


def default_end(today: date) -> date:
    """Next payday (25th); on payday, forecast to the following 25th."""
    if today.day < 25:
        return today.replace(day=25)
    return (today.replace(day=28) + timedelta(days=4)).replace(day=25)


def cycle_start(today: date) -> date:
    """Start of the current 25th-to-24th payday spending cycle."""
    if today.day >= 25:
        return today.replace(day=25)
    return (today.replace(day=1) - timedelta(days=1)).replace(day=25)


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
    if not 1 <= days <= MAX_FORECAST_DAYS:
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
