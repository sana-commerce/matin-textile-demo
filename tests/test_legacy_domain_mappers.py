import unittest
from uuid import uuid4
from sana_core.legacy_domain_mappers import LegacyDomainMapper, LegacyDomainMappingError, _safe_code

class LegacyDomainMapperTests(unittest.TestCase):
    def test_batch_uuid_required(self):
        with self.assertRaises(LegacyDomainMappingError):
            LegacyDomainMapper(batch_id="bad",source_system_code="matin_sqlite")
    def test_only_first_four_entities_registered(self):
        mapper=LegacyDomainMapper(batch_id=uuid4(),source_system_code="matin_sqlite")
        for table in ("customers","suppliers","factories","products"):
            self.assertTrue(callable(mapper.for_table(table)))
        for table in ("orders","invoices","payments","checks","rolls","dye_lots"):
            with self.assertRaises(LegacyDomainMappingError): mapper.for_table(table)
    def test_product_unit_requires_explicit_mapping(self):
        mapper=LegacyDomainMapper(batch_id=uuid4(),source_system_code="matin_sqlite",product_tracking_mode="roll")
        with self.assertRaises(LegacyDomainMappingError):
            mapper._map_products(None,None,{"id":1,"name":"Fabric","unit":"متر"})
    def test_tracking_policy_requires_explicit_value(self):
        mapper=LegacyDomainMapper(batch_id=uuid4(),source_system_code="matin_sqlite",unit_code_map={"متر":"m"})
        with self.assertRaises(LegacyDomainMappingError):
            mapper._map_products(None,None,{"id":1,"name":"Fabric","unit":"متر"})
    def test_ambiguous_active_flag_is_rejected(self):
        mapper=LegacyDomainMapper(batch_id=uuid4(),source_system_code="matin_sqlite")
        with self.assertRaises(LegacyDomainMappingError):
            mapper._map_customers(None,None,{"id":1,"name":"Customer","is_active":"maybe"})
    def test_product_code_is_safe(self):
        self.assertEqual(_safe_code("پارچه فاستونی","LEGACY-1"),"LEGACY-1")

if __name__=="__main__": unittest.main()
