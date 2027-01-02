"""Cash scenarios are opt-in and never write financial records."""
from datetime import date
from decimal import Decimal as D
from unittest import TestCase
from unittest.mock import patch
from fastapi.testclient import TestClient
from app import auth, charts, forecast, main, queries


class CashForecastTests(TestCase):
    def test_dates_and_validation(self):
        self.assertEqual(forecast.next_payday(date(2026,12,31)), date(2027,1,25))
        self.assertEqual(forecast.next_payday(date(2027,1,2)), date(2027,1,25))
        self.assertEqual(forecast.next_payday(date(2027,1,24)), date(2027,1,25))
        self.assertEqual(forecast.next_payday(date(2027,1,25)), date(2027,2,25))
        self.assertEqual(forecast.next_payday(date(2027,2,28)), date(2027,3,25))
        self.assertEqual(forecast.parse_daily_spend("0"), D("0.00"))
        self.assertEqual(forecast.parse_daily_spend("125.50"), D("125.50"))
        for val in ("NaN", "Infinity", "-1", "100001", "1.001", "garbage"):
            with self.subTest(val=val), self.assertRaises(ValueError):
                forecast.parse_daily_spend(val)
        for val in ("garbage", "2026-12-31", "2027-04-01"):
            with self.subTest(val=val), self.assertRaises(ValueError):
                forecast.parse_end(val, date(2026,12,31))

    def test_payday_summary_crosses_calendar_month_and_is_read_only(self):
        t = date(2027,1,1)
        start, end, payday = date(2026,12,25), date(2027,1,24), date(2027,1,25)
        self.assertEqual(forecast.cycle_start(t), start)
        self.assertEqual(forecast.cycle_start(date(2027,1,24)), start)
        self.assertEqual(forecast.cycle_start(payday), payday)
        client = TestClient(main.app)
        self.assertEqual(client.get("/api/payday").status_code,401)
        client.cookies.set(auth.COOKIE_NAME,auth.TOKEN)
        rows = [dict(category="Food",is_discretionary=True,currency="SGD",amount=D("100")),
                dict(category="Food",is_discretionary=True,currency="MYR",amount=D("100")),
                dict(category="Allowance",is_discretionary=False,currency="SGD",amount=D("1000")),
                dict(category="Transfer",is_discretionary=True,currency="SGD",amount=D("999"))]
        rates = {"SGD":D(1),"MYR":D("0.31")}
        with patch.object(main,"today",return_value=t), \
             patch.object(queries,"payday_day",return_value=25), \
             patch.object(queries,"dashboard",return_value={"net_cash":{"combined_sgd":D("10000")}}), \
             patch.object(queries,"category_spend_rows",return_value=rows) as spend, \
             patch.object(queries,"get_fx_rates",return_value=rates), \
             patch.object(queries,"upcoming_recurring_daily",return_value={end:D("500"), payday:D("3510")}) as planned, \
             patch.object(queries.db,"execute",side_effect=AssertionError("must not write")):
            result=client.get("/api/payday")
            self.assertEqual(result.status_code,200)
            self.assertEqual(result.json(),dict(date=t.isoformat(),cycle_start=start.isoformat(),
                payday=payday.isoformat(),payday_day=25,forecast_end=end.isoformat(),forecast_days=23,
                cycle_discretionary_sgd=131.0,cycle_days_elapsed=8,cycle_avg_daily_burn_sgd=16.38,current_cash_sgd=10000.0,
                projected_cash_sgd=6625.0,days_to_payday=24,daily_spend_sgd=125.0,
                future_planned_sgd=500.0,future_unplanned_sgd=2875.0))
            spend.assert_called_once_with(start,t)
            planned.assert_called_once_with(t,end,rates)
            self.assertEqual(client.get("/api/payday?daily_spend=100").json()["projected_cash_sgd"],7200.0)
            self.assertEqual(client.get("/api/payday?daily_spend=-1").status_code,400)

    def test_cycle_actuals_inclusive_reset_short_month_and_filtering(self):
        rows = [dict(category="Food",is_discretionary=True,currency="SGD",amount=D("70")),
                dict(category="Food",is_discretionary=True,currency="MYR",amount=D("100")),
                dict(category="Allowance",is_discretionary=False,currency="SGD",amount=D("1000")),
                dict(category="Transfer",is_discretionary=True,currency="SGD",amount=D("200")),
                dict(category="Credit Card Payment",is_discretionary=True,currency="SGD",amount=D("300"))]
        rates = {"SGD":D(1),"MYR":D(".31")}
        cases = [(date(2027,1,2),26,date(2026,12,26),8,D("12.62")),
                 (date(2027,1,26),26,date(2027,1,26),1,D("101.00")),
                 (date(2027,3,1),31,date(2027,2,28),2,D("50.50"))]
        for today, payday, start, days, avg in cases:
            with self.subTest(today=today), patch.object(queries,"category_spend_rows",return_value=rows) as spend:
                actuals = queries.payday_cycle_actuals(today,payday,rates)
                spend.assert_called_once_with(start,today)
                self.assertEqual(actuals,dict(cycle_start=start,cycle_days_elapsed=days,
                    cycle_discretionary_sgd=D("101.00"),cycle_avg_daily_burn_sgd=avg))
        with patch.object(queries,"category_spend_rows",return_value=[]):
            self.assertEqual(queries.payday_cycle_actuals(date(2027,1,26),26,rates)["cycle_avg_daily_burn_sgd"],D("0.00"))

    def test_configured_payday_rollover_and_short_month(self):
        self.assertEqual(forecast.cycle_start(date(2027,1,1),26),date(2026,12,26))
        self.assertEqual(forecast.next_payday(date(2027,1,1),26),date(2027,1,26))
        self.assertEqual(forecast.next_payday(date(2027,1,26),26),date(2027,2,26))
        self.assertEqual(forecast.cycle_start(date(2027,1,26),26),date(2027,1,26))
        self.assertEqual(forecast.next_payday(date(2027,2,1),31),date(2027,2,28))
        self.assertEqual(forecast.next_payday(date(2028,2,27),31),date(2028,2,29))
        self.assertEqual(forecast.cycle_start(date(2027,3,1),31),date(2027,2,28))
        self.assertEqual(forecast.next_payday(date(2027,2,28),31),date(2027,3,31))
        for bad in (0,32,True,2.5,"26"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                forecast.validate_payday_day(bad)

    def test_forecast_stops_day_before_and_zero_days_on_eve(self):
        t=date(2027,1,1)
        self.assertEqual(forecast.default_end(t,26), date(2027,1,25))
        self.assertEqual(forecast.default_end(date(2027,1,26),26),date(2027,2,25))
        self.assertEqual(forecast.default_end(date(2027,2,1),31),date(2027,2,27))
        self.assertEqual(forecast.default_end(date(2028,2,27),31),date(2028,2,28))
        eve=date(2027,1,25)
        self.assertEqual(forecast.default_end(eve,26),eve)
        result=forecast.project(eve,eve,D("5729.90"),D(125),{date(2027,1,26):D(3510)})
        self.assertEqual(result["ending_balance"],D("5729.90"))
        self.assertEqual(result["days"],0)
        self.assertEqual(result["planned_total"],D(0))
        self.assertEqual(result["unplanned_total"],D(0))
        self.assertEqual(len(result["points"]),1)
        svg=charts.calendar_cash_forecast_chart([],[],result["points"],eve.replace(day=1),cur_label="January",prev_label="December")
        self.assertIn("Actual 25 Jan 2027",svg)

    def test_shared_payday_settings_ui_and_api(self):
        client=TestClient(main.app)
        self.assertEqual(client.get("/api/settings/payday").status_code,401)
        self.assertEqual(client.put("/api/settings/payday",json={"payday_day":26}).status_code,401)
        client.cookies.set(auth.COOKIE_NAME,auth.TOKEN)
        setting=[25]
        def setter(day):
            setting[0]=day
            return day
        with patch.object(queries,"payday_day",side_effect=lambda:setting[0]), \
             patch.object(queries,"set_payday_day",side_effect=setter) as write, \
             patch.object(queries,"accounts",return_value=[]), \
             patch.object(queries,"categories",return_value=[]), \
             patch.object(queries,"latest_balances",return_value=[]):
            self.assertEqual(client.get("/api/settings/payday").json(),{"payday_day":25})
            self.assertEqual(client.put("/api/settings/payday",json={"payday_day":26}).json(),{"payday_day":26})
            self.assertIn('value="26"',client.get("/settings/payday").text)
            for bad in (0,32,True,2.5,"26"):
                self.assertEqual(client.put("/api/settings/payday",json={"payday_day":bad}).status_code,422)
            self.assertEqual(write.call_count,1)
            result=client.post("/settings/payday",data={"payday_day":"27"},follow_redirects=False)
            self.assertEqual(result.status_code,303)
            self.assertEqual(client.get("/api/settings/payday").json(),{"payday_day":27})
            self.assertEqual(client.post("/settings/payday",data={"payday_day":"32"}).status_code,400)
            self.assertEqual(write.call_count,2)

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
             patch.object(queries,"payday_day",return_value=25), \
             patch.object(queries,"net_cash",return_value={"SGD":D("10000"),"MYR":D(0)}), \
             patch.object(queries,"fx_rate",return_value=D(".31")), \
             patch.object(queries,"balance_history_range",side_effect=lambda a,b: [{"snap_date":b,"combined_sgd":D("10000") if b == today else D("8800")}]) as history, \
             patch.object(queries,"daily_spend",return_value={today:D(200)}) as daily, \
             patch.object(queries,"category_spend_rows",return_value=[dict(category="Food",is_discretionary=True,currency="SGD",amount=D(700))]) as cycle_spend, \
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
            planned.assert_called_once_with(today,date(2027,1,24),{"SGD":D(1)})
            # Tile is available even when the optional line is hidden.
            self.assertIn("Projected cash · 24 Jan 2027",off.text)
            self.assertIn('name="daily_spend"',off.text)
            self.assertIn("Fixed unplanned × 24d (125.00/day)",off.text)
            self.assertIn("Planned −S$342.71",off.text)
            self.assertIn("Unplanned −S$3,000.00",off.text)
            self.assertIn("S$6,657.29",off.text)  # 10,000 - 342.71 - 24 × 125
            self.assertIn("Avg daily burn · payday cycle",off.text)
            self.assertIn("100.00",off.text)  # 700 / 7 days, not calendar MTD 6.45
            self.assertIn("25 Dec–31 Dec (7d)",off.text)
            cycle_spend.assert_called_once_with(date(2026,12,25),today)
            daily.assert_called_once_with(date(2026,12,25),today,discretionary_only=True)
            self.assertEqual(history.call_args_list[0].args,(date(2026,12,25),today))
            self.assertEqual(history.call_args_list[1].args,(date(2026,11,25),date(2026,12,24)))
            self.assertIn("Total cycle spend",off.text)
            self.assertIn("Spend by category · pay cycle",off.text)
            self.assertIn("Daily discretionary spend · pay cycle",off.text)
            self.assertNotIn("Total MTD",off.text)
            self.assertIn("700.00",off.text)
            self.assertIn('7<span class="t-of">/ 31',off.text)
            on=client.get("/?forecast_view=1")
            self.assertEqual(on.status_code,200)
            self.assertIn("6,657.29",on.text)
            self.assertIn("24 Jan 2027",on.text)
            self.assertIn("S$6,657.29",on.text)
            self.assertNotIn("Projected spend",on.text)
            self.assertNotIn("forecast-results",on.text)
            self.assertEqual(on.text.count("Projected cash · 24 Jan 2027"),1)
            import re
            tile = r'<div class="tile accent has-tooltip" tabindex="0">.*?</div>\s*</section>'
            self.assertEqual(re.search(tile,off.text,re.S).group(),re.search(tile,on.text,re.S).group())
            self.assertIn("Fixed unplanned × 24d (125.00/day)",on.text)
            self.assertEqual(on.text.count('class="chart forecast-chart"'),1)
            self.assertIn("25 Dec 2026–24 Jan 2027",on.text)
            self.assertIn("25 Nov 2026–24 Dec 2026",on.text)
            self.assertIn("Forecast to 24 Jan",on.text)
            self.assertIn("Daily discretionary spend",on.text)
            # Old custom cutoff query is ignored: payday is the only endpoint.
            custom=client.get("/?forecast_view=1&daily_spend=100&forecast_end=2027-01-16")
            self.assertEqual(custom.status_code,200)
            self.assertIn("7,257.29",custom.text)
            self.assertIn("S$7,257.29",custom.text)
            self.assertIn("tally_forecast_spend=100.00",custom.headers["set-cookie"])
            hidden=client.get("/?forecast_view=0")
            self.assertNotIn('class="chart forecast-chart"',hidden.text)
            self.assertIn("S$7,257.29",hidden.text)
            custom_hidden=client.get("/?forecast_view=0&daily_spend=90")
            self.assertNotIn('class="chart forecast-chart"',custom_hidden.text)
            self.assertIn("S$7,497.29",custom_hidden.text)
            self.assertIn('value="90.00"',custom_hidden.text)
            again=client.get("/?forecast_view=1&daily_spend=100")
            self.assertIn('value="100.00"',again.text)
            historical=client.get("/?cycle=2026-11-25&forecast_view=1")
            self.assertNotIn('class="chart forecast-chart"',historical.text)
            self.assertIn("Show forecast on current pay cycle",historical.text)
            self.assertIn("Closing cash · 24 Dec 2026",historical.text)
            self.assertIn("S$8,800.00",historical.text)
            self.assertNotIn("Projected cash · ",historical.text)
            self.assertEqual(cycle_spend.call_args.args,(date(2026,11,25),date(2026,12,24)))
            self.assertEqual(daily.call_args.args,(date(2026,11,25),date(2026,12,24)))
            self.assertIn('30<span class="t-of">/ 30',historical.text)
            self.assertIn("Closing cash · 24 Dec 2026",client.get("/?month=2026-11").text)
            self.assertIn("Projected cash · 24 Jan 2027",client.get("/?cycle=2030-01-25").text)
            invalid=client.get("/?forecast_view=1&daily_spend=-1")
            self.assertIn("Daily spend must be",invalid.text)
            self.assertNotIn('class="chart forecast-chart"',invalid.text)
            self.assertIn("S$7,257.29",invalid.text)

    def test_overlay_february_extension_and_same_day_anchor(self):
        from xml.etree import ElementTree as ET
        today=date(2027,2,28)
        end=forecast.default_end(today)
        p=forecast.project(today,end,D(12397),D(125),{date(2027,3,6):D(2000)})
        previous=[(f"{i+1} Jan",D(14000-i*50)) for i in range(31)]
        current=[(f"{i+1} Feb",D(13000-i*20)) for i in range(28)]+[None]*3
        svg=charts.calendar_cash_forecast_chart(current,previous,p["points"],today.replace(day=1),
                                               cur_label="February 2027",prev_label="January 2027")
        root=ET.fromstring(svg)
        self.assertEqual(root.attrib["class"],"chart forecast-chart")
        self.assertIn("January 2027",svg)
        self.assertIn("February 2027",svg)
        self.assertIn("Forecast to 24 Mar",svg)
        self.assertIn("Actual 28 Feb 2027 · S$12,397.00",svg)
        self.assertIn("scheduled S$2,000.00",svg)
        self.assertIn('stroke-dasharray="6 4"',svg)
        ns={"s":"http://www.w3.org/2000/svg"}
        import re
        polylines=re.findall(r'<polyline points="([^"]+)"[^>]*stroke="([^"]+)"',svg)
        lines={color:[float(v.split(',')[0]) for v in coords.split()] for coords,color in polylines}
        self.assertEqual(lines["#3b82f6"][-1],lines["#f59e0b"][0])
        # Forecast extends past the 31-day previous-month comparison slots.
        self.assertGreater(lines["#f59e0b"][-1],lines["#94a3b8"][-1])
        self.assertEqual(lines["#f59e0b"],sorted(lines["#f59e0b"]))

    def test_payday_cycle_overlay_aligns_by_elapsed_day_and_stops_before_payday(self):
        import re
        from xml.etree import ElementTree as ET
        start,end = date(2027,1,26),date(2027,2,25)
        prev_start,prev_end = date(2026,12,26),date(2027,1,25)
        t = date(2027,2,2)
        p=forecast.project(t,end,D(12000),D(125),{date(2027,2,6):D(500),date(2027,2,26):D(900)})
        current=[(str(i+1),D(14000-i*50)) for i in range(8)]+[None]*23
        previous=[(str(i+1),D(15000-i*100)) for i in range(31)]
        svg=charts.payday_cash_chart(current,previous,p["points"],start,end,prev_start,prev_end)
        self.assertEqual(ET.fromstring(svg).attrib["class"],"chart forecast-chart")
        self.assertIn("Forecast to 25 Feb",svg)
        self.assertIn("Actual 02 Feb 2027 · S$12,000.00",svg)
        self.assertIn("scheduled S$500.00",svg)
        self.assertNotIn("scheduled S$900.00",svg)
        lines={color:[float(v.split(',')[0]) for v in coords.split()]
               for coords,color in re.findall(r'<polyline points="([^"]+)"[^>]*stroke="([^"]+)"',svg)}
        self.assertEqual(lines["#3b82f6"][-1],lines["#f59e0b"][0])
        self.assertEqual(lines["#f59e0b"][-1],lines["#94a3b8"][-1])
        self.assertEqual(lines["#3b82f6"][0],lines["#94a3b8"][0])
        no_forecast=charts.payday_cash_chart(current,previous,[],start,end,prev_start,prev_end)
        self.assertNotIn("Forecast to",no_forecast)
        self.assertIn("cycle-chart",no_forecast)

    def test_short_cycle_uses_real_day_count(self):
        start,end=date(2027,2,26),date(2027,3,25)
        prev_start,prev_end=date(2027,1,26),date(2027,2,25)
        p=forecast.project(start,end,D(10000),D(125),{})
        svg=charts.payday_cash_chart([None]*28,[("day",10000)]*31,p["points"],start,end,prev_start,prev_end)
        self.assertIn("Forecast to 25 Mar",svg)
        self.assertNotIn("Forecast 26 Mar",svg)
        self.assertIn("25 Mar",svg)
        self.assertEqual(p["days"],27)
        self.assertEqual(p["ending_balance"],D("6625"))
        # Clamping a 31st payday in February resets the selected period correctly.
        self.assertEqual(forecast.cycle_start(date(2027,3,1),31),date(2027,2,28))
        self.assertEqual(forecast.default_end(date(2027,3,1),31),date(2027,3,30))

    def test_explicit_chart_only_income_allocation(self):
        import json,os
        from datetime import timedelta
        start=date(2026,1,24)
        original=[dict(snap_date=start+timedelta(days=i),combined_sgd=D(v))
                  for i,v in enumerate(("5000","5900","5800","5500"))]
        txn=dict(txn_id="synthetic-income",txn_date=date(2026,1,25),flow="income",
                 category="Allowance",amount=D("900"),currency="SGD",source="manual")
        conf={"synthetic-income":{"actual_date":"2026-01-25","reporting_date":"2026-01-26"}}
        with patch.dict(os.environ,{"TALLY_CASH_REPORTING_DATES":json.dumps(conf)}), \
             patch.object(queries,"_today",return_value=date(2026,1,27)), \
             patch.object(queries,"balance_history_range",return_value=original), \
             patch.object(queries,"get_fx_rates",return_value={"SGD":D(1)}), \
             patch.object(queries.db,"query",return_value=[txn]) as read, \
             patch.object(queries.db,"execute",side_effect=AssertionError("must not write")):
            out=queries.cash_reporting_history(start,date(2026,1,27))
            self.assertEqual([r["combined_sgd"] for r in out],[D(5000),D(5000),D(5800),D(5500)])
            self.assertEqual([r["reporting_adjustment_sgd"] for r in out],[D(0),D(900),D(0),D(0)])
            self.assertEqual(original[1]["combined_sgd"],D(5900))
            self.assertEqual(read.call_args.args[1],{"ids":["synthetic-income"]})

    def test_no_allocation_or_ineligible_transaction_preserves_history(self):
        import json,os
        d=date(2026,1,25)
        original=[dict(snap_date=d,combined_sgd=D(5900))]
        conf={"synthetic-income":{"actual_date":"2026-01-25","reporting_date":"2026-01-26"}}
        txn=dict(txn_id="synthetic-income",txn_date=d,flow="income",
                 category="Transfer",amount=D(900),currency="SGD",source="manual")
        with patch.object(queries,"_today",return_value=date(2026,1,27)), \
             patch.object(queries,"balance_history_range",return_value=original), \
             patch.object(queries,"get_fx_rates",return_value={"SGD":D(1)}), \
             patch.object(queries.db,"query",return_value=[txn]) as read:
            with patch.dict(os.environ,{"TALLY_CASH_REPORTING_DATES":"{}"}):
                self.assertEqual(queries.cash_reporting_history(d,d),original)
                read.assert_not_called()
            with patch.dict(os.environ,{"TALLY_CASH_REPORTING_DATES":json.dumps(conf)}):
                self.assertEqual(queries.cash_reporting_history(d,d)[0]["combined_sgd"],D(5900))
                self.assertEqual(queries.cash_reporting_history(date(2026,1,26),date(2026,1,26)),original)
            with patch.dict(os.environ,{"TALLY_CASH_REPORTING_DATES":"not JSON"}):
                self.assertEqual(queries.cash_reporting_history(d,d),original)

    def test_allocation_uses_actual_transaction_amount_and_fx_not_hardcoded(self):
        import json,os
        d=date(2026,1,24)
        original=[dict(snap_date=d,combined_sgd=D("6000.01")),dict(snap_date=date(2026,1,25),combined_sgd=D("5990.01"))]
        txn=dict(txn_id="salary-myr",txn_date=d,flow="income",category="Allowance",
                 amount=D("333.33"),currency="MYR",source="manual")
        conf={"salary-myr":{"actual_date":"2026-01-24","reporting_date":"2026-01-26"}}
        with patch.dict(os.environ,{"TALLY_CASH_REPORTING_DATES":json.dumps(conf)}), \
             patch.object(queries,"_today",return_value=date(2026,1,27)), \
             patch.object(queries,"balance_history_range",return_value=original), \
             patch.object(queries,"get_fx_rates",return_value={"SGD":D(1),"MYR":D(".30")}), \
             patch.object(queries.db,"query",return_value=[txn]):
            out=queries.cash_reporting_history(d,date(2026,1,25))
            self.assertEqual([r["combined_sgd"] for r in out],[D("5900.01"),D("5890.01")])
