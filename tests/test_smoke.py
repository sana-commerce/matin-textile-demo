import os
import tempfile
import unittest

DB_FILE = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False).name
os.environ["MATIN_DB_PATH"] = DB_FILE
os.environ["MATIN_ADMIN_USER"] = "ci-admin"
os.environ["MATIN_ADMIN_PASSWORD"] = "CI-only-password-2026!"

import app
import portal
import landing


class SmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app.init_db()
        portal.init()

    def test_landing_and_knowledge_render(self):
        home = landing.render_landing("csrf-test")
        knowledge = landing.render_knowledge()
        self.assertIn("MATIN TEXTILE", home)
        self.assertIn("سوجان هوشمند", home)
        self.assertIn("دانشنامه پارچه و نساجی", knowledge)

    def test_portal_schema_is_initialized(self):
        c = portal.db()
        tables = {r[0] for r in c.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
        c.close()
        self.assertIn("portal_web_orders", tables)
        self.assertIn("portal_web_order_items", tables)

    def test_same_color_dye_lots_are_separate(self):
        c = app.connect()
        c.execute(
            "INSERT INTO products(code,name,color,unit_price) VALUES(?,?,?,?)",
            ("CI-BATCH-01", "پارچه آزمون سری رنگ", "سرمه‌ای", 1000),
        )
        pid = c.execute("SELECT last_insert_rowid()").fetchone()[0]
        c.executemany(
            "INSERT INTO dye_lots(code,product_id,color) VALUES(?,?,?)",
            [("CI-LOT-A", pid, "سرمه‌ای"), ("CI-LOT-B", pid, "سرمه‌ای")],
        )
        lots = dict(c.execute(
            "SELECT code,id FROM dye_lots WHERE product_id=?", (pid,)
        ).fetchall())
        c.executemany(
            "INSERT INTO rolls(code,product_id,dye_lot_id,length_m,status) VALUES(?,?,?,?,?)",
            [("CI-ROLL-A", pid, lots["CI-LOT-A"], 40, "available"),
             ("CI-ROLL-B", pid, lots["CI-LOT-B"], 60, "available")],
        )
        rows = c.execute(
            """SELECT d.id, d.code, COALESCE(SUM(r.length_m),0)
               FROM dye_lots d JOIN rolls r ON r.dye_lot_id=d.id
               WHERE d.product_id=? AND r.product_id=? AND r.status='available'
               GROUP BY d.id,d.code ORDER BY d.code""",
            (pid, pid),
        ).fetchall()
        c.close()
        self.assertEqual([(r[1], r[2]) for r in rows], [("CI-LOT-A", 40.0), ("CI-LOT-B", 60.0)])


if __name__ == "__main__":
    unittest.main()
