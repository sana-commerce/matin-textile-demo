import unittest
from uuid import uuid4
from sana_core import BusinessContext, BusinessContextError, CoreDatabase, CoreDatabaseError

class FakeCursor:
    def __init__(self, conn): self.conn = conn
    def execute(self, sql, params=None): self.conn.statements.append((sql, params))
    def close(self): self.conn.cursor_closed = True

class FakeConnection:
    def __init__(self):
        self.statements=[]; self.commits=0; self.rollbacks=0; self.closes=0; self.cursor_closed=False
    def cursor(self): return FakeCursor(self)
    def commit(self): self.commits += 1
    def rollback(self): self.rollbacks += 1
    def close(self): self.closes += 1

class CoreDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.conn=FakeConnection()
        self.db=CoreDatabase(lambda: self.conn)
        self.context=BusinessContext(uuid4(),uuid4(),"req-123")

    def test_requires_explicit_context(self):
        with self.assertRaises(CoreDatabaseError):
            with self.db.transaction(None): pass

    def test_sets_scope_and_commits(self):
        with self.db.transaction(self.context) as conn: self.assertIs(conn,self.conn)
        self.assertEqual(self.conn.commits,1)
        self.assertEqual(self.conn.rollbacks,0)
        self.assertEqual(self.conn.closes,1)
        self.assertEqual(len(self.conn.statements),3)
        self.assertIn("sana.business_instance_id",self.conn.statements[0][0])
        self.assertIn(str(self.context.business_instance_id),self.conn.statements[0][1])

    def test_read_only_is_first_statement(self):
        with self.db.transaction(self.context,read_only=True): pass
        self.assertEqual(self.conn.statements[0][0],"SET TRANSACTION READ ONLY")

    def test_exception_rolls_back_and_closes(self):
        with self.assertRaisesRegex(RuntimeError,"failure"):
            with self.db.transaction(self.context): raise RuntimeError("failure")
        self.assertEqual(self.conn.commits,0)
        self.assertEqual(self.conn.rollbacks,1)
        self.assertEqual(self.conn.closes,1)

    def test_context_validates_identifiers(self):
        with self.assertRaises(BusinessContextError): BusinessContext("not-a-uuid")
        with self.assertRaises(BusinessContextError): BusinessContext(uuid4(),request_id=" ")

if __name__ == "__main__": unittest.main()
