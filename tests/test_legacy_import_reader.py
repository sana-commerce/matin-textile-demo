import sqlite3
import unittest

from sana_core.legacy_import_reader import (
    LegacySourceReadError,
    iter_legacy_records,
)


class LegacyImportReaderTests(unittest.TestCase):
    def make_db(self):
        connection = sqlite3.connect(":memory:")
        connection.executescript("""
          CREATE TABLE customers(id INTEGER PRIMARY KEY,name TEXT,phone TEXT);
          INSERT INTO customers VALUES (2,'Second','+98912');
          INSERT INTO customers VALUES (1,'First',NULL);
        """)
        return connection

    def test_reads_deterministic_rows_and_stable_payload_hashes(self):
        connection = self.make_db()
        first = list(iter_legacy_records(connection, "customers", batch_size=1))
        second = list(iter_legacy_records(connection, "customers", batch_size=2))
        self.assertEqual([row.source_primary_key for row in first], ["1", "2"])
        self.assertEqual(
            [row.payload_sha256 for row in first],
            [row.payload_sha256 for row in second],
        )
        self.assertEqual(first[0].payload["name"], "First")
        self.assertEqual(connection.execute("PRAGMA query_only").fetchone()[0], 0)
        self.assertEqual(connection.execute("SELECT COUNT(*) FROM customers").fetchone()[0], 2)
        connection.close()

    def test_rejects_tables_outside_import_allowlist(self):
        connection = self.make_db()
        with self.assertRaises(LegacySourceReadError):
            list(iter_legacy_records(connection, "users"))
        connection.close()

    def test_reports_missing_allowlisted_table_as_source_read_error(self):
        connection = self.make_db()
        with self.assertRaises(LegacySourceReadError):
            list(iter_legacy_records(connection, "suppliers"))
        connection.close()

    def test_rejects_invalid_batch_size(self):
        connection = self.make_db()
        with self.assertRaises(LegacySourceReadError):
            list(iter_legacy_records(connection, "customers", batch_size=0))
        connection.close()

    def test_restores_read_only_mode_after_early_iterator_close(self):
        connection = self.make_db()
        iterator = iter_legacy_records(connection, "customers", batch_size=1)
        next(iterator)
        iterator.close()
        self.assertEqual(connection.execute("PRAGMA query_only").fetchone()[0], 0)
        connection.close()


if __name__ == "__main__":
    unittest.main()
