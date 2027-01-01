"""Planned payment calendar, validation and disposable database checks."""
import os
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import auth, db, jobs, main, queries

DUE = date(2031, 1, 1)
FORM = dict(name="Test", charge_type="OTC", start_date=DUE.isoformat(),
            account_id="test", category="Other", currency="MYR", amount="100",
            active="on")


def test_one_time_calendar_and_forecast():
    payment = dict(charge_type="OTC", start_date=DUE, day_of_month=1,
                   amount=Decimal("100"), currency="MYR")
    assert jobs.next_due(payment, DUE) == DUE
    assert jobs.next_due(payment, DUE, strictly_after=True) is None
    assert jobs.next_due(payment, date(2031, 2, 1)) is None
    with patch.object(db, "query", return_value=[payment]):
        rates = {"MYR": Decimal("0.3")}
        assert queries.upcoming_recurring_sgd(date(2030, 12, 31), date(2032, 1, 31), rates) == 30
        assert queries.upcoming_recurring_sgd(DUE, date(2032, 1, 31), rates) == 0


def test_existing_cadences_and_boundaries():
    row = dict(day_of_month=31, start_date=date(2031, 2, 1), end_date=date(2031, 2, 28))
    assert not jobs.is_due(row, date(2031, 1, 31))
    assert jobs.is_due(row, date(2031, 2, 28))
    assert not jobs.is_due(row, date(2031, 3, 31))
    assert jobs.next_due(row, DUE) == date(2031, 2, 28)
    yearly = dict(frequency="yearly", month_of_year=2, day_of_month=29)
    assert jobs.is_due(yearly, date(2032, 2, 29))
    assert not jobs.is_due(yearly, date(2032, 3, 29))
    rolling = dict(frequency="every30", start_date=DUE)
    assert not jobs.is_due(rolling, DUE)
    assert jobs.is_due(rolling, date(2031, 1, 31))
    assert jobs.is_due(rolling, date(2031, 3, 2))


@pytest.mark.parametrize("changes", [{"start_date": ""}, {"start_date": "2031-02-29"},
                                    {"charge_type": "unknown"}])
def test_invalid_form(changes):
    with patch.object(queries, "account_map", return_value={"test": {"active": True}}), \
         patch.object(queries, "category_names", return_value=["Other"]), \
         pytest.raises(HTTPException) as exc:
        main._parse_recurring_form({**FORM, **changes})
    assert exc.value.status_code == 400


@pytest.mark.skipif(os.getenv("TALLY_ISOLATED_POSTGRES_TEST") != "1",
                    reason="requires disposable network-disabled PostgreSQL")
def test_payment_round_trip(monkeypatch):
    import psycopg
    socket = "?host=/var/run/postgresql&user=postgres"
    with psycopg.connect("postgresql:///postgres" + socket, autocommit=True) as conn:
        conn.execute("CREATE DATABASE tally_payments_test")
    monkeypatch.setattr(db, "DATABASE_URL", "postgresql:///tally_payments_test" + socket)
    monkeypatch.delenv("DISCORD_RECURRING_WEBHOOK", raising=False)
    db.open_pool()
    try:
        db.execute((Path(__file__).resolve().parents[1] / "schema.sql").read_text())
        db.execute("ALTER TABLE recurring DROP COLUMN charge_type")
        db.execute("INSERT INTO accounts(account_id,name,type) VALUES ('test','Test','asset')")
        db.execute("INSERT INTO categories(name) VALUES ('Other')")
        db.execute("""INSERT INTO recurring
            (recur_id,name,account_id,day_of_month,frequency,month_of_year,active)
            VALUES ('R01','Annual','test',31,'yearly',5,false)""")
        before = db.query_one("SELECT * FROM recurring")
        # Simulate the deployed pre-ARC check constraint and yearly MRC.
        db.execute("ALTER TABLE recurring ADD COLUMN charge_type text NOT NULL DEFAULT 'MRC' CHECK (charge_type = 'MRC' OR (charge_type = 'OTC' AND start_date IS NOT NULL))")
        queries.ensure_recurring_schema()
        queries.ensure_recurring_schema()
        assert db.query_one("SELECT * FROM recurring") == {**before, "charge_type": "ARC"}
        queries.ensure_fx_schema()
        client = TestClient(main.app)
        client.cookies.set(auth.COOKIE_NAME, auth.TOKEN)
        url = "/settings/recurring"
        for name in ("A", "B"):
            data = dict(FORM, name=name, amount="125", external_pipeline="on")
            assert client.post(url + "/create", data=data, follow_redirects=False).status_code == 303
        page = client.get(url + "?edit=R02")
        assert "Planned Payments" in page.text and 'value="OTC" selected' in page.text
        assert queries.upcoming_recurring_sgd(date(2030, 12, 31), date(2032, 1, 31), {}) == 250
        monkeypatch.setattr(jobs, "_today", lambda: DUE)
        assert jobs.recurring_poster()["posted"] == 0
        assert client.post(url + "/R02/update", data=FORM, follow_redirects=False).status_code == 303
        assert jobs.recurring_poster()["posted"] == 1
        assert jobs.recurring_poster()["posted"] == 0
        monkeypatch.setattr(jobs, "_today", lambda: date(2031, 2, 1))
        assert jobs.recurring_poster()["posted"] == 0
        assert db.query_one("SELECT count(*) AS n FROM transactions")["n"] == 1
    finally:
        db.close_pool()
