import unittest
from uuid import uuid4
from sana_core.legacy_order_mappers import LegacyOrderMapper
from sana_core.legacy_domain_mappers import LegacyDomainMappingError

class LegacyOrderMapperTests(unittest.TestCase):
 def test_explicit_status_mapping_required(self):
  mapper=LegacyOrderMapper(batch_id=uuid4(),source_system_code="matin_sqlite",status_map={})
  with self.assertRaises(LegacyDomainMappingError):
   mapper._map_orders(None,None,{"status":"ثبت‌شده"})
 def test_currency_and_scale_must_be_paired(self):
  with self.assertRaises(LegacyDomainMappingError):
   LegacyOrderMapper(batch_id=uuid4(),source_system_code="matin_sqlite",status_map={},currency_code="IRR")
 def test_invalid_currency_rejected(self):
  with self.assertRaises(LegacyDomainMappingError):
   LegacyOrderMapper(batch_id=uuid4(),source_system_code="matin_sqlite",status_map={},currency_code="TOMAN",minor_units_per_source_unit=10)
 def test_supported_entities_only(self):
  mapper=LegacyOrderMapper(batch_id=uuid4(),source_system_code="matin_sqlite",status_map={"ثبت‌شده":"confirmed"})
  self.assertTrue(callable(mapper.for_table("orders")))
  self.assertTrue(callable(mapper.for_table("order_items")))
  for name in ("invoices","payments","checks","rolls","dye_lots"):
   with self.assertRaises(LegacyDomainMappingError): mapper.for_table(name)

if __name__=="__main__": unittest.main()
