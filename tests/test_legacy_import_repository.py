import unittest
from uuid import uuid4

from sana_core.context import BusinessContext
from sana_core.legacy_import import LegacyImportError, LegacyImportRepository


class NoDatabaseConnection:
    def cursor(self):
        raise AssertionError("Validation should fail before opening a cursor.")


class RecordingCursor:
    rowcount = 1
    def execute(self, *_args):
        pass
    def close(self):
        pass


class RecordingConnection:
    def cursor(self):
        return RecordingCursor()


class LegacyImportRepositoryValidationTests(unittest.TestCase):
    def setUp(self):
        self.repository = LegacyImportRepository()
        self.context = BusinessContext(uuid4(), actor_user_id=uuid4())
        self.connection = NoDatabaseConnection()

    def test_batch_requires_sha256_source_fingerprint(self):
        with self.assertRaises(LegacyImportError):
            self.repository.create_batch(
                self.connection, self.context,
                source_system_code="matin_sqlite", source_fingerprint="not-a-hash"
            )

    def test_validation_requires_clean_dry_run_report(self):
        with self.assertRaises(LegacyImportError):
            self.repository.mark_validated(
                self.connection, self.context, batch_id=uuid4(),
                validation_report={"warnings": [], "missing_tables": []}
            )

    def test_validation_rejects_warnings_even_if_ready_flag_is_set(self):
        with self.assertRaises(LegacyImportError):
            self.repository.mark_validated(
                self.connection, self.context, batch_id=uuid4(),
                validation_report={
                    "ready_for_mapping_design": True,
                    "warnings": ["financial mismatch"],
                    "missing_tables": [],
                }
            )

    def test_clean_core_report_allows_absent_optional_tables(self):
        self.repository.mark_validated(
            RecordingConnection(), self.context, batch_id=uuid4(),
            validation_report={
                "ready_for_mapping_design": True,
                "warnings": [],
                "missing_tables": ["portal_accounts", "portal_registration_otps"],
            },
        )

    def test_mapping_rejects_unsafe_entity_names(self):
        with self.assertRaises(LegacyImportError):
            self.repository.record_mapping(
                self.connection, self.context, batch_id=uuid4(),
                source_table="customers; DROP TABLE users", source_primary_key="1",
                target_table="sana_party", target_id=uuid4(),
                source_payload_sha256="a" * 64,
            )

    def test_approval_requires_authenticated_actor(self):
        anonymous = BusinessContext(self.context.business_instance_id)
        with self.assertRaises(LegacyImportError):
            self.repository.approve(self.connection, anonymous, batch_id=uuid4())


if __name__ == "__main__":
    unittest.main()
