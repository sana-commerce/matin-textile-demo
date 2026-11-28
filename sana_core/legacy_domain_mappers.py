"""Versioned, transaction-owned mappers for the first legacy business entities."""
from __future__ import annotations
import hashlib
import json
import re
from typing import Any, Mapping
from uuid import UUID
from .context import BusinessContext
from .legacy_import import LegacyImportError
from .legacy_import_reader import LEGACY_IMPORTABLE_TABLES
from .repositories import _scope

class LegacyDomainMappingError(LegacyImportError):
    """A legacy row cannot be represented without guessing business meaning."""

def _text(value: Any, field: str, *, required: bool = False, limit: int = 240):
    result = "" if value is None else (value.strip() if isinstance(value, str) else str(value).strip())
    if required and not result:
        raise LegacyDomainMappingError(f"Legacy field '{field}' is required.")
    if len(result) > limit:
        raise LegacyDomainMappingError(f"Legacy field '{field}' exceeds {limit} characters.")
    return result or None

def _active(value: Any) -> bool:
    if value is None: return True
    if isinstance(value, bool): return value
    if isinstance(value, (int, float)): return value != 0
    normalized = str(value).strip().lower()
    if normalized in {"1","true","yes","active","فعال"}: return True
    if normalized in {"0","false","no","inactive","غیرفعال"}: return False
    raise LegacyDomainMappingError("Legacy active status is ambiguous; configure it before import.")

def _safe_code(value: Any, fallback: str, *, limit: int = 80) -> str:
    raw = _text(value, "code", limit=240) or fallback
    code = re.sub(r"[^A-Za-z0-9_.-]+", "-", raw).strip("-.").upper()
    if not code: code = fallback
    if len(code) > limit:
        digest = hashlib.sha256(code.encode("utf-8")).hexdigest()[:12].upper()
        code = f"{code[:limit-13]}-{digest}"
    return code

class LegacyDomainMapper:
    """Maps four entities; money, currency, units and tracking policies are never guessed."""
    SUPPORTED_TABLES = frozenset({"customers","suppliers","factories","products"})
    TRACKING_MODES = frozenset({"quantity","lot","serial","roll"})

    def __init__(self, *, batch_id: UUID, source_system_code: str,
                 unit_code_map: Mapping[str,str] | None = None,
                 product_tracking_mode: str | None = None):
        if not isinstance(batch_id, UUID):
            raise LegacyDomainMappingError("A valid import batch UUID is required.")
        self.batch_id = batch_id
        self.source_system_code = _text(source_system_code,"source_system_code",required=True,limit=60)
        self.unit_code_map = dict(unit_code_map or {})
        if product_tracking_mode is not None and product_tracking_mode not in self.TRACKING_MODES:
            raise LegacyDomainMappingError("Unsupported product tracking mode.")
        self.product_tracking_mode = product_tracking_mode

    def for_table(self, table: str):
        if table not in self.SUPPORTED_TABLES or table not in LEGACY_IMPORTABLE_TABLES:
            raise LegacyDomainMappingError("No domain mapper is registered for this source table.")
        def mapper(connection, context: BusinessContext, payload: dict[str,Any]):
            target_id = getattr(self, f"_map_{table}")(connection,context,payload)
            self._preserve_snapshot(connection,context,table,payload)
            return ("sana_product" if table=="products" else "sana_party",target_id)
        return mapper

    def _preserve_snapshot(self, connection, context, table, payload):
        encoded=json.dumps(payload,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)
        digest=hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        cur=connection.cursor()
        try:
            cur.execute("""INSERT INTO sana_legacy_source_snapshot
              (business_instance_id,batch_id,source_system,source_entity,source_record_id,source_checksum,source_payload)
              VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb)
              ON CONFLICT (business_instance_id,source_system,source_entity,source_record_id,source_checksum)
              DO NOTHING""",
              (_scope(context),str(self.batch_id),self.source_system_code,table,str(payload.get("id")),digest,encoded))
        finally: cur.close()

    def _create_party(self, connection, context, payload, role):
        name=_text(payload.get("name"),"name",required=True,limit=200)
        phone=_text(payload.get("phone"),"phone",limit=40)
        email=_text(payload.get("email"),"email",limit=254)
        active=_active(payload.get("is_active"))
        cur=connection.cursor()
        try:
            cur.execute("""INSERT INTO sana_party
              (business_instance_id,party_kind,display_name,primary_phone,primary_email,is_active)
              VALUES (%s,'organization',%s,%s,%s,%s) RETURNING id""",
              (_scope(context),name,phone,email,active))
            party_id=UUID(str(cur.fetchone()[0]))
            cur.execute("""INSERT INTO sana_party_role
              (business_instance_id,party_id,role_code,is_active) VALUES (%s,%s,%s,%s)""",
              (_scope(context),str(party_id),role,active))
            return party_id
        finally: cur.close()

    def _map_customers(self, connection, context, payload):
        party_id=self._create_party(connection,context,payload,"customer")
        cur=connection.cursor()
        try:
            cur.execute("""INSERT INTO sana_customer_profile
              (business_instance_id,party_id,credit_limit_minor,notes)
              VALUES (%s,%s,0,%s)""",
              (_scope(context),str(party_id),
               "Legacy credit limit retained in source snapshot; currency and scale need explicit mapping."))
        finally: cur.close()
        return party_id

    def _map_suppliers(self, connection, context, payload):
        party_id=self._create_party(connection,context,payload,"supplier")
        notes=_text(payload.get("notes"),"notes",limit=4000)
        country=_text(payload.get("country"),"country",limit=120)
        city=_text(payload.get("city"),"city",limit=120)
        preserved=" | ".join(x for x in (notes,f"Country: {country}" if country else None,
                                         f"City: {city}" if city else None) if x)
        cur=connection.cursor()
        try:
            cur.execute("""INSERT INTO sana_supplier_profile
              (business_instance_id,party_id,default_currency,notes) VALUES (%s,%s,NULL,%s)""",
              (_scope(context),str(party_id),preserved or None))
        finally: cur.close()
        return party_id

    def _map_factories(self, connection, context, payload):
        # A factory is a counterparty role, not automatically a branch or warehouse.
        return self._create_party(connection,context,payload,"factory")

    def _map_products(self, connection, context, payload):
        name=_text(payload.get("name"),"name",required=True,limit=220)
        source_unit=_text(payload.get("unit"),"unit",required=True,limit=40)
        unit_code=self.unit_code_map.get(source_unit)
        if not unit_code or len(unit_code)>16:
            raise LegacyDomainMappingError(f"Product unit '{source_unit}' has no explicit SANA unit-code mapping.")
        if self.product_tracking_mode is None:
            raise LegacyDomainMappingError("Product tracking mode must be explicitly configured.")
        sku=_safe_code(payload.get("code"),f"LEGACY-{payload.get('id')}")
        active=_active(payload.get("is_active"))
        category_name=_text(payload.get("category"),"category",limit=180)
        cur=connection.cursor()
        try:
            category_id=None
            if category_name:
                category_code="LEGACY-CAT-"+hashlib.sha256(category_name.casefold().encode("utf-8")).hexdigest()[:16].upper()
                cur.execute("""INSERT INTO sana_product_category
                  (business_instance_id,code,name,is_active) VALUES (%s,%s,%s,true)
                  ON CONFLICT (business_instance_id,code) DO UPDATE SET name=EXCLUDED.name
                  RETURNING id""",(_scope(context),category_code,category_name))
                category_id=UUID(str(cur.fetchone()[0]))
            parts=[f"Fiber: {payload.get('fiber')}" if payload.get("fiber") else None,
                   f"Width (cm): {payload.get('width_cm')}" if payload.get("width_cm") is not None else None,
                   f"Color: {payload.get('color')}" if payload.get("color") else None]
            description=" | ".join(x for x in parts if x) or None
            cur.execute("""INSERT INTO sana_product
              (business_instance_id,category_id,sku,name,description,base_unit_code,tracking_mode,is_active)
              VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
              (_scope(context),str(category_id) if category_id else None,sku,name,description,
               unit_code,self.product_tracking_mode,active))
            return UUID(str(cur.fetchone()[0]))
        finally: cur.close()
