"""MCP planned-payment methods forward only the authenticated forecast API."""
import unittest
from unittest.mock import patch
from tally_mcp import server


class PlannedPaymentsMCP(unittest.TestCase):
    def test_list_get_create_update_delete(self):
        with patch.object(server,"_request",return_value={"ok":True}) as req:
            server.list_planned_payments()
            req.assert_called_with("GET","/api/planned-payments")
            server.get_planned_payment("R01")
            req.assert_called_with("GET","/api/planned-payments/R01")
            server.create_planned_payment("Hotel","example_card","Other",123.45,"OTC",True,
                                          start_date="2031-01-15")
            self.assertEqual(req.call_args.args,("POST","/api/planned-payments"))
            body=req.call_args.kwargs["json"]
            self.assertIs(body["external_pipeline"],True)
            self.assertEqual(body["start_date"],"2031-01-15")
            server.update_planned_payment("R01","a"*64,body)
            req.assert_called_with("PUT","/api/planned-payments/R01",
                                   json={"expected_revision":"a"*64,"payment":body})
            server.delete_planned_payment("R01","b"*64)
            req.assert_called_with("DELETE","/api/planned-payments/R01",
                                   json={"expected_revision":"b"*64})

if __name__=="__main__":
    unittest.main()
