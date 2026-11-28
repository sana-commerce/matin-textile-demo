"""Configuration tests for the SANA PostgreSQL connection factory."""
import unittest

from sana_accounting.database import (
    DatabaseConfigurationError,
    resolve_database_dsn,
)


class SanaDatabaseConfigurationTests(unittest.TestCase):
    def test_requires_explicit_postgresql_url(self):
        with self.assertRaises(DatabaseConfigurationError):
            resolve_database_dsn({})

    def test_rejects_non_postgresql_url(self):
        with self.assertRaises(DatabaseConfigurationError):
            resolve_database_dsn({"SANA_DATABASE_URL": "sqlite:///demo.db"})

    def test_accepts_local_postgresql_url(self):
        dsn = resolve_database_dsn({
            "SANA_DATABASE_URL": "postgresql://sana:secret@localhost:5432/sana"
        })
        self.assertTrue(dsn.startswith("postgresql://"))
        self.assertNotIn("sslmode=", dsn)

    def test_hosted_database_requires_tls(self):
        env = {
            "SANA_DATABASE_URL": "postgresql://sana:secret@db.example:5432/sana",
            "RENDER": "true",
        }
        with self.assertRaises(DatabaseConfigurationError):
            resolve_database_dsn(env)
        env["SANA_DATABASE_SSLMODE"] = "require"
        self.assertIn("sslmode=require", resolve_database_dsn(env))

    def test_invalid_sslmode_is_not_silently_accepted_on_hosted(self):
        with self.assertRaises(DatabaseConfigurationError):
            resolve_database_dsn({
                "DATABASE_URL": "postgresql://sana:secret@db.example:5432/sana",
                "RENDER_SERVICE_ID": "srv-test",
                "SANA_DATABASE_SSLMODE": "disable",
            })


if __name__ == "__main__":
    unittest.main()
