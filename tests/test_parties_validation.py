"""Unit validation tests for shared party registry."""
import unittest
from uuid import uuid4
from sana_accounting.parties import Party, PartyError, PartyService

class PartyValidationTests(unittest.TestCase):
    def test_invalid_kind_rejected_before_database(self):
        service=PartyService(lambda: self.fail("DB must not be opened"))
        with self.assertRaises(PartyError):
            service.create(Party(uuid4(),"team","Acme"))

    def test_blank_name_rejected_before_database(self):
        service=PartyService(lambda: self.fail("DB must not be opened"))
        with self.assertRaises(PartyError):
            service.create(Party(uuid4(),"person","  "))

if __name__ == "__main__":
    unittest.main()
