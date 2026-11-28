import hashlib
import json
import unittest
from uuid import uuid4

from sana_core.context import BusinessContext
from sana_core.legacy_import import LegacyImportError, LegacyImportRepository
from sana_core.legacy_import_reader import LegacySourceRecord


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


class ExistingMappingCursor:
    def __init__(self, stored_hash, status="imported"):
        self.stored_hash = stored_hash
        self.status = status
        self.query = ""
    def execute(self, query, _params=None):
        self.query = query
    def fetchone(self):
        if "SELECT status,source_system_code" in self.query:
            return ("running", "matin_sqlite")
        if "SELECT id,target_entity,target_record_id,source_checksum" in self.query:
            return (uuid4(), "sana_party", uuid4(), self.stored_hash, self.status)
        raise AssertionError("Unexpected query.")
    def close(self):
        pass


class ExistingMappingConnection:
    def __init__(self, stored_hash, status="imported"):
        self.stored_hash = stored_hash
        self.status = status
    def cursor(self):
        return ExistingMappingCursor(self.stored_hash, self.status)


def payload_hash(payload):
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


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

    def test_import_record_rejects_payload_mutated_after_hashing(self):
        payload = {"id": 12}
        record = LegacySourceRecord("customers", "12", payload, payload_hash(payload))
        payload["id"] = 13
        with self.assertRaises(LegacyImportError):
            self.repository.import_record(
                self.connection, self.context, batch_id=uuid4(), source_record=record,
                mapper=lambda *_args: ("sana_party", uuid4()),
            )

    def test_import_retry_reuses_existing_mapping_without_calling_mapper(self):
        digest = payload_hash({"id": 12})
        record = LegacySourceRecord("customers", "12", {"id": 12}, digest)
        mapping, created = self.repository.import_record(
            ExistingMappingConnection(digest), self.context,
            batch_id=uuid4(), source_record=record,
            mapper=lambda *_args: self.fail("Mapper must not run for an existing mapping."),
        )
        self.assertFalse(created)
        self.assertEqual(mapping.source_payload_sha256, digest)

    def test_import_retry_rejects_staged_or_rejected_mapping(self):
        digest = payload_hash({"id": 12})
        record = LegacySourceRecord("customers", "12", {"id": 12}, digest)
        with self.assertRaises(LegacyImportError):
            self.repository.import_record(
                ExistingMappingConnection(digest, status="staged"), self.context,
                batch_id=uuid4(), source_record=record,
                mapper=lambda *_args: ("sana_party", uuid4()),
            )

    def test_import_retry_rejects_changed_source_payload(self):
        digest = payload_hash({"id": 12})
        record = LegacySourceRecord("customers", "12", {"id": 12}, digest)
        with self.assertRaises(LegacyImportError):
            self.repository.import_record(
                ExistingMappingConnection("b" * 64), self.context,
                batch_id=uuid4(), source_record=record,
                mapper=lambda *_args: ("sana_party", uuid4()),
            )

    def test_approval_requires_authenticated_actor(self):
        anonymous = BusinessContext(self.context.business_instance_id)
        with self.assertRaises(LegacyImportError):
            self.repository.approve(self.connection, anonymous, batch_id=uuid4())


if __name__ == "__main__":
    unittest.main()
