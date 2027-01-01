"""Authenticated forecast API contract; writes only disposable PostgreSQL fixtures."""
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from pathlib import Path

KEY = "tally_sk_synthetic_planned_fixture"
BASE = "/api/planned-payments"
BODY = dict(name="Synthetic Hotel", account_id="test", category="Other",
            amount="123.45", currency="SGD", charge_type="OTC",
            start_date="2031-01-15", external_pipeline=True)
URL = "postgresql:///tally_planned_api_test?host=/var/run/postgresql&user=postgres"


@unittest.skipUnless(os.getenv("TALLY_ISOLATED_POSTGRES_TEST") == "1",
                     "requires disposable network-disabled PostgreSQL")
class PlannedPaymentsAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        with psycopg.connect("postgresql:///postgres?host=/var/run/postgresql&user=postgres",
                             autocommit=True) as conn:
            conn.execute("CREATE DATABASE tally_planned_api_test")
        from app import auth, db, main, jobs, queries
        from fastapi.testclient import TestClient
        cls.auth, cls.db, cls.main, cls.jobs, cls.queries = auth, db, main, jobs, queries
        cls.previous_key, cls.previous_dsn = auth.API_KEY, db.DATABASE_URL
        auth.API_KEY, db.DATABASE_URL = KEY, URL
        db.open_pool()
        db.execute((Path(__file__).resolve().parents[1] / "schema.sql").read_text())
        queries.ensure_recurring_schema()
        queries.ensure_fx_schema()
        db.execute("INSERT INTO accounts(account_id,name,type) VALUES ('test','Synthetic','asset')")
        db.execute("INSERT INTO categories(name) VALUES ('Other')")
        cls.client = TestClient(main.app)
        cls.headers = {"Authorization": f"Bearer {KEY}"}

    @classmethod
    def tearDownClass(cls):
        cls.db.close_pool()
        cls.auth.API_KEY, cls.db.DATABASE_URL = cls.previous_key, cls.previous_dsn

    def setUp(self):
        self.db.execute("TRUNCATE recurring,transactions,balances")
        self.queries.upsert_balance(date(2030,12,31), "test", 1000, "SGD")

    def post(self, body=BODY):
        return self.client.post(BASE,json=body,headers=self.headers)

    def test_otc_external_projection_dedupe_and_no_ledger_write(self):
        self.assertEqual(self.client.get(BASE).status_code,401)
        self.assertEqual(self.client.post(BASE,json=BODY).status_code,401)
        self.assertEqual(self.client.post(BASE,json=BODY,headers={"X-API-Key":"wrong"}).status_code,401)
        r=self.post();self.assertEqual(r.status_code,201,r.text)
        p=r.json()["payment"];self.assertTrue(r.json()["created"])
        self.assertEqual(p["start_date"],"2031-01-15")
        self.assertEqual(p["end_date"],p["start_date"])
        self.assertEqual(p["charge_type"],"OTC")
        self.assertTrue(p["external_pipeline"])
        again=self.post();self.assertEqual(again.status_code,200,again.text)
        self.assertFalse(again.json()["created"])
        self.assertEqual(p["recur_id"],again.json()["payment"]["recur_id"])
        self.assertEqual(self.client.get(BASE,headers=self.headers).json()["count"],1)
        self.assertEqual(self.client.get(BASE+"/"+p["recur_id"],headers=self.headers).json()["payment"],p)
        self.assertEqual(self.queries.upcoming_recurring_sgd(date(2030,12,31),date(2031,1,31),{}),Decimal("123.45"))
        self.assertEqual(self.queries.upcoming_recurring_sgd(date(2031,1,15),date(2031,2,28),{}),0)
        from unittest.mock import patch
        with patch.object(self.jobs,"_today",return_value=date(2031,1,15)):
            self.assertEqual(self.jobs.recurring_poster()["posted"],0)
        self.assertEqual(self.db.query_one("SELECT count(*) AS n FROM transactions")["n"],0)
        self.assertEqual(self.db.query_one("SELECT balance FROM balances")["balance"],1000)
        cap=self.client.get("/api/reference",headers=self.headers).json()["capabilities"]["planned_payments"]
        self.assertEqual(cap["version"],1)

    def test_guarded_update_delete_and_retained_history(self):
        p=self.post().json()["payment"];url=BASE+"/"+p["recur_id"]
        rev=p["revision"]
        r=self.client.put(url,json={"expected_revision":rev,"payment":dict(BODY,amount="124.00")},headers=self.headers)
        self.assertEqual(r.status_code,200,r.text);q=r.json()["payment"];self.assertTrue(r.json()["updated"])
        self.assertNotEqual(rev,q["revision"])
        self.assertEqual(self.client.put(url,json={"expected_revision":rev,"payment":dict(BODY,amount="125.00")},headers=self.headers).status_code,409)
        again=self.client.put(url,json={"expected_revision":rev,"payment":dict(BODY,amount="124.00")},headers=self.headers)
        self.assertFalse(again.json()["updated"])
        self.assertEqual(self.client.request("DELETE",url,json={"expected_revision":rev},headers=self.headers).status_code,409)
        self.db.execute("INSERT INTO transactions(txn_id,txn_date,account_id,flow,category,amount,currency,source) VALUES ('historical','2030-12-31','test','expense','Other',10,'SGD',%s)",("recurring:"+p["recur_id"],))
        self.assertEqual(self.client.request("DELETE",url,json={"expected_revision":q["revision"]},headers=self.headers).status_code,200)
        self.assertEqual(self.client.get(url,headers=self.headers).status_code,404)
        self.assertEqual(self.db.query_one("SELECT count(*) AS n FROM transactions")["n"],1)
        self.assertEqual(self.db.query_one("SELECT balance FROM balances")["balance"],1000)

    def test_strict_input_and_mrc(self):
        for changes in ({"amount":0},{"amount":-1},{"amount":"1.001"},
                        {"start_date":"2031-02-29"},{"start_date":"2031-1-15"},
                        {"start_date":None},{"end_date":"2031-02-01"},
                        {"external_pipeline":"false"},{"unexpected":True},
                        {"charge_type":"invalid"},{"account_id":"not-real"}):
            with self.subTest(changes=changes):
                self.assertIn(self.post(dict(BODY,**changes)).status_code,(400,422))
        self.assertEqual(self.client.get(BASE,headers=self.headers).json()["count"],0)
        m=dict(BODY,name="Synthetic MRC",charge_type="MRC",frequency="monthly",
               start_date=None,day_of_month=15,external_pipeline=False,amount="100")
        r=self.post(m);self.assertEqual(r.status_code,201,r.text)
        self.assertEqual(r.json()["payment"]["charge_type"],"MRC")
        self.assertEqual(self.queries.upcoming_recurring_sgd(date(2030,12,31),date(2031,2,28),{}),200)

    def test_arc_annual_forecast_and_legacy_mrc_normalization(self):
        a = dict(BODY, name="Annual", charge_type="ARC", frequency="yearly",
                 day_of_month=1, month_of_year=1, start_date="2032-01-01", external_pipeline=True)
        r=self.post(a); self.assertEqual(r.status_code,201,r.text)
        p=r.json()["payment"]
        self.assertEqual(p["charge_type"],"ARC")
        self.assertEqual(p["frequency"],"yearly")
        self.assertEqual(p["next_due"],"2032-01-01")
        self.assertEqual(self.queries.upcoming_recurring_sgd(date(2031,1,1),date(2031,12,31),{}),0)
        self.assertEqual(self.queries.upcoming_recurring_sgd(date(2031,12,31),date(2032,1,31),{}),Decimal("123.45"))
        from unittest.mock import patch
        with patch.object(self.jobs,"_today",return_value=date(2032,1,1)):
            self.assertEqual(self.jobs.recurring_poster()["posted"],0)
        self.assertEqual(self.db.query_one("SELECT count(*) AS n FROM transactions")["n"],0)
        self.assertEqual(self.post(dict(a,charge_type="MRC")).status_code,200)
        self.assertEqual(self.post(dict(a,frequency="monthly")).status_code,422)
        self.assertEqual(self.post(dict(a,month_of_year=None)).status_code,422)
        cap=self.client.get("/api/reference",headers=self.headers).json()["capabilities"]["planned_payments"]
        self.assertIn("ARC",cap["charge_types"])

    def test_simultaneous_exact_retries_are_one_definition(self):
        with ThreadPoolExecutor(max_workers=3) as pool:
            rs=list(pool.map(lambda _:self.post(),range(3)))
        self.assertEqual(sorted(r.status_code for r in rs),[200,200,201])
        self.assertEqual(len({r.json()["payment"]["recur_id"] for r in rs}),1)
        self.assertEqual(len(self.queries.list_recurring()),1)

if __name__ == "__main__":
    unittest.main()
