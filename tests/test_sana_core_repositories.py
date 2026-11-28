import unittest
from uuid import uuid4
from sana_core import (
    AccessRepository, BusinessContext, BusinessUnitRepository,
    LedgerRepository, PartyRepository, RepositoryError,
)

class Cursor:
    def __init__(self, row=None, rows=None):
        self.row=row; self.rows=rows or []; self.sql=None; self.params=None; self.closed=False
    def execute(self, sql, params=None): self.sql=sql; self.params=params
    def fetchone(self): return self.row
    def fetchall(self): return self.rows
    def close(self): self.closed=True

class Connection:
    def __init__(self, cursor): self.c=cursor
    def cursor(self): return self.c

class RepositoryScopeTests(unittest.TestCase):
    def setUp(self):
        self.business=uuid4(); self.actor=uuid4()
        self.ctx=BusinessContext(self.business,self.actor,"unit-test")

    def test_party_create_is_business_scoped_and_does_not_commit(self):
        party_id=uuid4(); c=Cursor((party_id,))
        result=PartyRepository().create(Connection(c),self.ctx,party_kind="person",display_name="  Test  ")
        self.assertEqual(result,party_id)
        self.assertIn("business_instance_id",c.sql)
        self.assertEqual(c.params[0],str(self.business))
        self.assertEqual(c.params[2],"Test")
        self.assertTrue(c.closed)

    def test_party_create_rejects_blank_name(self):
        with self.assertRaises(RepositoryError):
            PartyRepository().create(Connection(Cursor()),self.ctx,party_kind="person",display_name=" ")

    def test_ledger_lookup_is_scoped(self):
        ledger_id=uuid4()
        c=Cursor((ledger_id,"L1","Ledger","IRR","1405","open"))
        result=LedgerRepository().get(Connection(c),self.ctx,ledger_id)
        self.assertEqual(result.id,ledger_id)
        self.assertIn("business_instance_id",c.sql)
        self.assertEqual(c.params,(str(ledger_id),str(self.business)))

    def test_membership_requires_active_actor_and_business(self):
        c=Cursor((uuid4(),))
        membership=AccessRepository().require_membership(Connection(c),self.ctx)
        self.assertIsNotNone(membership)
        self.assertIn("m.business_instance_id",c.sql)
        self.assertEqual(c.params,(str(self.business),str(self.actor)))

    def test_membership_without_actor_is_rejected(self):
        ctx=BusinessContext(self.business)
        with self.assertRaises(RepositoryError):
            AccessRepository().require_membership(Connection(Cursor()),ctx)

    def test_branch_list_uses_business_scope(self):
        c=Cursor(rows=[])
        BusinessUnitRepository().list(Connection(c),self.ctx)
        self.assertIn("business_instance_id",c.sql)
        self.assertEqual(c.params,(str(self.business),True))

if __name__ == "__main__": unittest.main()
