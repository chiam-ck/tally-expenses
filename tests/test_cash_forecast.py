"""Cash scenarios are opt-in and never write financial records."""
from datetime import date
from decimal import Decimal as D
from unittest import TestCase
from unittest.mock import patch
from fastapi.testclient import TestClient
from app import auth, charts, forecast, main, queries


class CashForecastTests(TestCase):
    def test_dates_and_validation(self):
        self.assertEqual(forecast.default_end(date(2026,12,31)), date(2027,1,24))
        self.assertEqual(forecast.default_end(date(2027,1,2)), date(2027,1,24))
        self.assertEqual(forecast.default_end(date(2027,1,24)), date(2027,2,24))
        self.assertEqual(forecast.parse_daily_spend("0"), D("0.00"))
        self.assertEqual(forecast.parse_daily_spend("125.50"), D("125.50"))
        for val in ("NaN", "Infinity", "-1", "100001", "1.001", "garbage"):
            with self.subTest(val=val), self.assertRaises(ValueError):
                forecast.parse_daily_spend(val)
        for val in ("garbage", "2026-12-31", "2027-04-01"):
            with self.subTest(val=val), self.assertRaises(ValueError):
                forecast.parse_end(val, date(2026,12,31))

    def test_projection_crosses_year_and_counts_otc_and_mrc(self):
        today, end = date(2026,12,31), date(2027,1,24)
        mrc = dict(recur_id="R1", amount=D("100"), currency="MYR", charge_type="MRC",
                   day_of_month=1, frequency="monthly", start_date=None,end_date=None)
        otc = dict(recur_id="R2", amount=D("342.71"), currency="SGD", charge_type="OTC",
                   start_date=date(2027,1,15),end_date=date(2027,1,15), external_pipeline=True)
        with patch.object(queries.db, "query", return_value=[mrc,otc]) as query:
            days = queries.upcoming_recurring_daily(today,end,{"SGD":D(1),"MYR":D(".312356")})
            self.assertIn("WHERE active", query.call_args.args[0])
            self.assertIn("flow = 'expense'", query.call_args.args[0])
            self.assertEqual(queries.upcoming_recurring_sgd(today,end,{"SGD":D(1),"MYR":D(".312356")}), D("373.95"))
        result = forecast.project(today,end,D("10000"),D("125"),days)
        self.assertEqual(result["days"],24)
        self.assertEqual(result["unplanned_total"],D("3000"))
        self.assertEqual(result["planned_total"],D("373.95"))
        self.assertEqual(result["ending_balance"],D("6626.05"))
        self.assertEqual(result["points"][0]["balance"],D("10000"))
        self.assertEqual(result["points"][15]["planned"],D("342.71"))
        self.assertEqual(result["points"][-1]["date"],end)
        svg = charts.cash_forecast_chart(result["points"])
        self.assertIn('stroke-dasharray="6 4"',svg)
        self.assertIn("Actual S$10,000.00",svg)
        self.assertIn("scheduled S$342.71",svg)
        self.assertIn("S$6,626.05",svg)

    def test_negative_and_zero_forecast(self):
        current = date(2027,1,1)
        end = date(2027,1,2)
        result = forecast.project(current,end,D("100"),D("125"),{})
        self.assertEqual(result["ending_balance"],D("-25"))
        self.assertIn("S$-25.00",charts.cash_forecast_chart(result["points"]))
        result = forecast.project(current,end,D("100"),D("0"),{})
        self.assertEqual(result["ending_balance"],D("100"))
        self.assertIn("S$100.00",charts.cash_forecast_chart(result["points"]))

    def test_dashboard_toggle_and_cookie_no_writes(self):
        today = date(2026,12,31)
        metrics = dict(today=today.isoformat(), latest_balances=[], spend_by_category=[],
                       net_cash={"combined_sgd": D("10000"),"SGD":D("10000"),"MYR":D(0)},
                       fx_rate=D(".31"),total_expenses_sgd=D(200),avg_daily_burn=D("6.45"),
                       days_elapsed=31,days_in_month=31,days_remaining=0,
                       projected_month=D(200),projected_upcoming=D(0),projected_burn=D(0))
        client = TestClient(main.app)
        client.cookies.set(auth.COOKIE_NAME,auth.TOKEN)
        with patch.object(main,"today",return_value=today), \
             patch.object(queries,"dashboard",return_value=metrics), \
             patch.object(queries,"balance_history_calendar_month",return_value=[{"snap_date":today,"net_sgd":10000,"net_myr":0}]), \
             patch.object(queries,"daily_spend",return_value={today:D(200)}), \
             patch.object(queries,"fx_rates_detail",return_value=[]), \
             patch.object(queries,"accounts",return_value=[]), \
             patch.object(queries,"categories",return_value=[]), \
             patch.object(queries,"latest_balances",return_value=[]), \
             patch.object(queries,"get_fx_rates",return_value={"SGD":D(1)}), \
             patch.object(queries,"upcoming_recurring_daily",return_value={date(2027,1,15):D("342.71")}) as planned, \
             patch.object(queries,"insert_transaction",side_effect=AssertionError("forecast must not write")), \
             patch.object(queries.db,"execute",side_effect=AssertionError("forecast must not write")):
            off=client.get("/")
            self.assertEqual(off.status_code,200)
            self.assertIn("Show cash forecast",off.text)
            self.assertNotIn('class="chart forecast-chart"',off.text)
            planned.assert_not_called()
            on=client.get("/?forecast_view=1")
            self.assertEqual(on.status_code,200)
            self.assertIn("6,657.29",on.text)
            self.assertIn("2027-01-24",on.text)
            self.assertIn('class="chart forecast-chart"',on.text)
            self.assertIn("Daily discretionary spend",on.text)
            custom=client.get("/?forecast_view=1&daily_spend=100&forecast_end=2027-01-16")
            self.assertEqual(custom.status_code,200)
            self.assertIn("8,057.29",custom.text)
            self.assertIn("tally_forecast_spend=100.00",custom.headers["set-cookie"])
            hidden=client.get("/?forecast_view=0")
            self.assertNotIn('class="chart forecast-chart"',hidden.text)
            again=client.get("/?forecast_view=1")
            self.assertIn('value="100.00"',again.text)
            invalid=client.get("/?forecast_view=1&daily_spend=-1")
            self.assertIn("Daily spend must be",invalid.text)
            self.assertNotIn('class="chart forecast-chart"',invalid.text)
