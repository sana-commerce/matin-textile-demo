"""Caller-transaction-owned control plane for safe legacy record imports.

This module does not decide how business records are transformed. It records
operator approval and stable source-to-target identity mappings so import
mappers can be implemented and retried without duplicating destination rows.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Mapping
from uuid import UUID

from .context import BusinessContext
from .legacy_import_reader import LegacySourceRecord
from .repositories import AccessRepository, RepositoryError, _scope


class LegacyImportError(RepositoryError):
    """Legacy import state, approval, or idempotency validation failed."""


@dataclass(frozen=True)
class LegacyImportBatch:
    id: UUID
    status: str
    source_system_code: str
    source_fingerprint: str


@dataclass(frozen=True)
class LegacyRecordMapping:
    id: UUID
    source_table: str
    source_primary_key: str
    target_table: str
    target_id: UUID
    source_payload_sha256: str


class LegacyImportRepository:
    """All methods use the caller's connection; none commits or closes it."""

    _CODE = re.compile(r"^[a-z][a-z0-9_]{0,79}$")
    _SHA256 = re.compile(r"^[0-9a-f]{64}$")

    @staticmethod
    def _cursor(connection):
        return connection.cursor()

    def create_batch(self, connection, context: BusinessContext, *,
                     source_system_code: str, source_fingerprint: str,
                     source_schema_version: str | None = None) -> LegacyImportBatch:
        code = source_system_code.strip() if isinstance(source_system_code, str) else ""
        fingerprint = source_fingerprint.strip().lower() if isinstance(source_fingerprint, str) else ""
        if not code or len(code) > 60 or not self._SHA256.fullmatch(fingerprint):
            raise LegacyImportError("A source code and 64-character SHA-256 fingerprint are required.")
        if source_schema_version is not None and len(source_schema_version) > 80:
            raise LegacyImportError("Source schema version is too long.")
        cur = self._cursor(connection)
        try:
            cur.execute(
                """INSERT INTO sana_legacy_import_batch
                   (business_instance_id,source_system_code,source_schema_version,source_fingerprint,created_by)
                   VALUES (%s,%s,%s,%s,%s)
                   ON CONFLICT (business_instance_id,source_system_code,source_fingerprint)
                   DO NOTHING RETURNING id,status""",
                (_scope(context), code, source_schema_version, fingerprint,
                 str(context.actor_user_id) if context.actor_user_id else None),
            )
            row = cur.fetchone()
            if row is None:
                cur.execute(
                    """SELECT id,status,source_schema_version
                       FROM sana_legacy_import_batch
                       WHERE business_instance_id=%s AND source_system_code=%s
                         AND source_fingerprint=%s FOR UPDATE""",
                    (_scope(context), code, fingerprint),
                )
                row = cur.fetchone()
                if row is None or row[2] != source_schema_version:
                    raise LegacyImportError("Source fingerprint already exists with different schema metadata.")
            return LegacyImportBatch(UUID(str(row[0])), row[1], code, fingerprint)
        finally:
            cur.close()

    def mark_validated(self, connection, context: BusinessContext, *,
                       batch_id: UUID, validation_report: Mapping[str, Any]) -> None:
        if not isinstance(validation_report, Mapping):
            raise LegacyImportError("Validation report must be an object.")
        if validation_report.get("ready_for_mapping_design") is not True:
            raise LegacyImportError("A clean dry-run report is required before validation.")
        if validation_report.get("warnings") not in ([], ()):
            raise LegacyImportError("A dry-run report with warnings cannot be validated.")
        try:
            payload = json.dumps(dict(validation_report), ensure_ascii=False, sort_keys=True)
        except (TypeError, ValueError):
            raise LegacyImportError("Validation report must contain JSON-compatible values.") from None
        cur = self._cursor(connection)
        try:
            cur.execute(
                """UPDATE sana_legacy_import_batch SET status='validated',
                     validation_report=%s::jsonb
                   WHERE business_instance_id=%s AND id=%s AND status='draft'""",
                (payload, _scope(context), str(batch_id)),
            )
            if cur.rowcount != 1:
                raise LegacyImportError("Only a draft batch can be validated.")
        finally:
            cur.close()

    def approve(self, connection, context: BusinessContext, *, batch_id: UUID) -> None:
        if context.actor_user_id is None:
            raise LegacyImportError("An authenticated approving user is required.")
        try:
            AccessRepository().require_membership(connection, context)
        except RepositoryError as exc:
            raise LegacyImportError("An active business membership is required to approve an import.") from exc
        cur = self._cursor(connection)
        try:
            cur.execute(
                """UPDATE sana_legacy_import_batch
                   SET status='approved',approved_by=%s,approved_at=now()
                   WHERE business_instance_id=%s AND id=%s AND status IN ('validated','failed')""",
                (str(context.actor_user_id), _scope(context), str(batch_id)),
            )
            if cur.rowcount != 1:
                raise LegacyImportError("Only a validated batch can be approved.")
        finally:
            cur.close()

    def start(self, connection, context: BusinessContext, *, batch_id: UUID) -> None:
        cur = self._cursor(connection)
        try:
            cur.execute(
                """UPDATE sana_legacy_import_batch SET status='running',started_at=now(),
                     last_error=NULL
                   WHERE business_instance_id=%s AND id=%s AND status='approved'""",
                (_scope(context), str(batch_id)),
            )
            if cur.rowcount != 1:
                raise LegacyImportError("Only an approved batch can start.")
        finally:
            cur.close()

    def lookup_mapping(self, connection, context: BusinessContext, *,
                       batch_id: UUID, source_table: str, source_primary_key: str,
                       source_payload_sha256: str) -> LegacyRecordMapping | None:
        source_name = source_table.strip() if isinstance(source_table, str) else ""
        source_key = str(source_primary_key).strip()
        digest = source_payload_sha256.strip().lower() if isinstance(source_payload_sha256, str) else ""
        if not self._CODE.fullmatch(source_name) or not source_key or len(source_key) > 160:
            raise LegacyImportError("A valid source entity and record ID are required.")
        if not self._SHA256.fullmatch(digest):
            raise LegacyImportError("A valid source payload SHA-256 is required.")
        cur = self._cursor(connection)
        try:
            cur.execute(
                """SELECT status,source_system_code FROM sana_legacy_import_batch
                   WHERE business_instance_id=%s AND id=%s FOR UPDATE""",
                (_scope(context), str(batch_id)),
            )
            batch = cur.fetchone()
            if batch is None or batch[0] != "running":
                raise LegacyImportError("Mappings can only be read while a batch is running.")
            cur.execute(
                """SELECT id,target_entity,target_record_id,source_checksum,import_status
                   FROM sana_legacy_record_map
                   WHERE business_instance_id=%s AND source_system=%s
                     AND source_entity=%s AND source_record_id=%s""",
                (_scope(context), batch[1], source_name, source_key),
            )
            row = cur.fetchone()
            if row is None:
                return None
            if row[4] not in ("imported", "verified"):
                raise LegacyImportError("An existing source mapping is not in an import-complete state.")
            stored_digest = row[3].strip() if row[3] else None
            if stored_digest != digest:
                raise LegacyImportError("Legacy source record changed since its earlier import.")
            return LegacyRecordMapping(
                UUID(str(row[0])), source_name, source_key, row[1],
                UUID(str(row[2])), stored_digest,
            )
        finally:
            cur.close()

    def record_mapping(self, connection, context: BusinessContext, *,
                       batch_id: UUID, source_table: str, source_primary_key: str,
                       target_table: str, target_id: UUID,
                       source_payload_sha256: str) -> LegacyRecordMapping:
        source_name = source_table.strip() if isinstance(source_table, str) else ""
        target_name = target_table.strip() if isinstance(target_table, str) else ""
        source_key = str(source_primary_key).strip()
        digest = source_payload_sha256.strip().lower() if isinstance(source_payload_sha256, str) else ""
        if not self._CODE.fullmatch(source_name) or not self._CODE.fullmatch(target_name):
            raise LegacyImportError("Source and target entity names must be safe identifiers.")
        if not source_key or len(source_key) > 160 or not self._SHA256.fullmatch(digest):
            raise LegacyImportError("A source record ID and payload SHA-256 are required.")
        if not isinstance(target_id, UUID):
            raise LegacyImportError("Target record ID must be a UUID.")
        cur = self._cursor(connection)
        try:
            cur.execute(
                """SELECT status,source_system_code FROM sana_legacy_import_batch
                   WHERE business_instance_id=%s AND id=%s FOR UPDATE""",
                (_scope(context), str(batch_id)),
            )
            batch = cur.fetchone()
            if batch is None or batch[0] != "running":
                raise LegacyImportError("Record mappings can only be written while a batch is running.")
            source_system = batch[1]
            cur.execute(
                """INSERT INTO sana_legacy_record_map
                   (business_instance_id,batch_id,source_system,source_entity,source_record_id,
                    target_entity,target_record_id,source_checksum,import_status)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'imported')
                   ON CONFLICT (business_instance_id,source_system,source_entity,source_record_id)
                   DO NOTHING RETURNING id""",
                (_scope(context), str(batch_id), source_system, source_name, source_key,
                 target_name, str(target_id), digest),
            )
            row = cur.fetchone()
            if row is None:
                cur.execute(
                    """SELECT id,batch_id,target_entity,target_record_id,source_checksum,import_status
                       FROM sana_legacy_record_map
                       WHERE business_instance_id=%s AND source_system=%s
                         AND source_entity=%s AND source_record_id=%s""",
                    (_scope(context), source_system, source_name, source_key),
                )
                old = cur.fetchone()
                actual = (old[2], str(old[3]), old[4].strip() if old[4] else None) if old else None
                expected = (target_name, str(target_id), digest)
                if old and old[5] not in ("imported", "verified"):
                    raise LegacyImportError("An existing source mapping is not in an import-complete state.")
                if actual != expected:
                    raise LegacyImportError("Source record already maps to a different target or changed payload.")
                mapping_id = UUID(str(old[0]))
            else:
                mapping_id = UUID(str(row[0]))
            return LegacyRecordMapping(mapping_id, source_name, source_key,
                                       target_name, target_id, digest)
        finally:
            cur.close()

    def import_record(self, connection, context: BusinessContext, *,
                      batch_id: UUID, source_record: LegacySourceRecord,
                      mapper) -> tuple[LegacyRecordMapping, bool]:
        """Import one row atomically; return (mapping, was_newly_imported).

        The mapper receives (connection, context, source_payload) and must
        return (target_entity_code, target_uuid). Its writes and the identity
        mapping must share the caller's transaction.
        """
        if not isinstance(source_record, LegacySourceRecord):
            raise LegacyImportError("A deterministic LegacySourceRecord is required.")
        if not callable(mapper):
            raise LegacyImportError("A record mapper callback is required.")
        try:
            encoded = json.dumps(
                source_record.payload, ensure_ascii=False, sort_keys=True,
                separators=(",", ":"), allow_nan=False,
            ).encode("utf-8")
        except (TypeError, ValueError):
            raise LegacyImportError("Source record payload is not canonical JSON.") from None
        actual_digest = hashlib.sha256(encoded).hexdigest()
        if actual_digest != source_record.payload_sha256:
            raise LegacyImportError("Source record payload does not match its SHA-256 fingerprint.")
        existing = self.lookup_mapping(
            connection, context, batch_id=batch_id,
            source_table=source_record.source_table,
            source_primary_key=source_record.source_primary_key,
            source_payload_sha256=source_record.payload_sha256,
        )
        if existing is not None:
            return existing, False
        target_table, target_id = mapper(connection, context, source_record.payload)
        mapping = self.record_mapping(
            connection, context, batch_id=batch_id,
            source_table=source_record.source_table,
            source_primary_key=source_record.source_primary_key,
            target_table=target_table, target_id=target_id,
            source_payload_sha256=source_record.payload_sha256,
        )
        return mapping, True

    def complete(self, connection, context: BusinessContext, *, batch_id: UUID) -> None:
        cur = self._cursor(connection)
        try:
            cur.execute(
                """UPDATE sana_legacy_import_batch SET status='completed',completed_at=now()
                   WHERE business_instance_id=%s AND id=%s AND status='running'""",
                (_scope(context), str(batch_id)),
            )
            if cur.rowcount != 1:
                raise LegacyImportError("Only a running batch can be completed.")
        finally:
            cur.close()

    def fail(self, connection, context: BusinessContext, *, batch_id: UUID, reason: str) -> None:
        message = reason.strip() if isinstance(reason, str) else ""
        if not message or len(message) > 4000:
            raise LegacyImportError("A failure reason of 1-4000 characters is required.")
        cur = self._cursor(connection)
        try:
            cur.execute(
                """UPDATE sana_legacy_import_batch SET status='failed',last_error=%s
                   WHERE business_instance_id=%s AND id=%s AND status='running'""",
                (message, _scope(context), str(batch_id)),
            )
            if cur.rowcount != 1:
                raise LegacyImportError("Only a running batch can be marked failed.")
        finally:
            cur.close()

    def get_batch(self, connection, context: BusinessContext, *, batch_id: UUID) -> LegacyImportBatch | None:
        cur = self._cursor(connection)
        try:
            cur.execute(
                """SELECT id,status,source_system_code,source_fingerprint
                   FROM sana_legacy_import_batch
                   WHERE business_instance_id=%s AND id=%s""",
                (_scope(context), str(batch_id)),
            )
            row = cur.fetchone()
            return LegacyImportBatch(UUID(str(row[0])), row[1], row[2], row[3].strip()) if row else None
        finally:
            cur.close()
