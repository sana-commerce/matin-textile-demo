import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from decimal import Decimal

from sana_core.legacy_import_inspector import inspect_legacy_sqlite
from tools.legacy_import_dry_run import main as dry_run_main


def source_db():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript("""
      CREATE TABLE customers(id INTEGER PRIMARY KEY, name TEXT NOT NULL);
      CREATE TABLE products(id INTEGER PRIMARY KEY, name TEXT NOT NULL);
      CREATE TABLE orders(id INTEGER PRIMARY KEY, customer_id INTEGER REFERENCES customers(id));
      CREATE TABLE rolls(id INTEGER PRIMARY KEY, length_m REAL NOT NULL, status TEXT NOT NULL);
      CREATE TABLE order_items(
        id INTEGER PRIMARY KEY, order_id INTEGER REFERENCES orders(id),
        product_id INTEGER REFERENCES products(id), roll_id INTEGER REFERENCES rolls(id),
        quantity_m REAL NOT NULL, total INTEGER NOT NULL
      );
      CREATE TABLE invoices(
        id INTEGER PRIMARY KEY, order_id INTEGER UNIQUE REFERENCES orders(id),
        total INTEGER NOT NULL, currency TEXT NOT NULL DEFAULT 'TOMAN'
      );
      CREATE TABLE payments(
        id INTEGER PRIMARY KEY, invoice_id INTEGER REFERENCES invoices(id),
        amount INTEGER NOT NULL, status TEXT NOT NULL
      );
      INSERT INTO customers VALUES (1,'Customer');
      INSERT INTO products VALUES (1,'Fabric');
      INSERT INTO orders VALUES (1,1);
      INSERT INTO rolls VALUES (1,25.5,'available');
      INSERT INTO order_items VALUES (1,1,1,1,5.5,100);
      INSERT INTO invoices(id,order_id,total,currency) VALUES (1,1,100,'TOMAN');
      INSERT INTO payments VALUES (1,1,40,'cleared');
    """)
    return conn


class LegacyImportInspectorTests(unittest.TestCase):
    def test_dry_run_counts_and_reconciles_without_writing(self):
        conn = source_db()
        before = conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0]
        conn.execute("BEGIN")
        report = inspect_legacy_sqlite(conn)
        self.assertTrue(report.ready_for_mapping_design)
        self.assertEqual(report.financial.invoice_count, 1)
        self.assertEqual(report.financial.invoice_totals_by_currency, (("TOMAN", 1, 100),))
        self.assertEqual(report.financial.payment_totals_by_currency, (("TOMAN", 1, 40),))
        self.assertEqual(report.inventory.roll_count, 1)
        self.assertEqual(report.inventory.total_length, Decimal("25.5"))
        self.assertEqual(report.inventory.order_item_quantity, Decimal("5.5"))
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0], before)
        self.assertEqual(conn.execute("PRAGMA query_only").fetchone()[0], 0)
        self.assertTrue(conn.in_transaction)
        self.assertIn("portal_accounts", report.missing_tables)
        conn.close()

    def test_financial_totals_are_never_combined_across_currencies(self):
        conn = source_db()
        conn.executescript("""
          INSERT INTO customers VALUES (2,'Second Customer');
          INSERT INTO orders VALUES (2,2);
          INSERT INTO order_items VALUES (2,2,1,NULL,2,200);
          INSERT INTO invoices(id,order_id,total,currency) VALUES (2,2,200,'USD');
          INSERT INTO payments VALUES (2,2,25,'cleared');
        """)
        report = inspect_legacy_sqlite(conn)
        self.assertEqual(
            report.financial.invoice_totals_by_currency,
            (("TOMAN", 1, 100), ("USD", 1, 200)),
        )
        self.assertEqual(
            report.financial.payment_totals_by_currency,
            (("TOMAN", 1, 40), ("USD", 1, 25)),
        )
        conn.close()


    def test_detects_invoice_and_order_item_mismatch(self):
        conn = source_db()
        conn.execute("UPDATE invoices SET total=120")
        report = inspect_legacy_sqlite(conn)
        self.assertEqual(report.financial.invoice_order_mismatch_count, 1)
        self.assertFalse(report.ready_for_mapping_design)
        self.assertTrue(any("do not reconcile" in warning for warning in report.warnings))
        conn.close()

    def test_reports_foreign_key_violations(self):
        conn = source_db()
        conn.commit()
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("INSERT INTO payments VALUES (2,999,10,'cleared')")
        conn.commit()
        conn.execute("PRAGMA foreign_keys=ON")
        report = inspect_legacy_sqlite(conn)
        self.assertEqual(len(report.foreign_key_violations), 1)
        self.assertFalse(report.ready_for_mapping_design)
        conn.close()

    def test_table_fingerprints_are_repeatable(self):
        conn = source_db()
        first = inspect_legacy_sqlite(conn)
        second = inspect_legacy_sqlite(conn)
        first_hash = {x.table: x.sha256 for x in first.tables}
        second_hash = {x.table: x.sha256 for x in second.tables}
        self.assertEqual(first_hash, second_hash)
        conn.close()


    def test_cli_emits_json_and_returns_success_for_clean_source(self):
        source = source_db()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.sqlite3"
            target = sqlite3.connect(path)
            source.backup(target)
            target.close()
            output = StringIO()
            with redirect_stdout(output):
                code = dry_run_main(["--source", str(path)])
            self.assertEqual(code, 0)
            report = json.loads(output.getvalue())
            self.assertEqual(report["inspection"]["financial"]["invoice_totals_by_currency"][0][2], 100)
            self.assertEqual(len(report["source_fingerprint"]), 64)
        source.close()


if __name__ == "__main__":
    unittest.main()
