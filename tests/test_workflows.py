import re
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from km_baaz import create_app


class PharmacyWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        database_path = str(Path(self.temporary_directory.name) / "test.sqlite3")
        self.app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "test-secret-key",
                "DATABASE": database_path,
            }
        )
        self.client = self.app.test_client()
        self.database_path = database_path
        self._create_store()

    def tearDown(self):
        self.temporary_directory.cleanup()

    def _token(self, path):
        response = self.client.get(path)
        token = re.search(
            r'name="csrf_token" value="([^"]+)"',
            response.get_data(as_text=True),
        )
        self.assertIsNotNone(token, f"CSRF token not found on {path}")
        return token.group(1)

    def _post(self, path, data):
        values = dict(data)
        values["csrf_token"] = self._token(path)
        return self.client.post(path, data=values, follow_redirects=True)

    def _create_store(self):
        response = self._post(
            "/setup",
            {
                "store_name": "Test Pharmacy",
                "username": "owner",
                "password": "secure-test-password",
                "confirmation": "secure-test-password",
                "gst_mode": "inclusive",
                "gst_supply_type": "intra_state",
            },
        )
        self.assertEqual(response.status_code, 200)

    def _create_item_and_stock(self):
        self._post(
            "/gst-categories",
            {"name": "Test GST 12.5", "rate": "12.5"},
        )
        with closing(sqlite3.connect(self.database_path)) as database:
            category_id = database.execute(
                "SELECT id FROM gst_categories WHERE name = ?",
                ("Test GST 12.5",),
            ).fetchone()[0]

        self._post(
            "/items",
            {
                "name": "Test Medicine 10mg",
                "generic_name": "Test active ingredient",
                "manufacturer": "Test Manufacturer",
                "gst_category_id": str(category_id),
                "base_unit": "tablet",
                "secondary_unit": "strip",
                "conversion_factor": "10",
            },
        )
        with closing(sqlite3.connect(self.database_path)) as database:
            item_id = database.execute(
                "SELECT id FROM items WHERE name = ?", ("Test Medicine 10mg",)
            ).fetchone()[0]

        self._post(
            "/stock",
            {
                "item_id": str(item_id),
                "movement_type": "opening",
                "batch_no": "BATCH-001",
                "quantity": "4",
                "mrp": "112.00",
                "purchase_price": "50.00",
                "manufacture_date": "2024-01-01",
                "expiry_date": "2027-12-31",
                "rack_number": "A1",
                "note": "Opening stock",
            },
        )
        with closing(sqlite3.connect(self.database_path)) as database:
            batch_id = database.execute(
                "SELECT id FROM batches WHERE item_id = ?", (item_id,)
            ).fetchone()[0]
        return item_id, batch_id

    def test_setup_gst_catalog_stock_sale_receipt_and_stock_balance(self):
        _item_id, batch_id = self._create_item_and_stock()
        self._post(
            "/customers",
            {"name": "Asha Customer", "mobile": "9876543210", "address": ""},
        )
        with closing(sqlite3.connect(self.database_path)) as database:
            customer_id = database.execute(
                "SELECT id FROM customers WHERE mobile = ?", ("9876543210",)
            ).fetchone()[0]

        response = self._post(
            "/sales/new",
            {
                "batch_id": [str(batch_id)],
                "quantity": ["2"],
                "discount_percent": ["10"],
                "customer_id": str(customer_id),
                "payment_method_id": "1",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("Receipt KB-", response.get_data(as_text=True))
        self.assertIn("Rs. 201.60", response.get_data(as_text=True))

        with closing(sqlite3.connect(self.database_path)) as database:
            stock = database.execute(
                "SELECT quantity FROM batches WHERE id = ?", (batch_id,)
            ).fetchone()[0]
            sale = database.execute(
                "SELECT subtotal_paise, discount_paise, taxable_paise, cgst_paise, "
                "sgst_paise, total_paise FROM sales"
            ).fetchone()
            selling_price = database.execute(
                "SELECT selling_paise FROM sale_items"
            ).fetchone()[0]
            customer_savings = database.execute(
                "SELECT SUM(discount_paise) FROM sales WHERE customer_id = ?",
                (customer_id,),
            ).fetchone()[0]

        self.assertEqual(stock, "2")
        self.assertEqual(sale, (22400, 2240, 17920, 1120, 1120, 20160))
        self.assertEqual(selling_price, 10080)
        self.assertEqual(customer_savings, 2240)

        rejected = self._post(
            "/sales/new",
            {
                "batch_id": [str(batch_id)],
                "quantity": ["3"],
                "discount_percent": ["0"],
                "customer_id": "",
                "payment_method_id": "1",
            },
        )
        self.assertIn("Only 2 units remain", rejected.get_data(as_text=True))
        duplicate_batch_lines = self._post(
            "/sales/new",
            {
                "batch_id": [str(batch_id), str(batch_id)],
                "quantity": ["2", "1"],
                "discount_percent": ["0", "0"],
                "customer_id": "",
                "payment_method_id": "1",
            },
        )
        self.assertIn("Only 0 units remain", duplicate_batch_lines.get_data(as_text=True))
        with closing(sqlite3.connect(self.database_path)) as database:
            self.assertEqual(database.execute("SELECT COUNT(*) FROM sales").fetchone()[0], 1)
            self.assertEqual(
                database.execute(
                    "SELECT quantity FROM batches WHERE id = ?", (batch_id,)
                ).fetchone()[0],
                "2",
            )

    def test_cashier_cannot_open_admin_stock_page_and_invalid_csrf_is_rejected(self):
        users_token = self._token("/users")
        self.client.post(
            "/users",
            data={
                "csrf_token": users_token,
                "username": "cashier1",
                "password": "secure-cashier-password",
                "role": "cashier",
            },
        )
        logout_token = self._token("/dashboard")
        self.client.post("/logout", data={"csrf_token": logout_token})
        login_token = self._token("/login")
        self.client.post(
            "/login",
            data={
                "csrf_token": login_token,
                "username": "cashier1",
                "password": "secure-cashier-password",
            },
        )

        self.assertEqual(self.client.get("/stock").status_code, 403)
        self.assertEqual(self.client.post("/customers", data={"name": "No token"}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
