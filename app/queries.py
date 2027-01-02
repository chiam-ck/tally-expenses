"""All SQL lives here. Every statement is parameterized (psycopg placeholders)."""
from __future__ import annotations

import calendar
import json
import logging
import os
import re
from datetime import date, datetime
from decimal import Decimal

from .schedules import is_due
from . import db
from .db import SGT

TWO = Decimal("0.01")


def _today() -> date:
    return datetime.now(SGT).date()


def d2(value) -> Decimal:
    """Quantize to 2dp."""
    return Decimal(str(value or 0)).quantize(TWO)


# ── reference / validation ──────────────────────────────────────────────────

def accounts(active_only: bool = False) -> list[dict]:
    sql = """
        SELECT account_id, name, currency, type, active, sort_order
        FROM accounts
        {where}
        ORDER BY sort_order, account_id
    """.format(where="WHERE active" if active_only else "")
    return db.query(sql)


def categories() -> list[dict]:
    return db.query(
        "SELECT name, is_discretionary, sort_order FROM categories ORDER BY sort_order, name"
    )


def account_map() -> dict[str, dict]:
    return {a["account_id"]: a for a in accounts()}


def category_names() -> set[str]:
    return {c["name"] for c in categories()}


# ── account management (CRUD) ───────────────────────────────────────────────

def get_account(account_id: str) -> dict | None:
    return db.query_one(
        "SELECT account_id, name, currency, type, active, sort_order "
        "FROM accounts WHERE account_id = %(id)s",
        {"id": account_id},
    )


def next_account_sort() -> int:
    row = db.query_one("SELECT COALESCE(MAX(sort_order), 0) + 1 AS n FROM accounts")
    return int(row["n"]) if row else 1


def create_account(data: dict) -> None:
    db.execute(
        """
        INSERT INTO accounts (account_id, name, currency, type, active, sort_order)
        VALUES (%(account_id)s, %(name)s, %(currency)s, %(type)s, %(active)s, %(sort_order)s)
        """,
        data,
    )


def update_account(account_id: str, data: dict) -> int:
    return db.execute(
        """
        UPDATE accounts SET
            name = %(name)s, currency = %(currency)s, type = %(type)s,
            active = %(active)s, sort_order = %(sort_order)s
        WHERE account_id = %(account_id)s
        """,
        {"account_id": account_id, **data},
    )


def toggle_account(account_id: str) -> int:
    return db.execute(
        "UPDATE accounts SET active = NOT active WHERE account_id = %(id)s",
        {"id": account_id},
    )


def account_reference_counts(account_id: str) -> dict:
    return db.query_one(
        """
        SELECT
            (SELECT count(*) FROM transactions WHERE account_id = %(id)s) AS txns,
            (SELECT count(*) FROM balances     WHERE account_id = %(id)s) AS bals,
            (SELECT count(*) FROM recurring    WHERE account_id = %(id)s) AS recs
        """,
        {"id": account_id},
    )


def delete_account(account_id: str) -> int:
    return db.execute(
        "DELETE FROM accounts WHERE account_id = %(id)s", {"id": account_id}
    )


def fx_rate() -> Decimal:
    """MYR→SGD rate (used for the hero label); live value if present."""
    rates = get_fx_rates()
    if "MYR" in rates:
        return rates["MYR"].quantize(Decimal("0.0001"))
    row = db.query_one("SELECT myr_to_sgd FROM app_config WHERE id = 1")
    return d2(row["myr_to_sgd"]) if row else Decimal("0.30")


# ── FX rates (multi-currency, stored as to_sgd) ─────────────────────────────

def ensure_fx_schema() -> None:
    """Create + seed the fx_rates table (additive; keeps schema.sql untouched)."""
    from . import fx

    db.execute(
        """
        CREATE TABLE IF NOT EXISTS fx_rates (
            currency   text PRIMARY KEY,
            to_sgd     numeric(14,6) NOT NULL,
            source     text NOT NULL DEFAULT 'fallback',
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    for code, rate in fx.FALLBACK_RATES.items():
        db.execute(
            """
            INSERT INTO fx_rates (currency, to_sgd, source)
            VALUES (%(c)s, %(r)s, 'fallback')
            ON CONFLICT (currency) DO NOTHING
            """,
            {"c": code, "r": rate},
        )


def get_fx_rates() -> dict[str, Decimal]:
    """All to_sgd rates as a dict. Falls back to static rates if table is absent."""
    try:
        rows = db.query("SELECT currency, to_sgd FROM fx_rates")
    except Exception:
        from . import fx
        return dict(fx.FALLBACK_RATES)
    rates = {r["currency"]: Decimal(str(r["to_sgd"])) for r in rows}
    rates.setdefault("SGD", Decimal("1"))
    return rates


def fx_rates_detail() -> list[dict]:
    return db.query(
        "SELECT currency, to_sgd, source, updated_at FROM fx_rates ORDER BY currency"
    )


def upsert_fx_rates(rates: dict[str, Decimal], source: str) -> int:
    n = 0
    for code, rate in rates.items():
        n += db.execute(
            """
            INSERT INTO fx_rates (currency, to_sgd, source, updated_at)
            VALUES (%(c)s, %(r)s, %(s)s, now())
            ON CONFLICT (currency)
            DO UPDATE SET to_sgd = EXCLUDED.to_sgd,
                          source = EXCLUDED.source,
                          updated_at = now()
            """,
            {"c": code, "r": rate, "s": source},
        )
    return n


def to_sgd(amount, currency: str, rates: dict[str, Decimal] | None = None) -> Decimal:
    """Convert an amount in ``currency`` to SGD using stored rates."""
    rates = rates if rates is not None else get_fx_rates()
    rate = rates.get(currency, Decimal("1"))
    return (Decimal(str(amount or 0)) * rate).quantize(TWO)


# ── balances (stocks) ───────────────────────────────────────────────────────

def latest_balances() -> list[dict]:
    """Latest balance per account joined with account meta (sorted for UI)."""
    return db.query(
        """
        SELECT a.account_id, a.name, a.currency, a.type, a.active, a.sort_order,
               lb.balance, lb.snap_date
        FROM accounts a
        LEFT JOIN v_latest_balance lb USING (account_id)
        ORDER BY a.sort_order, a.account_id
        """
    )


def latest_balance_map() -> dict[str, Decimal]:
    return {
        r["account_id"]: d2(r["balance"])
        for r in db.query("SELECT account_id, balance FROM v_latest_balance")
    }


def net_cash() -> dict[str, Decimal]:
    rows = db.query("SELECT currency, net FROM v_net_cash")
    return {r["currency"]: d2(r["net"]) for r in rows}


def upsert_balance(snap_date: date, account_id: str, balance, currency: str, note: str = "", source: str = "form") -> None:
    db.execute(
        """
        INSERT INTO balances (snap_date, account_id, balance, currency, source, note)
        VALUES (%(snap_date)s, %(account_id)s, %(balance)s, %(currency)s, %(source)s, %(note)s)
        ON CONFLICT (snap_date, account_id)
        DO UPDATE SET balance  = EXCLUDED.balance,
                      currency = EXCLUDED.currency,
                      source   = EXCLUDED.source,
                      note     = EXCLUDED.note
        """,
        {
            "snap_date": snap_date,
            "account_id": account_id,
            "balance": balance,
            "currency": currency,
            "source": source,
            "note": note,
        },
    )


# ── transactions (flows) ────────────────────────────────────────────────────

def _get_account_type(account_id: str) -> str | None:
    row = db.query_one(
        "SELECT type FROM accounts WHERE account_id = %(id)s", {"id": account_id}
    )
    return row["type"] if row else None


def _txn_balance_delta(flow: str, account_type: str, amount: Decimal) -> Decimal:
    """How much a transaction changes the account balance (signed)."""
    if account_type == "asset":
        # expense/transfer: money leaves  → balance down
        # income:           money arrives → balance up
        return amount if flow == "income" else -amount
    else:  # liability (credit card)
        # expense:          spend on card → debt up
        # income/transfer:  payment       → debt down
        return amount if flow == "expense" else -amount


def _reflect_balance(account_id: str, flow: str, amount, currency: str, sign: int) -> None:
    """Adjust the latest balance for ``account_id`` by the effect of a
    transaction (``sign`` +1 for insert, -1 for delete). Always computes
    from the most recent snapshot, whether manual or auto.
    Converts ``amount`` from ``currency`` to the account's currency if they differ."""
    account_type = _get_account_type(account_id)
    if account_type is None:
        return

    latest = db.query_one(
        "SELECT balance FROM v_latest_balance WHERE account_id = %(id)s",
        {"id": account_id},
    )
    if latest is None:
        return  # no baseline to adjust from

    acct = db.query_one(
        "SELECT currency FROM accounts WHERE account_id = %(id)s", {"id": account_id}
    )
    if acct is None:
        return

    # Convert to account currency if txn currency differs
    acct_currency = acct["currency"]
    if currency != acct_currency:
        rates = get_fx_rates()
        to_sgd = rates.get(currency)
        if to_sgd is None:
            return  # unknown currency — can't convert
        amount_sgd = d2(amount) * to_sgd
        if acct_currency == "SGD":
            amount = amount_sgd
        else:
            # Cross-rate: via SGD
            to_acct = rates.get(acct_currency)
            if to_acct is None:
                return
            amount = amount_sgd / to_acct

    delta = _txn_balance_delta(flow, account_type, d2(amount))
    new_balance = (d2(latest["balance"]) + delta * sign).quantize(TWO)

    upsert_balance(
        _today(), account_id, new_balance, acct_currency,
        note="auto: transaction", source="auto",
    )


def insert_transaction(
    txn_id: str,
    txn_date: date,
    account_id: str,
    flow: str,
    category: str,
    amount,
    currency: str,
    source: str,
    note: str,
    on_conflict_nothing: bool = False,
) -> int:
    """Append a flow row and reflect it in the latest balance snapshot.
    Returns rowcount (0 if a conflict was ignored)."""
    conflict = "ON CONFLICT DO NOTHING" if on_conflict_nothing else ""
    rowcount = db.execute(
        f"""
        INSERT INTO transactions
            (txn_id, txn_date, account_id, flow, category, amount, currency, source, note)
        VALUES
            (%(txn_id)s, %(txn_date)s, %(account_id)s, %(flow)s, %(category)s,
             %(amount)s, %(currency)s, %(source)s, %(note)s)
        {conflict}
        """,
        {
            "txn_id": txn_id,
            "txn_date": txn_date,
            "account_id": account_id,
            "flow": flow,
            "category": category,
            "amount": amount,
            "currency": currency,
            "source": source,
            "note": note,
        },
    )
    if rowcount:
        _reflect_balance(account_id, flow, amount, currency, sign=1)
    return rowcount


def get_transaction(txn_id: str) -> dict | None:
    """A single transaction by id (with the account name), or None."""
    return db.query_one(
        """
        SELECT t.txn_id, t.txn_date, t.account_id, a.name AS account_name,
               t.flow, t.category, t.amount, t.currency, t.source, t.note
        FROM transactions t
        JOIN accounts a USING (account_id)
        WHERE t.txn_id = %(id)s
        """,
        {"id": txn_id},
    )


def delete_transaction(txn_id: str) -> int:
    """Hard-delete a transaction and reverse its effect on the latest balance
    snapshot. Returns rowcount (0 if not found)."""
    txn = db.query_one(
        "SELECT account_id, flow, amount, currency FROM transactions WHERE txn_id = %(id)s",
        {"id": txn_id},
    )
    if txn is None:
        return 0
    rowcount = db.execute(
        "DELETE FROM transactions WHERE txn_id = %(id)s", {"id": txn_id}
    )
    if rowcount:
        _reflect_balance(txn["account_id"], txn["flow"], txn["amount"], txn["currency"], sign=-1)
    return rowcount


# ── dashboard metrics ───────────────────────────────────────────────────────

def upcoming_recurring_daily(today: date, month_end: date,
                             rates: dict[str, Decimal]) -> dict[date, Decimal]:
    """Future planned expenses by due date, including external-pipeline items.
    Uses the same schedule rules as the poster and does not create ledger entries."""
    from datetime import timedelta

    rows = db.query(
        """
        SELECT recur_id, account_id, flow, category, amount, currency,
               day_of_month, charge_type, frequency, month_of_year, start_date, end_date
        FROM recurring
        WHERE active
          AND flow = 'expense'
          AND (end_date   IS NULL OR end_date   >  %(today)s)
          AND (start_date IS NULL OR start_date <= %(month_end)s)
        ORDER BY recur_id
        """,
        {"today": today, "month_end": month_end},
    )

    totals = {}
    d = today + timedelta(days=1)
    while d <= month_end:
        total = Decimal("0.00")
        for r in rows:
            if is_due(r, d):
                total += (d2(r["amount"]) *
                          rates.get(r["currency"], Decimal("1")))
        if total:
            totals[d] = total
        d += timedelta(days=1)

    return totals



def upcoming_recurring_sgd(today: date, month_end: date,
                           rates: dict[str, Decimal]) -> Decimal:
    """SGD-equivalent planned expense total; today excluded."""
    return sum(upcoming_recurring_daily(today, month_end, rates).values(),
               Decimal("0.00")).quantize(TWO)


def category_spend_rows(month_start: date, month_end: date) -> list[dict]:
    """Expense totals per (category, currency) for the month."""
    return db.query(
        """
        SELECT t.category, c.is_discretionary, c.sort_order, t.currency,
               COALESCE(SUM(t.amount), 0) AS amount
        FROM transactions t
        JOIN categories c ON c.name = t.category
        WHERE t.flow = 'expense'
          AND t.txn_date >= %(start)s
          AND t.txn_date <= %(end)s
        GROUP BY t.category, c.is_discretionary, c.sort_order, t.currency
        ORDER BY c.sort_order, t.category
        """,
        {"start": month_start, "end": month_end},
    )


def payday_cycle_actuals(today: date, payday: int, rates: dict[str, Decimal]) -> dict:
    """Discretionary actuals from the most recent payday through today, inclusive."""
    from .forecast import cycle_start
    start = cycle_start(today, payday)
    elapsed = (today - start).days + 1
    spent = sum(
        ((Decimal(str(row["amount"])) * rates.get(row["currency"], Decimal("1"))).quantize(TWO)
         for row in category_spend_rows(start, today)
         if row["is_discretionary"] and row["category"] not in {"Transfer", "Credit Card Payment"}),
        Decimal("0.00"),
    )
    return {"cycle_start": start, "cycle_days_elapsed": elapsed,
            "cycle_discretionary_sgd": spent,
            "cycle_avg_daily_burn_sgd": (spent / elapsed).quantize(TWO)}


def daily_spend(month_start: date, month_end: date,
                discretionary_only: bool = False) -> dict[date, Decimal]:
    """SGD-equivalent expense total per day (all currencies, via fx_rates).
    When ``discretionary_only``, only categories with is_discretionary=true
    are counted — excludes mortgage, family transfers, bills etc."""
    disc_join = (
        "JOIN categories c ON c.name = t.category AND c.is_discretionary"
        if discretionary_only else ""
    )
    rows = db.query(
        f"""
        SELECT t.txn_date,
               COALESCE(SUM(t.amount * COALESCE(f.to_sgd, 1)), 0) AS sgd
        FROM transactions t
        {disc_join}
        LEFT JOIN fx_rates f ON f.currency = t.currency
        WHERE t.flow = 'expense'
          AND t.txn_date >= %(start)s AND t.txn_date <= %(end)s
          AND t.category NOT IN ('Transfer', 'Credit Card Payment')
        GROUP BY t.txn_date
        ORDER BY t.txn_date
        """,
        {"start": month_start, "end": month_end},
    )
    return {r["txn_date"]: d2(r["sgd"]) for r in rows}


def dashboard(today: date) -> dict:
    """Legacy calendar-month API/digest metrics, retained for compatibility."""
    first = today.replace(day=1)
    last = today.replace(day=calendar.monthrange(today.year, today.month)[1])
    return dashboard_period(today, first, last, actual_end=last)


def dashboard_period(today: date, month_start: date, month_end: date, *,
                     actual_end: date | None = None, include_projection: bool = True) -> dict:
    """Read-only metrics for an explicit inclusive period.

    For payday dashboard views, actuals never include future dates; the legacy
    calendar-month caller explicitly retains its old end-of-month semantics.
    Net cash and latest balances are always live, not historical.
    """
    through = min(today, month_end)
    days_in_month = (month_end - month_start).days + 1
    days_elapsed = max(0, (through - month_start).days + 1)
    days_remaining = days_in_month - days_elapsed

    rates = get_fx_rates()
    net = net_cash()
    net_sgd = net.get("SGD", Decimal("0.00"))
    net_myr = net.get("MYR", Decimal("0.00"))
    # Combined liquid cash = sum over every currency present, valued in SGD.
    combined = sum(
        (d2(bal) * rates.get(cur, Decimal("1")) for cur, bal in net.items()),
        Decimal("0.00"),
    ).quantize(TWO)

    # Aggregate category spend to SGD-equivalent (so non-SGD spend is counted).
    rows = category_spend_rows(month_start, actual_end or through)
    by_cat: dict[str, dict] = {}
    for r in rows:
        c = by_cat.setdefault(r["category"], {
            "category": r["category"],
            "is_discretionary": r["is_discretionary"],
            "sgd_eq": Decimal("0.00"),
            "native": [],
        })
        amt = d2(r["amount"])
        c["sgd_eq"] += (amt * rates.get(r["currency"], Decimal("1"))).quantize(TWO)
        if amt:
            c["native"].append({"currency": r["currency"], "amount": amt})
    cats = list(by_cat.values())
    # Exclude non-spend categories from the dashboard (transfers, CC payments — they
    # move money between accounts rather than consuming it).
    _non_spend_categories = {"Transfer", "Credit Card Payment"}
    cats = [c for c in cats if c["category"] not in _non_spend_categories]
    for c in cats:
        c["sgd_eq"] = c["sgd_eq"].quantize(TWO)
        c["multi_currency"] = any(n["currency"] != "SGD" for n in c["native"])

    total_sgd = sum((c["sgd_eq"] for c in cats), Decimal("0.00")).quantize(TWO)
    has_nonsgd = any(c["multi_currency"] for c in cats)

    # Burn = discretionary categories only (SGD-equivalent), over days elapsed.
    disc_sgd = sum(
        (c["sgd_eq"] for c in cats if c["is_discretionary"]), Decimal("0.00")
    )
    avg_daily_burn = (
        (disc_sgd / days_elapsed).quantize(TWO) if days_elapsed else Decimal("0.00")
    )
    upcoming = upcoming_recurring_sgd(today, month_end, rates) if include_projection and today < month_end else Decimal('0.00')
    burn_projection = (avg_daily_burn * days_remaining).quantize(TWO)
    projected_month = (total_sgd + upcoming + burn_projection).quantize(TWO)

    return {
        "today": today.isoformat(),
        "fx_rate": fx_rate(),
        "net_cash": {"SGD": net_sgd, "MYR": net_myr, "combined_sgd": combined},
        "latest_balances": latest_balances(),
        "spend_by_category": cats,
        "has_nonsgd_expenses": has_nonsgd,
        "total_expenses_sgd": total_sgd,
        "projected_upcoming": upcoming,
        "projected_burn": burn_projection,
        "days_elapsed": days_elapsed,
        "days_in_month": days_in_month,
        "days_remaining": days_remaining,
        "avg_daily_burn": avg_daily_burn,
        "projected_month": projected_month,
    }


# ── history (browse) ────────────────────────────────────────────────────────

def recent_transactions(limit: int = 200) -> list[dict]:
    """Most recent flows, newest first, with account display name."""
    return db.query(
        """
        SELECT t.txn_id, t.txn_date, t.account_id, a.name AS account_name,
               t.flow, t.category, t.amount, t.currency, t.source, t.note,
               t.created_at
        FROM transactions t
        JOIN accounts a USING (account_id)
        ORDER BY t.txn_date DESC, t.id DESC
        LIMIT %(limit)s
        """,
        {"limit": limit},
    )


def transaction_count() -> int:
    row = db.query_one("SELECT count(*) AS c FROM transactions")
    return int(row["c"]) if row else 0


def ensure_transaction_metadata_schema() -> None:
    """Keep these nullable; old versions continue to read and write the ledger."""
    db.execute("""
        ALTER TABLE transactions
            ADD COLUMN IF NOT EXISTS display_label text,
            ADD COLUMN IF NOT EXISTS original_receipt_category text
    """)


def is_receipt_note(note: str | None) -> bool:
    # The canonical executor prefixes a 16-hex source marker. Treat even a
    # truncated structured note as protected; preserve it verbatim.
    return bool(note and re.match(r"^receipt:[0-9a-f]{16}(?:; |$)", note))


def edit_transaction_metadata(txn_id: str, *, category: str | None = None,
                              label: str | None = None, write_label: bool = False,
                              expected: tuple[str, str | None] | None = None,
                              history_note: bool = False) -> dict:
    """Update a single manual transaction, never its identity or money fields."""
    with db.transaction():
        row = db.query_one(
            """SELECT source, category, note, display_label
               FROM transactions WHERE txn_id = %s FOR UPDATE""", (txn_id,))
        if row is None:
            return {"status": "not_found"}
        # Keep the existing UI's nonreceipt behavior. The new API is scoped
        # to manual, single-row items; paired or recurring rows are excluded.
        if not history_note and (row["source"] != "manual" or txn_id.endswith(("_A", "_B"))):
            return {"status": "unsupported_transaction"}
        if category is not None and category not in category_names():
            return {"status": "invalid_category"}
        receipt = is_receipt_note(row["note"])
        new_category = category if category is not None else row["category"]
        new_label = label if write_label else row["display_label"]
        new_note = row["note"]
        if history_note and not receipt:
            new_label = row["display_label"]
            new_note = label if write_label else row["note"]
            if write_label and row["display_label"] is not None:
                new_label, new_note = label, row["note"]
        current = (row["category"], row["display_label"])
        desired = (new_category, new_label)
        changed = current != desired or new_note != row["note"]
        if changed and expected is not None and current != expected:
            return {"status": "conflict"}
        if changed:
            db.execute(
                """UPDATE transactions SET category = %(category)s,
                       display_label = %(label)s, note = %(note)s,
                       original_receipt_category = CASE WHEN %(preserve)s
                           THEN COALESCE(original_receipt_category, category)
                           ELSE original_receipt_category END
                   WHERE txn_id = %(txn_id)s""",
                dict(txn_id=txn_id, category=new_category, label=new_label,
                     note=new_note, preserve=receipt and new_category != row["category"]),
            )
        return {"status": "ok", "txn_id": txn_id, "category": new_category,
                "display_label": new_label, "changed": changed,
                "note": new_label if new_label is not None else new_note}


def _txn_where(f: dict) -> tuple[str, dict]:
    """Build a parameterized WHERE clause from a filter dict. Only fixed column
    fragments are interpolated; every user value flows through bound params."""
    conds: list[str] = []
    params: dict = {}
    if f.get("account"):
        conds.append("t.account_id = %(account)s")
        params["account"] = f["account"]
    if f.get("category"):
        conds.append("t.category = %(category)s")
        params["category"] = f["category"]
    if f.get("flow"):
        conds.append("t.flow = %(flow)s")
        params["flow"] = f["flow"]
    if f.get("date_from"):
        conds.append("t.txn_date >= %(date_from)s")
        params["date_from"] = f["date_from"]
    if f.get("date_to"):
        conds.append("t.txn_date <= %(date_to)s")
        params["date_to"] = f["date_to"]
    if f.get("canonical_receipt_note"):
        conds.append("t.note = %(receipt_note)s")
        params["receipt_note"] = f["canonical_receipt_note"]
    elif f.get("q"):
        label_clause = " OR t.display_label ILIKE %(q)s" if f.get("search_display_labels") else ""
        conds.append("(t.note ILIKE %(q)s OR t.txn_id ILIKE %(q)s" + label_clause + ")")
        params["q"] = f"%{f['q']}%"
    where = ("WHERE " + " AND ".join(conds)) if conds else ""
    return where, params


def filtered_transactions(f: dict, limit: int, offset: int) -> list[dict]:
    where, params = _txn_where(f)
    params["limit"] = limit
    params["offset"] = offset
    projected_category = ("COALESCE(t.original_receipt_category, t.category)"
                          if f.get("canonical_receipt_note") else "t.category")
    return db.query(
        f"""
        SELECT t.txn_id, t.txn_date, t.account_id, a.name AS account_name,
               t.flow, {projected_category} AS category, t.category AS reporting_category,
               t.amount, t.currency, t.source, t.note, t.display_label
        FROM transactions t
        JOIN accounts a USING (account_id)
        {where}
        ORDER BY t.txn_date DESC, t.id DESC
        LIMIT %(limit)s OFFSET %(offset)s
        """,
        params,
    )


def count_filtered_transactions(f: dict) -> int:
    where, params = _txn_where(f)
    row = db.query_one(
        f"SELECT count(*) AS c FROM transactions t {where}", params
    )
    return int(row["c"]) if row else 0


def filtered_expense_total_sgd(f: dict) -> Decimal:
    """SGD-equivalent sum of the *expense* rows matching the filter — over the
    whole match, not just one page. Other flows (income/transfer) are excluded
    so the figure is comparable to the dashboard's spend totals."""
    where, params = _txn_where(f)
    clause = (where + " AND t.flow = 'expense'") if where else "WHERE t.flow = 'expense'"
    row = db.query_one(
        f"""
        SELECT COALESCE(SUM(t.amount * COALESCE(fx.to_sgd, 1)), 0) AS total
        FROM transactions t
        LEFT JOIN fx_rates fx ON fx.currency = t.currency
        {clause}
        """,
        params,
    )
    return d2(row["total"]) if row else Decimal("0.00")


def liquid_cash_on_date(target_date: date) -> dict | None:
    """Combined SGD liquid cash as of a specific date (carry-forward per account).
    Returns {snap_date, net_sgd, net_myr, combined_sgd} or None if no balances exist.
    Uses the latest FX rate (same convention as the dashboard chart)."""
    row = db.query_one(
        """
        WITH asof AS (
            SELECT a.account_id, a.type, a.currency,
                   (SELECT b.balance FROM balances b
                    WHERE b.account_id = a.account_id AND b.snap_date <= %(d)s
                    ORDER BY b.snap_date DESC, b.id DESC
                    LIMIT 1) AS balance
            FROM accounts a
            WHERE a.active
        )
        SELECT
            COALESCE(SUM(CASE WHEN currency = 'SGD'
                 THEN CASE WHEN type = 'asset' THEN balance ELSE -balance END END), 0) AS net_sgd,
            COALESCE(SUM(CASE WHEN currency = 'MYR'
                 THEN CASE WHEN type = 'asset' THEN balance ELSE -balance END END), 0) AS net_myr
        FROM asof
        WHERE balance IS NOT NULL
        """,
        {"d": target_date},
    )
    if row is None or (row["net_sgd"] == 0 and row["net_myr"] == 0):
        return None
    net_sgd = d2(row["net_sgd"])
    net_myr = d2(row["net_myr"])
    rate = get_fx_rates().get("MYR", Decimal("0.30"))
    combined = (net_sgd + net_myr * rate).quantize(TWO)
    return {
        "snap_date": target_date.isoformat(),
        "net_sgd": net_sgd,
        "net_myr": net_myr,
        "combined_sgd": combined,
    }


def balance_history() -> list[dict]:
    """Liquid cash as of each snapshot date (carry-forward latest balance per
    account on or before that date), so a day with a partial capture still
    reflects the true standing rather than a smaller same-day sum."""
    return db.query(
        """
        WITH dates AS (SELECT DISTINCT snap_date AS d FROM balances),
        asof AS (
          SELECT d.d AS snap_date, a.type, a.currency,
                 (SELECT b.balance FROM balances b
                  WHERE b.account_id = a.account_id AND b.snap_date <= d.d
                  ORDER BY b.snap_date DESC, b.id DESC
                  LIMIT 1) AS balance
          FROM dates d CROSS JOIN accounts a
        )
        SELECT snap_date,
               COALESCE(SUM(CASE WHEN currency = 'SGD'
                    THEN CASE WHEN type = 'asset' THEN balance ELSE -balance END END), 0) AS net_sgd,
               COALESCE(SUM(CASE WHEN currency = 'MYR'
                    THEN CASE WHEN type = 'asset' THEN balance ELSE -balance END END), 0) AS net_myr
        FROM asof
        WHERE balance IS NOT NULL
        GROUP BY snap_date
        ORDER BY snap_date DESC
        """
    )


def balance_history_window(days: int) -> list[dict]:
    """Last *days* of liquid-cash snapshots (carry-forward per account).
    Returns rows in ascending date order (oldest first) for charting."""
    return db.query(
        """
        WITH dates AS (
            SELECT DISTINCT snap_date AS d FROM balances
            WHERE snap_date >= (SELECT MAX(snap_date) FROM balances) - %(days)s::int + 1
        ),
        asof AS (
          SELECT d.d AS snap_date, a.type, a.currency,
                 (SELECT b.balance FROM balances b
                  WHERE b.account_id = a.account_id AND b.snap_date <= d.d
                  ORDER BY b.snap_date DESC, b.id DESC
                  LIMIT 1) AS balance
          FROM dates d CROSS JOIN accounts a
        )
        SELECT snap_date,
               COALESCE(SUM(CASE WHEN currency = 'SGD'
                    THEN CASE WHEN type = 'asset' THEN balance ELSE -balance END END), 0) AS net_sgd,
               COALESCE(SUM(CASE WHEN currency = 'MYR'
                    THEN CASE WHEN type = 'asset' THEN balance ELSE -balance END END), 0) AS net_myr
        FROM asof
        WHERE balance IS NOT NULL
        GROUP BY snap_date
        ORDER BY snap_date ASC
        """,
        {"days": days},
    )


def balance_history_range(start: date, end: date) -> list[dict]:
    """Exact daily cash history for a cycle, using latest as-of balances and live FX."""
    if end < start:
        return []
    return db.query(
        """
        WITH day_balances AS (
            SELECT d::date AS snap_date, a.type, a.currency,
                   (SELECT b.balance FROM balances b
                    WHERE b.account_id = a.account_id AND b.snap_date <= d::date
                    ORDER BY b.snap_date DESC, b.id DESC LIMIT 1) AS balance
            FROM generate_series(%(start)s::date, %(end)s::date, '1 day'::interval) AS d
            CROSS JOIN accounts a
        )
        SELECT snap_date,
               SUM((CASE WHEN type = 'asset' THEN balance ELSE -balance END)
                   * COALESCE(f.to_sgd, 1)) AS combined_sgd
        FROM day_balances b LEFT JOIN fx_rates f ON f.currency = b.currency
        WHERE balance IS NOT NULL
        GROUP BY snap_date ORDER BY snap_date ASC
        """,
        {"start": start, "end": end},
    )


def cash_reporting_history(start: date, end: date) -> list[dict]:
    """Pay-cycle chart history with explicit one-off income date allocations.

    The private deployment config maps exact transaction IDs to their original
    and reporting dates. Only manual external income can be deferred. Nothing
    here changes a ledger row, a bank balance snapshot or actual cash.
    """
    rows = balance_history_range(start, end)
    raw = os.environ.get("TALLY_CASH_REPORTING_DATES", "{}")
    if raw == "{}" or not rows:
        return rows
    log = logging.getLogger(__name__)
    try:
        configured = json.loads(raw)
        if not isinstance(configured, dict):
            raise ValueError("expected transaction ID map")
        allocations = {}
        for txn_id, item in configured.items():
            if not isinstance(item, dict) or set(item) != {"actual_date", "reporting_date"}:
                raise ValueError("expected actual_date and reporting_date")
            actual = date.fromisoformat(item["actual_date"])
            reporting = date.fromisoformat(item["reporting_date"])
            if not actual < reporting <= _today():
                raise ValueError("reporting date must be later than actual date and not in the future")
            if actual <= end and reporting > start:
                allocations[txn_id] = (actual, reporting)
    except (TypeError, ValueError):
        log.error("Invalid TALLY_CASH_REPORTING_DATES; chart uses unadjusted history")
        return rows
    if not allocations:
        return rows

    # Exact source IDs only, and only authenticated user-logged external income.
    txns = db.query(
        """SELECT txn_id, txn_date, flow, category, amount, currency, source
           FROM transactions WHERE txn_id = ANY(%(ids)s)""",
        {"ids": list(allocations)},
    )
    rates = get_fx_rates()
    adjustments = []
    for txn in txns:
        actual, reporting = allocations[txn["txn_id"]]
        if (txn["txn_date"] != actual or txn["flow"] != "income" or
                txn["source"] != "manual" or txn["category"] in {"Transfer", "Credit Card Payment"} or
                d2(txn["amount"]) <= 0 or txn["currency"] not in rates):
            log.warning("Ignored an ineligible cash reporting allocation")
            continue
        amount = (d2(txn["amount"]) * rates[txn["currency"]]).quantize(TWO)
        adjustments.append((actual, reporting, amount))
    return [
        {**row, "combined_sgd": d2(row["combined_sgd"]) - delta, "reporting_adjustment_sgd": delta}
        for row in rows
        for delta in [sum((amount for actual, reporting, amount in adjustments
                          if actual <= row["snap_date"] < reporting), Decimal("0.00"))]
    ]


def balance_history_calendar_month(year: int, month: int) -> list[dict]:
    """Daily combined SGD liquid cash for a calendar month (every day, carry-forward).

    Uses generate_series to produce a row for every calendar day. The carry-forward
    subquery pulls the most recent balance snapshot per account on or before each day.
    Days where no account has any snapshot yet are excluded (HAVING).
    """
    import calendar as cal_mod
    from datetime import timedelta

    first = date(year, month, 1)
    last_day_num = cal_mod.monthrange(year, month)[1]
    last = date(year, month, last_day_num)

    # Extend start back 31 days so day 1 can carry-forward from prior month
    ctx_start = first - timedelta(days=31)

    return db.query(
        """
        WITH day_balances AS (
            SELECT d::date AS d, a.account_id, a.type, a.currency,
                   (SELECT b.balance FROM balances b
                    WHERE b.account_id = a.account_id AND b.snap_date <= d::date
                    ORDER BY b.snap_date DESC, b.id DESC
                    LIMIT 1) AS balance
            FROM generate_series(%(ctx_start)s::date, %(end)s::date, '1 day'::interval) AS d
            CROSS JOIN accounts a
            WHERE a.active
        )
        SELECT d AS snap_date,
               COALESCE(SUM(CASE WHEN currency = 'SGD' AND balance IS NOT NULL
                    THEN CASE WHEN type = 'asset' THEN balance ELSE -balance END END), 0) AS net_sgd,
               COALESCE(SUM(CASE WHEN currency = 'MYR' AND balance IS NOT NULL
                    THEN CASE WHEN type = 'asset' THEN balance ELSE -balance END END), 0) AS net_myr
        FROM day_balances
        GROUP BY d
        HAVING COUNT(balance) > 0
        ORDER BY d ASC
        """,
        {"ctx_start": ctx_start, "end": last},
    )


# ── recurring / rollover (jobs) ─────────────────────────────────────────────

def active_recurring(today: date) -> list[dict]:
    return db.query(
        """
        SELECT recur_id, name, account_id, flow, category, amount, currency,
               day_of_month, charge_type, frequency, month_of_year, start_date, end_date,
               external_pipeline
        FROM recurring
        WHERE active
          AND NOT external_pipeline
          AND (start_date IS NULL OR start_date <= %(today)s)
          AND (end_date   IS NULL OR end_date   >= %(today)s)
        ORDER BY recur_id
        """,
        {"today": today},
    )


# ── recurring management (CRUD) ─────────────────────────────────────────────

def ensure_payday_schema() -> None:
    """Add the shared preference without changing any posted entries."""
    with db.transaction():
        db.execute("ALTER TABLE app_config ADD COLUMN IF NOT EXISTS payday_day int "
                   "NOT NULL DEFAULT 25 CHECK (payday_day BETWEEN 1 AND 31)")
        db.execute("INSERT INTO app_config (id) VALUES (1) ON CONFLICT DO NOTHING")


def payday_day() -> int:
    row = db.query_one("SELECT payday_day FROM app_config WHERE id = 1")
    if row is None:
        raise RuntimeError("Missing app_config row")
    return int(row["payday_day"])


def set_payday_day(day: int) -> int:
    from .forecast import validate_payday_day
    validate_payday_day(day)
    with db.transaction():
        if db.execute("UPDATE app_config SET payday_day = %s WHERE id = 1", (day,)) != 1:
            raise RuntimeError("Missing app_config row")
        return payday_day()


def ensure_recurring_schema() -> None:
    """Add recurring scheduling fields without requiring a migration tool."""
    db.execute(
        "ALTER TABLE recurring ADD COLUMN IF NOT EXISTS "
        "frequency text NOT NULL DEFAULT 'monthly'"
    )
    db.execute(
        "ALTER TABLE recurring ADD COLUMN IF NOT EXISTS month_of_year int"
    )
    db.execute(
        "ALTER TABLE recurring ADD COLUMN IF NOT EXISTS "
        "external_pipeline boolean NOT NULL DEFAULT false"
    )
    with db.transaction():
        db.execute("LOCK TABLE recurring IN ACCESS EXCLUSIVE MODE")
        db.execute("ALTER TABLE recurring ADD COLUMN IF NOT EXISTS charge_type text NOT NULL DEFAULT 'MRC'")
        constraints = db.query(
            "SELECT conname, pg_get_constraintdef(oid) AS definition FROM pg_constraint "
            "WHERE conrelid='recurring'::regclass AND contype='c'"
        )
        if not any(c["conname"] == "recurring_charge_type_cadence_check" for c in constraints):
            # Replace only the legacy charge-type check, never unrelated checks.
            for c in constraints:
                if (c["conname"] in ("recurring_check", "recurring_charge_type_check")
                    and all(term in c["definition"] for term in ("charge_type", "MRC", "OTC", "start_date"))):
                    db.execute(f'ALTER TABLE recurring DROP CONSTRAINT "{c["conname"]}"')
            db.execute("UPDATE recurring SET charge_type='ARC' WHERE charge_type='MRC' AND frequency='yearly'")
            db.execute(
                "ALTER TABLE recurring ADD CONSTRAINT recurring_charge_type_cadence_check CHECK ("
                "(charge_type='MRC' AND frequency IN ('monthly','every30')) OR "
                "(charge_type='ARC' AND frequency='yearly') OR "
                "(charge_type='OTC' AND start_date IS NOT NULL))"
            )


def list_recurring() -> list[dict]:
    return db.query(
        """
        SELECT recur_id, name, account_id, flow, category, amount, currency,
               day_of_month, charge_type, frequency, month_of_year, active, start_date,
               end_date, note, external_pipeline
        FROM recurring
        ORDER BY active DESC, frequency, recur_id
        """
    )


def get_recurring(recur_id: str) -> dict | None:
    return db.query_one(
        """
        SELECT recur_id, name, account_id, flow, category, amount, currency,
               day_of_month, charge_type, frequency, month_of_year, active, start_date,
               end_date, note, external_pipeline
        FROM recurring WHERE recur_id = %(id)s
        """,
        {"id": recur_id},
    )


def next_recur_id() -> str:
    rows = db.query("SELECT recur_id FROM recurring WHERE recur_id ~ '^R[0-9]+$'")
    nums = [int(r["recur_id"][1:]) for r in rows]
    return f"R{(max(nums) + 1) if nums else 1:02d}"


def create_recurring(data: dict) -> str:
    with db.transaction():
        db.execute("LOCK TABLE recurring IN SHARE ROW EXCLUSIVE MODE")
        recur_id = next_recur_id()
        db.execute(
            """
            INSERT INTO recurring
                (recur_id, name, account_id, flow, category, amount, currency,
                 day_of_month, charge_type, frequency, month_of_year, active, start_date,
                 end_date, note, external_pipeline)
            VALUES
                (%(recur_id)s, %(name)s, %(account_id)s, %(flow)s, %(category)s,
                 %(amount)s, %(currency)s, %(day_of_month)s, %(charge_type)s, %(frequency)s,
                 %(month_of_year)s, %(active)s, %(start_date)s, %(end_date)s,
                 %(note)s, %(external_pipeline)s)
            """,
            {"recur_id": recur_id, **data},
        )
        return recur_id


def update_recurring(recur_id: str, data: dict) -> int:
    return db.execute(
        """
        UPDATE recurring SET
            name = %(name)s, account_id = %(account_id)s, flow = %(flow)s,
            category = %(category)s, amount = %(amount)s, currency = %(currency)s,
            day_of_month = %(day_of_month)s, charge_type = %(charge_type)s,
            frequency = %(frequency)s,
            month_of_year = %(month_of_year)s, active = %(active)s,
            start_date = %(start_date)s, end_date = %(end_date)s, note = %(note)s,
            external_pipeline = %(external_pipeline)s
        WHERE recur_id = %(recur_id)s
        """,
        {"recur_id": recur_id, **data},
    )


def delete_recurring(recur_id: str) -> int:
    return db.execute(
        "DELETE FROM recurring WHERE recur_id = %(id)s", {"id": recur_id}
    )


def toggle_recurring(recur_id: str) -> int:
    return db.execute(
        "UPDATE recurring SET active = NOT active WHERE recur_id = %(id)s",
        {"id": recur_id},
    )


def latest_balance_rows() -> list[dict]:
    return db.query(
        """
        SELECT lb.account_id, lb.balance, lb.currency
        FROM v_latest_balance lb
        JOIN accounts a USING (account_id)
        ORDER BY lb.account_id
        """
    )


def rollover_balance(snap_date: date, account_id: str, balance, currency: str) -> int:
    return db.execute(
        """
        INSERT INTO balances (snap_date, account_id, balance, currency, source, note)
        VALUES (%(snap_date)s, %(account_id)s, %(balance)s, %(currency)s,
                'rollover', 'carry-forward opening')
        ON CONFLICT (snap_date, account_id) DO NOTHING
        """,
        {
            "snap_date": snap_date,
            "account_id": account_id,
            "balance": balance,
            "currency": currency,
        },
    )
