import sqlite3
import tempfile
import unittest
from pathlib import Path

from sana_storage import (
    connect_database, initialize_metadata, database_health,
    create_backup, verify_backup,
)

class SanaStorageTests(unittest.TestCase):
    def test_schema_version_is_initialized_idempotently(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        self.assertEqual(initialize_metadata(conn), 1)
        self.assertEqual(initialize_metadata(conn), 1)
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM sana_schema_migrations").fetchone()[0],
            1,
        )
        self.assertTrue(database_health(conn)["ok"])
        conn.close()

    def test_file_database_uses_foreign_keys_and_wal(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "demo.sqlite3"
            conn = connect_database(path)
            self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
            initialize_metadata(conn)
            conn.execute("CREATE TABLE sample(id INTEGER PRIMARY KEY, value TEXT)")
            conn.execute("INSERT INTO sample(value) VALUES('persisted')")
            conn.commit()
            conn.close()
            reopened = connect_database(path)
            self.assertEqual(reopened.execute("SELECT value FROM sample").fetchone()[0], "persisted")
            reopened.close()

    def test_backup_is_consistent_and_verifiable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "main.sqlite3"
            conn = connect_database(source)
            initialize_metadata(conn)
            conn.execute("CREATE TABLE sample(id INTEGER PRIMARY KEY, value TEXT)")
            conn.execute("INSERT INTO sample(value) VALUES('backup me')")
            conn.commit()
            conn.close()
            backup = create_backup(source, root / "backups")
            self.assertTrue(backup.exists())
            self.assertTrue(verify_backup(backup))
            restored = sqlite3.connect(str(backup))
            self.assertEqual(restored.execute("SELECT value FROM sample").fetchone()[0], "backup me")
            restored.close()

if __name__ == "__main__":
    unittest.main()
