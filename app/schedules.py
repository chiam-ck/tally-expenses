"""Calendar rules for planned payments."""
import calendar
from datetime import date

EVERY_N_DAYS = 30  # cadence for every30 recurring frequency


def month_end_day(day_of_month: int, year: int, month: int) -> int:
    """Clamp a day to the last day of short months (e.g. 31 → 30/28)."""
    return min(day_of_month, calendar.monthrange(year, month)[1])


def is_due(r: dict, target: date) -> bool:
    """Shared date rule for the forecast and daily poster."""
    start, end = r.get("start_date"), r.get("end_date")
    if (start and target < start) or (end and target > end):
        return False
    if r.get("charge_type") == "OTC":
        return target == start
    freq = r.get("frequency") or "monthly"
    if freq == "every30":
        anchor = r.get("start_date")
        if not anchor:
            return False
        diff = (target - anchor).days
        return diff > 0 and diff % EVERY_N_DAYS == 0
    if freq == "yearly" and target.month != r.get("month_of_year"):
        return False
    return target.day == month_end_day(r["day_of_month"], target.year, target.month)


def expiry_date(payment: dict) -> date | None:
    """Last date a definition can be due; OTCs expire after their one payment day.

    Some legacy OTC records have a later end date, but is_due() still permits
    only start_date. For recurring payments the explicit end date is inclusive.
    """
    end = payment.get("end_date")
    if payment.get("charge_type") == "OTC":
        start = payment.get("start_date")
        if start and end:
            return min(start, end)
        return start or end
    return end


def is_expired(payment: dict, today: date) -> bool:
    cutoff = expiry_date(payment)
    return cutoff is not None and cutoff < today
