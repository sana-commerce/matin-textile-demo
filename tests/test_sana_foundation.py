import sqlite3
import unittest

from sana_foundation import (
    init_foundation, get_configuration, update_configuration,
    validate_configuration,
)

class SanaConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        init_foundation(self.conn)

    def tearDown(self):
        self.conn.close()

    def test_defaults_are_seeded(self):
        config = get_configuration(self.conn)
        self.assertEqual(config["default_language"], "fa")
        self.assertEqual(config["secondary_language"], "en")
        self.assertTrue(config["whole_roll_sales"])

    def test_update_persists_and_audits(self):
        changed = update_configuration(
            self.conn, "business_display_name", "SANA Demo", 7
        )
        self.conn.commit()
        self.assertTrue(changed)
        self.assertEqual(get_configuration(self.conn)["business_display_name"], "SANA Demo")
        audit = self.conn.execute(
            "SELECT config_key,changed_by FROM sana_configuration_audit"
        ).fetchone()
        self.assertEqual(audit["config_key"], "business_display_name")
        self.assertEqual(audit["changed_by"], 7)

    def test_same_value_does_not_create_audit_noise(self):
        update_configuration(self.conn, "default_language", "fa", 7)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM sana_configuration_audit").fetchone()[0],
            0,
        )

    def test_invalid_choice_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_configuration("default_language", "xx")

    def test_boolean_requires_boolean(self):
        with self.assertRaises(ValueError):
            validate_configuration("whole_roll_sales", "true")

if __name__ == "__main__":
    unittest.main()
