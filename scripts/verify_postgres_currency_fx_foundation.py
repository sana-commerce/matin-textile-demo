from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import text

from sana_core.db import session_scope
from sana_core.models import (
    Currency, ExchangeRate, Organization, OrganizationCurrency,
    OrganizationFinancialSettings, User,
)


def expect_database_rejection(label, operation, expected_text):
    try:
        operation()
    except Exception as exc:
        if expected_text not in str(exc):
            raise AssertionError(f"{label} failed for an unexpected reason: {exc}") from exc
    else:
        raise AssertionError(f"{label} was not rejected by PostgreSQL.")


def main():
    suffix = uuid.uuid4().hex[:10]
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        required = {row.code for row in db.query(Currency).filter(
            Currency.code.in_({"IRR", "USD", "IRT"})
        ).all()}
        if required != {"IRR", "USD", "IRT"}:
            raise AssertionError("The initial currency registry seed is incomplete.")

        organization = Organization(
            code=f"FX-PG-{suffix}",
            legal_name="FX PostgreSQL Test",
            display_name="FX PostgreSQL Test",
            default_locale="en-US",
        )
        creator = User(username=f"fx-creator-{suffix}", password_hash="test-hash")
        approver = User(username=f"fx-approver-{suffix}", password_hash="test-hash")
        db.add_all([organization, creator, approver])
        db.flush()
        organization_id, creator_id, approver_id = organization.id, creator.id, approver.id
        db.add_all([
            OrganizationCurrency(organization_id=organization_id, currency_code="IRR"),
            OrganizationCurrency(organization_id=organization_id, currency_code="USD"),
        ])
        db.flush()
        db.add(OrganizationFinancialSettings(
            organization_id=organization_id,
            base_currency_code="IRR",
            rounding_mode="ROUND_HALF_UP",
            updated_by=creator_id,
        ))
        db.flush()
        rate = ExchangeRate(
            organization_id=organization_id,
            base_currency_code="USD",
            quote_currency_code="IRR",
            rate=Decimal("42000.125000000000"),
            effective_at=now,
            source_code="postgres-integration-test",
            status="draft",
            created_by=creator_id,
        )
        db.add(rate)
        db.flush()
        rate_id = rate.id

    with session_scope() as db:
        rate = db.get(ExchangeRate, rate_id)
        if rate.rate != Decimal("42000.125000000000"):
            raise AssertionError("PostgreSQL did not preserve the exchange-rate Decimal precision.")
        rate.status = "approved"
        rate.approved_by = approver_id
        rate.approved_at = now

    def mutate_approved_rate():
        with session_scope() as db:
            db.execute(text(
                "UPDATE exchange_rates SET rate=42001 WHERE id=:id"
            ), {"id": rate_id})

    expect_database_rejection(
        "Approved exchange-rate mutation",
        mutate_approved_rate,
        "Approved exchange rates are immutable",
    )

    def delete_approved_rate():
        with session_scope() as db:
            db.execute(text("DELETE FROM exchange_rates WHERE id=:id"), {"id": rate_id})

    expect_database_rejection(
        "Approved exchange-rate deletion",
        delete_approved_rate,
        "Approved exchange rates are immutable",
    )

    def insert_self_approved_rate():
        with session_scope() as db:
            db.execute(text("""
                INSERT INTO exchange_rates
                (id, organization_id, base_currency_code, quote_currency_code, rate,
                 effective_at, source_code, status, created_by, approved_by, approved_at,
                 created_at, updated_at)
                VALUES (:id, :org, 'USD', 'IRR', 42001, :effective_at,
                        'self-approved-test', 'approved', :actor, :actor, :effective_at,
                        :effective_at, :effective_at)
            """), {
                "id": str(uuid.uuid4()), "org": organization_id,
                "actor": creator_id, "effective_at": now,
            })

    expect_database_rejection(
        "Self-approved exchange-rate insertion",
        insert_self_approved_rate,
        "independent approver",
    )

    print("PostgreSQL currency registry and approved FX-rate protections verified.")


if __name__ == "__main__":
    main()
