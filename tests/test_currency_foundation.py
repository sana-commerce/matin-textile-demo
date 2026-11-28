import unittest
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from sana_core.models import (
    Base, Currency, ExchangeRate, Organization, OrganizationCurrency,
    OrganizationFinancialSettings,
)


class CurrencyFoundationTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        with Session(self.engine) as db:
            db.add_all([
                Currency(code="IRR", display_name="Iranian rial",
                         currency_kind="iso4217", minor_unit_digits=2),
                Currency(code="IRT", display_name="Iranian toman",
                         currency_kind="custom", minor_unit_digits=0),
                Currency(code="USD", display_name="US dollar",
                         currency_kind="iso4217", minor_unit_digits=2),
            ])
            organization = Organization(
                code="FX-FOUNDATION",
                legal_name="FX Foundation Test",
                display_name="FX Foundation Test",
                default_locale="fa-IR",
            )
            db.add(organization)
            db.commit()
            self.organization_id = organization.id

    def tearDown(self):
        self.engine.dispose()

    def test_organization_must_explicitly_enable_currency(self):
        with Session(self.engine) as db:
            db.add(OrganizationCurrency(
                organization_id=self.organization_id,
                currency_code="USD",
                is_enabled=True,
            ))
            db.commit()
            row = db.query(OrganizationCurrency).filter_by(
                organization_id=self.organization_id,
                currency_code="USD",
            ).one()
            self.assertTrue(row.is_enabled)

    def test_duplicate_organization_currency_is_rejected(self):
        with Session(self.engine) as db:
            db.add_all([
                OrganizationCurrency(organization_id=self.organization_id, currency_code="USD"),
                OrganizationCurrency(organization_id=self.organization_id, currency_code="USD"),
            ])
            with self.assertRaises(IntegrityError):
                db.commit()

    def test_financial_settings_require_explicit_base_currency_and_rounding(self):
        with Session(self.engine) as db:
            db.add(OrganizationFinancialSettings(
                organization_id=self.organization_id,
                base_currency_code="IRR",
                rounding_mode="ROUND_HALF_EVEN",
            ))
            db.commit()
            settings = db.get(OrganizationFinancialSettings, self.organization_id)
            self.assertEqual(settings.base_currency_code, "IRR")
            self.assertEqual(settings.rounding_mode, "ROUND_HALF_EVEN")

    def test_exchange_rate_uses_decimal_and_positive_rate(self):
        with Session(self.engine) as db:
            rate = ExchangeRate(
                organization_id=self.organization_id,
                base_currency_code="USD",
                quote_currency_code="IRR",
                rate=Decimal("42123.123456789012"),
                effective_at=datetime(2026, 11, 28, tzinfo=timezone.utc),
                source_code="manual-test",
                status="draft",
            )
            db.add(rate)
            db.commit()
            stored = db.get(ExchangeRate, rate.id)
            self.assertEqual(stored.rate, Decimal("42123.123456789012"))

    def test_identity_pair_must_use_rate_one(self):
        with Session(self.engine) as db:
            db.add(ExchangeRate(
                organization_id=self.organization_id,
                base_currency_code="USD",
                quote_currency_code="USD",
                rate=Decimal("2"),
                effective_at=datetime(2026, 11, 28, tzinfo=timezone.utc),
                source_code="invalid-identity",
                status="draft",
            ))
            with self.assertRaises(IntegrityError):
                db.commit()

    def test_non_positive_exchange_rate_is_rejected(self):
        with Session(self.engine) as db:
            db.add(ExchangeRate(
                organization_id=self.organization_id,
                base_currency_code="USD",
                quote_currency_code="IRR",
                rate=Decimal("0"),
                effective_at=datetime(2026, 11, 28, tzinfo=timezone.utc),
                source_code="invalid-zero",
                status="draft",
            ))
            with self.assertRaises(IntegrityError):
                db.commit()


if __name__ == "__main__":
    unittest.main()
