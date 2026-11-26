import unittest
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import sana_core.db as db_module
from sana_core.events import EventError, record_event, search_events
from sana_core.models import Base, Organization


class ActivityEventTests(unittest.TestCase):
    def setUp(self):
        self.previous_engine, self.previous_factory = db_module._engine, db_module._factory
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
        )
        db_module._engine = self.engine
        db_module._factory = sessionmaker(
            bind=self.engine, autoflush=False, expire_on_commit=False
        )
        Base.metadata.create_all(self.engine)
        with db_module.session_scope() as db:
            org = Organization(
                code="EVENT-TEST", legal_name="Event Test", display_name="Event Test"
            )
            other = Organization(
                code="EVENT-OTHER", legal_name="Other", display_name="Other"
            )
            db.add_all([org, other])
            db.flush()
            self.org_id, self.other_org_id = org.id, other.id
        self.base_time = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def tearDown(self):
        self.engine.dispose()
        db_module._engine, db_module._factory = self.previous_engine, self.previous_factory

    def test_records_event_and_redacts_secrets(self):
        event_id = record_event(
            organization_id=self.org_id, actor_type="ai_agent",
            actor_label="Sojan", event_code="assistant.action.completed",
            category="ai", source="ai", entity_type="report", entity_id="R-10",
            details={"action": "generated_report", "access_token": "secret-value",
                     "count": 3},
        )
        result = search_events(organization_id=self.org_id)
        self.assertEqual(result["total"], 1)
        item = result["items"][0]
        self.assertEqual(item["id"], event_id)
        self.assertEqual(item["actor_type"], "ai_agent")
        self.assertEqual(item["details"]["access_token"], "[REDACTED]")
        self.assertEqual(item["details"]["count"], 3)

    def test_search_filters_date_category_actor_and_outcome(self):
        record_event(
            organization_id=self.org_id, event_code="auth.login",
            category="security", actor_type="customer", outcome="success",
            occurred_at=self.base_time,
        )
        record_event(
            organization_id=self.org_id, event_code="auth.login.failed",
            category="security", actor_type="customer", outcome="failure",
            occurred_at=self.base_time + timedelta(hours=1),
        )
        record_event(
            organization_id=self.other_org_id, event_code="auth.login",
            category="security", actor_type="customer",
            occurred_at=self.base_time,
        )
        result = search_events(
            organization_id=self.org_id, start_at=self.base_time,
            end_at=self.base_time + timedelta(minutes=30),
            category="security", actor_type="customer", outcome="success",
        )
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["event_code"], "auth.login")

    def test_search_is_organization_scoped_and_paginates(self):
        for n in range(4):
            record_event(
                organization_id=self.org_id, event_code=f"sales.order.{n}",
                category="sales", occurred_at=self.base_time + timedelta(minutes=n),
            )
        record_event(
            organization_id=self.other_org_id, event_code="secret.other.org",
            category="security",
        )
        first = search_events(organization_id=self.org_id, page=1, page_size=2)
        second = search_events(organization_id=self.org_id, page=2, page_size=2)
        self.assertEqual(first["total"], 4)
        self.assertEqual(len(first["items"]), 2)
        self.assertEqual(first["pages"], 2)
        self.assertNotEqual(first["items"][0]["id"], second["items"][0]["id"])

    def test_rejects_invalid_event_and_search_parameters(self):
        with self.assertRaises(EventError):
            record_event(event_code="", organization_id=self.org_id)
        with self.assertRaises(EventError):
            record_event(event_code="bad", actor_type="unknown")
        with self.assertRaises(EventError):
            search_events(organization_id=self.org_id, page_size=500)
        with self.assertRaises(EventError):
            search_events(
                organization_id=self.org_id,
                start_at=self.base_time + timedelta(days=1),
                end_at=self.base_time,
            )


if __name__ == "__main__":
    unittest.main()
