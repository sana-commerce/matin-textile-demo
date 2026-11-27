"""Canonical Party and Business domain models for SANA.

Legacy people/organizations/branches remain available during the staged transition.
New modules should reference Party and Business identifiers, not duplicate contacts.
"""
from __future__ import annotations

from datetime import date, datetime
from sqlalchemy import (
    Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, String,
    Text, UniqueConstraint
)
from sqlalchemy.orm import Mapped, mapped_column

from .models import Base, TimestampMixin, new_id, utcnow


class Party(Base, TimestampMixin):
    __tablename__ = "parties"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    party_type: Mapped[str] = mapped_column(String(24), nullable=False)
    canonical_name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="active", nullable=False)
    legacy_person_id: Mapped[str | None] = mapped_column(
        ForeignKey("people.id", ondelete="SET NULL"), unique=True
    )
    __table_args__ = (
        CheckConstraint("party_type IN ('person','legal_entity','government','other')", name="ck_party_type"),
        CheckConstraint("status IN ('active','inactive','suspended','archived')", name="ck_party_status"),
        Index("ix_parties_type_status", "party_type", "status"),
    )


class PartyPerson(Base):
    __tablename__ = "party_persons"
    party_id: Mapped[str] = mapped_column(ForeignKey("parties.id", ondelete="CASCADE"), primary_key=True)
    first_name: Mapped[str | None] = mapped_column(String(120))
    last_name: Mapped[str | None] = mapped_column(String(120))
    date_of_birth: Mapped[date | None] = mapped_column(Date)
    preferred_language: Mapped[str | None] = mapped_column(String(12))


class PartyLegalEntity(Base):
    __tablename__ = "party_legal_entities"
    party_id: Mapped[str] = mapped_column(ForeignKey("parties.id", ondelete="CASCADE"), primary_key=True)
    legal_form: Mapped[str | None] = mapped_column(String(60))
    registration_country: Mapped[str | None] = mapped_column(String(2))
    registration_date: Mapped[date | None] = mapped_column(Date)


class PartyIdentifier(Base, TimestampMixin):
    __tablename__ = "party_identifiers"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    party_id: Mapped[str] = mapped_column(ForeignKey("parties.id", ondelete="RESTRICT"), nullable=False, index=True)
    identifier_type: Mapped[str] = mapped_column(String(40), nullable=False)
    identifier_value: Mapped[str] = mapped_column(String(160), nullable=False)
    issuing_country: Mapped[str | None] = mapped_column(String(2))
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_until: Mapped[date | None] = mapped_column(Date)
    verification_status: Mapped[str] = mapped_column(String(20), default="unverified", nullable=False)
    __table_args__ = (
        UniqueConstraint("party_id", "identifier_type", "identifier_value", "issuing_country", name="uq_party_identifier_value"),
        CheckConstraint("verification_status IN ('unverified','pending','verified','rejected','expired')", name="ck_party_identifier_verification"),
        CheckConstraint("valid_until IS NULL OR valid_from IS NULL OR valid_until >= valid_from", name="ck_party_identifier_validity"),
    )


class PartyName(Base):
    __tablename__ = "party_names"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    party_id: Mapped[str] = mapped_column(ForeignKey("parties.id", ondelete="CASCADE"), nullable=False, index=True)
    language_code: Mapped[str] = mapped_column(String(12), default="fa-IR", nullable=False)
    name_type: Mapped[str] = mapped_column(String(30), default="display", nullable=False)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (Index("ix_party_names_lookup", "party_id", "language_code", "name_type"),)


class PartyContact(Base, TimestampMixin):
    __tablename__ = "party_contacts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    party_id: Mapped[str] = mapped_column(ForeignKey("parties.id", ondelete="CASCADE"), nullable=False, index=True)
    contact_type: Mapped[str] = mapped_column(String(24), nullable=False)
    contact_value: Mapped[str] = mapped_column(String(255), nullable=False)
    label: Mapped[str | None] = mapped_column(String(80))
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        CheckConstraint("contact_type IN ('phone','email','website','messaging','other')", name="ck_party_contact_type"),
        Index("ix_party_contacts_value", "contact_type", "contact_value"),
    )


class PartyAddress(Base, TimestampMixin):
    __tablename__ = "party_addresses"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    party_id: Mapped[str] = mapped_column(ForeignKey("parties.id", ondelete="CASCADE"), nullable=False, index=True)
    address_type: Mapped[str] = mapped_column(String(24), default="main", nullable=False)
    country_code: Mapped[str | None] = mapped_column(String(2))
    province: Mapped[str | None] = mapped_column(String(120))
    city: Mapped[str | None] = mapped_column(String(120))
    postal_code: Mapped[str | None] = mapped_column(String(32))
    address_line: Mapped[str] = mapped_column(Text, nullable=False)
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class PartyRelationship(Base, TimestampMixin):
    __tablename__ = "party_relationships"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    from_party_id: Mapped[str] = mapped_column(ForeignKey("parties.id", ondelete="RESTRICT"), nullable=False, index=True)
    to_party_id: Mapped[str] = mapped_column(ForeignKey("parties.id", ondelete="RESTRICT"), nullable=False, index=True)
    relationship_type: Mapped[str] = mapped_column(String(40), nullable=False)
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        CheckConstraint("from_party_id <> to_party_id", name="ck_party_relationship_not_self"),
        CheckConstraint("valid_until IS NULL OR valid_from IS NULL OR valid_until >= valid_from", name="ck_party_relationship_validity"),
        Index("ix_party_relationship_type", "relationship_type", "from_party_id", "to_party_id"),
    )


class Business(Base, TimestampMixin):
    __tablename__ = "businesses"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    business_code: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    business_name: Mapped[str] = mapped_column(String(255), nullable=False)
    business_type: Mapped[str] = mapped_column(String(60), nullable=False)
    legal_party_id: Mapped[str | None] = mapped_column(ForeignKey("parties.id", ondelete="RESTRICT"))
    status: Mapped[str] = mapped_column(String(24), default="active", nullable=False)
    base_currency: Mapped[str] = mapped_column(String(3), default="IRR", nullable=False)
    default_language: Mapped[str] = mapped_column(String(12), default="fa-IR", nullable=False)
    __table_args__ = (
        CheckConstraint("status IN ('active','inactive','suspended','archived')", name="ck_business_status"),
        Index("ix_businesses_status_type", "status", "business_type"),
    )


class BusinessOrganizationLink(Base):
    __tablename__ = "business_organization_links"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False)
    relationship_type: Mapped[str] = mapped_column(String(40), nullable=False)
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        UniqueConstraint("business_id", "organization_id", "relationship_type", name="uq_business_org_link"),
        CheckConstraint("valid_until IS NULL OR valid_from IS NULL OR valid_until >= valid_from", name="ck_business_org_link_validity"),
        Index("ix_business_org_links_org", "organization_id"),
    )


class Location(Base, TimestampMixin):
    __tablename__ = "locations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    location_code: Mapped[str | None] = mapped_column(String(80), unique=True)
    location_name: Mapped[str] = mapped_column(String(180), nullable=False)
    location_type: Mapped[str] = mapped_column(String(40), default="physical", nullable=False)
    country_code: Mapped[str | None] = mapped_column(String(2))
    province: Mapped[str | None] = mapped_column(String(120))
    city: Mapped[str | None] = mapped_column(String(120))
    address_line: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="active", nullable=False)


class BusinessBranch(Base, TimestampMixin):
    __tablename__ = "business_branches"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="RESTRICT"), nullable=False, index=True)
    location_id: Mapped[str | None] = mapped_column(ForeignKey("locations.id", ondelete="RESTRICT"))
    branch_code: Mapped[str] = mapped_column(String(60), nullable=False)
    branch_name: Mapped[str] = mapped_column(String(180), nullable=False)
    branch_type: Mapped[str] = mapped_column(String(40), default="general", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="active", nullable=False)
    is_head_office: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    __table_args__ = (
        UniqueConstraint("business_id", "branch_code", name="uq_business_branch_code"),
        CheckConstraint("status IN ('active','inactive','suspended','archived')", name="ck_business_branch_status"),
    )
