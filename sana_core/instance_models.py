"""Per-database SANA instance identity and bootstrap state."""
from __future__ import annotations

from sqlalchemy import CheckConstraint, ForeignKey, JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from .models import Base, TimestampMixin


class SanaInstance(Base, TimestampMixin):
    """Exactly one deployment identity per dedicated SANA database."""
    __tablename__ = "sana_instance"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    instance_code: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(180), nullable=False)
    profile_code: Mapped[str] = mapped_column(String(60), nullable=False)
    deployment_mode: Mapped[str] = mapped_column(String(24), nullable=False)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="RESTRICT"), nullable=False)
    primary_branch_id: Mapped[str] = mapped_column(ForeignKey("branches.id", ondelete="RESTRICT"), nullable=False)
    config: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="provisioned")

    __table_args__ = (
        CheckConstraint("id = 'primary'", name="ck_sana_instance_singleton"),
        CheckConstraint(
            "deployment_mode IN ('cloud','customer_cloud','on_premises','hybrid')",
            name="ck_sana_instance_deployment_mode",
        ),
        CheckConstraint(
            "status IN ('provisioned','active','suspended','decommissioned')",
            name="ck_sana_instance_status",
        ),
    )
