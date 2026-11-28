"""Versioned order and order-line import mappers; caller owns transaction."""
from __future__ import annotations
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Mapping
from uuid import UUID
from .context import BusinessContext
from .legacy_domain_mappers import LegacyDomainMappingError, _text, _scope
from .legacy_import_reader import LEGACY_IMPORTABLE_TABLES

class LegacyOrderMapper:
    SUPPORTED_TABLES=frozenset({"orders","order_items"})
    ORDER_STATUSES=frozenset({"draft","confirmed","in_progress","fulfilled","cancelled","closed"})

    def __init__(self, *, batch_id: UUID, source_system_code: str,
                 status_map: Mapping[str,str], currency_code: str | None = None,
                 minor_units_per_source_unit: int | None = None):
        if not isinstance(batch_id,UUID): raise LegacyDomainMappingError("A valid import batch UUID is required.")
        self.batch_id=batch_id
        self.source_system_code=_text(source_system_code,"source_system_code",required=True,limit=60)
        self.status_map=dict(status_map)
        if any(v not in self.ORDER_STATUSES for v in self.status_map.values()):
            raise LegacyDomainMappingError("Order status map contains an unsupported SANA status.")
        self.currency_code=currency_code
        self.minor_units_per_source_unit=minor_units_per_source_unit
        if currency_code is not None and (len(currency_code)!=3 or not currency_code.isalpha()):
            raise LegacyDomainMappingError("A three-letter configured currency code is required.")
        if minor_units_per_source_unit is not None and (type(minor_units_per_source_unit) is not int or minor_units_per_source_unit<1):
            raise LegacyDomainMappingError("Money scale must be a positive integer.")
        if (currency_code is None) != (minor_units_per_source_unit is None):
            raise LegacyDomainMappingError("Currency and source-to-minor-unit scale must be configured together.")

    def for_table(self,table):
        if table not in self.SUPPORTED_TABLES or table not in LEGACY_IMPORTABLE_TABLES:
            raise LegacyDomainMappingError("No order mapper is registered for this source table.")
        return getattr(self,"_map_"+table)

    def _target_id(self,connection,context,source_entity,source_id):
        cur=connection.cursor()
        try:
            cur.execute("""SELECT target_record_id,import_status FROM sana_legacy_record_map
              WHERE business_instance_id=%s AND source_system=%s AND source_entity=%s
                AND source_record_id=%s""",
              (_scope(context),self.source_system_code,source_entity,str(source_id)))
            row=cur.fetchone()
            if row is None or row[1] not in ("imported","verified"):
                raise LegacyDomainMappingError(
                    f"Required {source_entity} record {source_id} must be imported first.")
            return UUID(str(row[0]))
        finally: cur.close()

    def _map_orders(self,connection,context,payload):
        source_status=_text(payload.get("status"),"status",required=True,limit=80)
        target_status=self.status_map.get(source_status)
        if target_status is None:
            raise LegacyDomainMappingError(f"Order status '{source_status}' has no explicit mapping.")
        customer_id=self._target_id(connection,context,"customers",payload.get("customer_id"))
        order_no=_text(payload.get("order_no"),"order_no",required=True,limit=100)
        raw_date=_text(payload.get("order_date"),"order_date",required=True,limit=40)
        try: order_date=date.fromisoformat(raw_date[:10])
        except ValueError: raise LegacyDomainMappingError("Order date must be an ISO date or timestamp.") from None
        notes=_text(payload.get("notes"),"notes",limit=4000)
        created_by=_text(payload.get("created_by"),"created_by",limit=160)
        cur=connection.cursor()
        try:
            cur.execute("""INSERT INTO sana_sales_order
              (business_instance_id,customer_party_id,order_number,order_date,status,notes,source_created_by)
              VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
              (_scope(context),str(customer_id),order_no,order_date.isoformat(),target_status,notes,created_by))
            return UUID(str(cur.fetchone()[0]))
        finally: cur.close()

    def _map_order_items(self,connection,context,payload):
        order_id=self._target_id(connection,context,"orders",payload.get("order_id"))
        product_id=self._target_id(connection,context,"products",payload.get("product_id"))
        try:
            quantity=Decimal(str(payload.get("quantity_m")))
        except (InvalidOperation,ValueError,TypeError):
            raise LegacyDomainMappingError("Order quantity is not a valid decimal.") from None
        if not quantity.is_finite() or quantity<=0 or quantity.as_tuple().exponent < -3:
            raise LegacyDomainMappingError("Order quantity must be positive and support at most three decimals.")
        price_values={}
        price_status="unmapped"
        if self.currency_code is not None:
            converted={}
            for source_field,target_field in (("unit_price","unit_price_minor"),("discount","discount_minor"),("total","line_total_minor")):
                try:
                    value=Decimal(str(payload.get(source_field)))
                    scaled=value*self.minor_units_per_source_unit
                except (InvalidOperation,ValueError,TypeError):
                    raise LegacyDomainMappingError(f"Order line {source_field} is not a valid amount.") from None
                if not scaled.is_finite() or scaled<0 or scaled!=scaled.to_integral_value():
                    raise LegacyDomainMappingError(f"Order line {source_field} cannot be represented at configured money scale.")
                converted[target_field]=int(scaled)
            price_values=converted
            price_status="mapped"
        cur=connection.cursor()
        try:
            cur.execute("SELECT base_unit_code FROM sana_product WHERE business_instance_id=%s AND id=%s",
                        (_scope(context),str(product_id)))
            product=cur.fetchone()
            if product is None: raise LegacyDomainMappingError("Mapped product does not exist in this business.")
            cur.execute("""INSERT INTO sana_sales_order_line
              (business_instance_id,order_id,line_no,product_id,source_roll_id,quantity,unit_code,
               unit_price_minor,discount_minor,line_total_minor,currency_code,price_mapping_status,source_amount_snapshot)
              VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb) RETURNING id""",
              (_scope(context),str(order_id),int(payload.get("id")),str(product_id),
               str(payload.get("roll_id")) if payload.get("roll_id") is not None else None,
               str(quantity),product[0],price_values.get("unit_price_minor"),
               price_values.get("discount_minor"),price_values.get("line_total_minor"),
               self.currency_code if price_status=="mapped" else None,price_status,
               __import__("json").dumps({k:payload.get(k) for k in ("unit_price","discount","total")},
                                        ensure_ascii=False,sort_keys=True)))
            return UUID(str(cur.fetchone()[0]))
        finally: cur.close()
