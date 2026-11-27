"""Canonical identity and authentication extension for SANA.

Identity is the security principal; User is the existing login/account record;
Party is the real-world person or organization. Links are explicit so none of
these concepts is collapsed into another.
"""
from __future__ import annotations

from datetime import datetime
from sqlalchemy import (
    Boolean, CheckConstraint, DateTime, ForeignKey, Index, JSON, String,
    Text, UniqueConstraint
)
from sqlalchemy.orm import Mapped, mapped_column

from .models import Base, TimestampMixin, new_id, utcnow


class Identity(Base, TimestampMixin):
    __tablename__ = "identities"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    identity_type: Mapped[str] = mapped_column(String(24), nullable=False, default="human")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="active")
    display_label: Mapped[str | None] = mapped_column(String(180))
    __table_args__ = (
        CheckConstraint("identity_type IN ('human','service','system','external')", name="ck_identity_type"),
        CheckConstraint("status IN ('active','inactive','suspended','archived')", name="ck_identity_status"),
        Index("ix_identities_type_status", "identity_type", "status"),
    )


class IdentityUserAccountLink(Base, TimestampMixin):
    __tablename__ = "identity_user_account_links"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    identity_id: Mapped[str] = mapped_column(ForeignKey("identities.id", ondelete="CASCADE"), nullable=False, unique=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, unique=True)
    link_status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (
        CheckConstraint("link_status IN ('active','suspended','revoked')", name="ck_identity_user_link_status"),
    )


class IdentityPartyLink(Base, TimestampMixin):
    __tablename__ = "identity_party_links"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    identity_id: Mapped[str] = mapped_column(ForeignKey("identities.id", ondelete="CASCADE"), nullable=False, index=True)
    party_id: Mapped[str] = mapped_column(ForeignKey("parties.id", ondelete="RESTRICT"), nullable=False, index=True)
    relationship_type: Mapped[str] = mapped_column(String(40), nullable=False, default="represents")
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        UniqueConstraint("identity_id", "party_id", "relationship_type", name="uq_identity_party_link"),
        CheckConstraint("valid_until IS NULL OR valid_from IS NULL OR valid_until >= valid_from", name="ck_identity_party_link_validity"),
        Index("ix_identity_party_link_party", "party_id", "relationship_type"),
    )


class IdentityVerification(Base, TimestampMixin):
    __tablename__ = "identity_verifications"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    identity_id: Mapped[str] = mapped_column(ForeignKey("identities.id", ondelete="CASCADE"), nullable=False, index=True)
    channel: Mapped[str] = mapped_column(String(24), nullable=False)
    destination_fingerprint: Mapped[str] = mapped_column(String(128), nullable=False)
    verification_purpose: Mapped[str] = mapped_column(String(40), nullable=False)
    challenge_hash: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(nullable=False, default=0)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        CheckConstraint("channel IN ('sms','email','totp','identity_provider','manual')", name="ck_identity_verification_channel"),
        CheckConstraint("status IN ('pending','verified','expired','rejected','cancelled')", name="ck_identity_verification_status"),
        CheckConstraint("attempts >= 0", name="ck_identity_verification_attempts"),
        Index("ix_identity_verification_expiry", "status", "expires_at"),
    )


class IdentityAuthenticator(Base, TimestampMixin):
    __tablename__ = "identity_authenticators"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    identity_id: Mapped[str] = mapped_column(ForeignKey("identities.id", ondelete="CASCADE"), nullable=False, index=True)
    authenticator_type: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_code: Mapped[str | None] = mapped_column(String(80))
    external_credential_id: Mapped[str | None] = mapped_column(String(255))
    secret_reference: Mapped[str | None] = mapped_column(String(500))
    public_metadata: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    enrolled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        CheckConstraint("authenticator_type IN ('password','totp','passkey','sms_otp','email_otp','oauth','sso','recovery_code')", name="ck_identity_authenticator_type"),
        CheckConstraint("status IN ('active','locked','revoked','expired')", name="ck_identity_authenticator_status"),
        Index("ix_identity_authenticator_lookup", "identity_id", "authenticator_type", "status"),
    )


class IdentityRecoveryMethod(Base, TimestampMixin):
    __tablename__ = "identity_recovery_methods"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    identity_id: Mapped[str] = mapped_column(ForeignKey("identities.id", ondelete="CASCADE"), nullable=False, index=True)
    method_type: Mapped[str] = mapped_column(String(24), nullable=False)
    destination_fingerprint: Mapped[str | None] = mapped_column(String(128))
    secret_reference: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        CheckConstraint("method_type IN ('email','sms','backup_codes','trusted_device','admin_assisted','external')", name="ck_identity_recovery_type"),
        CheckConstraint("status IN ('active','disabled','revoked')", name="ck_identity_recovery_status"),
    )


class RegisteredDevice(Base, TimestampMixin):
    __tablename__ = "registered_devices"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    identity_id: Mapped[str] = mapped_column(ForeignKey("identities.id", ondelete="CASCADE"), nullable=False, index=True)
    device_fingerprint: Mapped[str] = mapped_column(String(128), nullable=False)
    device_label: Mapped[str | None] = mapped_column(String(160))
    platform: Mapped[str | None] = mapped_column(String(40))
    trusted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        UniqueConstraint("identity_id", "device_fingerprint", name="uq_identity_device_fingerprint"),
        CheckConstraint("status IN ('active','blocked','revoked')", name="ck_registered_device_status"),
    )


class IdentitySecurityEvent(Base):
    __tablename__ = "identity_security_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    identity_id: Mapped[str | None] = mapped_column(ForeignKey("identities.id", ondelete="SET NULL"), index=True)
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    event_code: Mapped[str] = mapped_column(String(100), nullable=False)
    outcome: Mapped[str] = mapped_column(String(20), nullable=False)
    source: Mapped[str] = mapped_column(String(40), nullable=False, default="application")
    ip_address: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(500))
    correlation_id: Mapped[str | None] = mapped_column(String(80))
    details: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)
    __table_args__ = (
        CheckConstraint("outcome IN ('success','failure','blocked','challenged','unknown')", name="ck_identity_security_event_outcome"),
        Index("ix_identity_security_event_code_time", "event_code", "occurred_at"),
    )
