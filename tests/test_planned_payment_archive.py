"""The archive is derived from the Singapore payment dates, not ledger mutations."""
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from fastapi.testclient import TestClient
from app import auth, main, queries, schedules

TODAY = date(2031, 2, 1)


def payment(recur_id, name, kind="MRC", start=None, end=None, active=True,
            external=False, frequency="monthly", month=None):
    return dict(recur_id=recur_id, name=name, account_id="test", flow="expense",
                category="Other", amount=Decimal("5.00"), currency="SGD",
                day_of_month=1, charge_type=kind, frequency=frequency, month_of_year=month,
                active=active, start_date=start, end_date=end, note="", external_pipeline=external)


ITEMS = [
    payment("R1", "Past OTC", "OTC", date(2031, 1, 31), date(2031, 2, 28)),
    payment("R2", "Due today OTC", "OTC", TODAY, TODAY),
    payment("R3", "Future OTC", "OTC", date(2031, 2, 2), date(2031, 2, 2), external=True),
    payment("R4", "Ended MRC", end=date(2031, 1, 31)),
    payment("R5", "Ends today MRC", end=TODAY),
    payment("R6", "Paused unexpired", active=False),
    payment("R7", "Ended ARC", "ARC", end=date(2031, 1, 1), frequency="yearly", month=1),
    payment("R8", "Ongoing ARC", "ARC", frequency="yearly", month=1),
    payment("R9", "Past email OTC", "OTC", date(2031, 1, 30), date(2031, 1, 30), external=True),
]


def test_date_derived_archive_and_inclusive_due_date():
    expired = [p["recur_id"] for p in ITEMS if schedules.is_expired(p, TODAY)]
    assert expired == ["R1", "R4", "R7", "R9"]
    assert schedules.expiry_date(ITEMS[0]) == date(2031, 1, 31)  # legacy padded end
    assert schedules.is_due(ITEMS[1], TODAY)
    assert not schedules.is_expired(ITEMS[1], TODAY)
    assert schedules.is_expired(ITEMS[1], date(2031, 2, 2))
    assert schedules.is_expired(ITEMS[4], date(2031, 2, 2))
    assert not schedules.is_expired(ITEMS[5], TODAY)


def test_ui_archive_is_collapsed_and_current_list_only_shows_unexpired():
    client = TestClient(main.app)
    client.cookies.set(auth.COOKIE_NAME, auth.TOKEN)
    with patch.object(main, "today", return_value=TODAY), \
         patch.object(queries, "list_recurring", return_value=ITEMS), \
         patch.object(queries, "accounts", return_value=[]), \
         patch.object(queries, "categories", return_value=[]), \
         patch.object(queries, "latest_balances", return_value=[]), \
         patch.object(queries.db, "execute", side_effect=AssertionError("archive must not write")):
        response = client.get("/settings/recurring")
        assert response.status_code == 200
        page = response.text
        before, archive = page.split('<details id="expired-payments"', 1)
        assert "5 current · 4 archived" in before
        assert "Archived / expired payments (4)" in archive
        assert " open" not in archive.split(">", 1)[0]
        for name in ("Past OTC", "Ended MRC", "Ended ARC", "Past email OTC"):
            assert name not in before
            assert name in archive
        for name in ("Due today OTC", "Future OTC", "Ends today MRC", "Paused unexpired", "Ongoing ARC"):
            assert name in before
            assert name not in archive
        assert "Expired does not mean paid" in archive
        assert "Edit / reschedule" in archive
        assert "/settings/recurring/R1/delete" not in archive
        assert "/settings/recurring/R1/toggle" not in archive


def test_api_filter_is_opt_in_and_preserves_archived_definition():
    client = TestClient(main.app)
    client.cookies.set(auth.COOKIE_NAME, auth.TOKEN)
    with patch.object(main, "today", return_value=TODAY), \
         patch.object(queries, "list_recurring", return_value=ITEMS), \
         patch.object(queries, "get_recurring", return_value=ITEMS[0]), \
         patch.object(queries.db, "execute", side_effect=AssertionError("archive must not write")):
        full = client.get("/api/planned-payments").json()
        filtered = client.get("/api/planned-payments?include_archived=false").json()
        assert full["count"] == 9
        assert filtered["count"] == 5
        assert {p["recur_id"] for p in filtered["payments"]} == {"R2", "R3", "R5", "R6", "R8"}
        assert client.get("/api/planned-payments/R1").json()["payment"] == full["payments"][0]
