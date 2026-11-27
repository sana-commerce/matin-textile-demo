"""Transactional bootstrap of a dedicated SANA database into a business instance.

Infrastructure creation (database, DNS, secrets, object storage) belongs to a
separate deployment adapter. This module only initializes records inside the
already-created, migrated database and is safe to retry.
"""
from __future__ import annotations

from dataclasses import dataclass
from sqlalchemy import select
from sqlalchemy.orm import Session

from .business_profiles import get_business_profile
from .instance_models import SanaInstance
from .models import Branch, Organization, new_id
from .party_models import Business, BusinessOrganizationLink


@dataclass(frozen=True)
class InstanceManifest:
    instance_code: str
    display_name: str
    legal_name: str
    business_code: str
    organization_code: str
    branch_code: str
    branch_name: str
    profile_code: str
    deployment_mode: str = "cloud"
    locale: str | None = None
    currency: str | None = None

    def validate(self) -> None:
        for field_name in (
            "instance_code", "display_name", "legal_name", "business_code",
            "organization_code", "branch_code", "branch_name", "profile_code",
        ):
            if not str(getattr(self, field_name) or "").strip():
                raise ValueError(f"{field_name} is required")
        if len(self.instance_code) > 80:
            raise ValueError("instance_code exceeds 80 characters")
        if self.deployment_mode not in {"cloud", "customer_cloud", "on_premises", "hybrid"}:
            raise ValueError("unsupported deployment_mode")
        get_business_profile(self.profile_code)


class InstanceProvisioningError(RuntimeError):
    pass


def provision_business_instance(session: Session, manifest: InstanceManifest) -> SanaInstance:
    """Create the instance, organization, business and first branch atomically.

    A database is a single-instance security boundary. A second, different
    manifest cannot be installed into an already registered database.
    """
    manifest.validate()
    profile = get_business_profile(manifest.profile_code)
    current = session.scalar(
        select(SanaInstance).where(SanaInstance.id == "primary").with_for_update()
    )
    if current:
        same = (
            current.instance_code == manifest.instance_code
            and current.profile_code == profile.code
            and current.display_name == manifest.display_name
        )
        if not same:
            raise InstanceProvisioningError(
                "This database is already registered to a different SANA instance"
            )
        return current

    # Detect partial/legacy business data instead of adopting it implicitly.
    if session.scalar(select(Organization.id).where(Organization.code == manifest.organization_code)):
        raise InstanceProvisioningError("organization_code already exists outside instance bootstrap")
    if session.scalar(select(Business.id).where(Business.business_code == manifest.business_code)):
        raise InstanceProvisioningError("business_code already exists outside instance bootstrap")

    organization = Organization(
        code=manifest.organization_code,
        legal_name=manifest.legal_name,
        display_name=manifest.display_name,
        default_locale=manifest.locale or profile.default_locale,
        base_currency=manifest.currency or profile.base_currency,
    )
    session.add(organization)
    session.flush()

    business = Business(
        business_code=manifest.business_code,
        business_name=manifest.display_name,
        business_type=profile.business_type,
        status="active",
        base_currency=manifest.currency or profile.base_currency,
        default_language=manifest.locale or profile.default_locale,
    )
    session.add(business)
    session.flush()

    session.add(BusinessOrganizationLink(
        business_id=business.id,
        organization_id=organization.id,
        relationship_type="operates",
        is_primary=True,
    ))
    branch = Branch(
        organization_id=organization.id,
        code=manifest.branch_code,
        name=manifest.branch_name,
        branch_type="headquarters",
        is_active=True,
    )
    session.add(branch)
    session.flush()

    instance = SanaInstance(
        id="primary",
        instance_code=manifest.instance_code,
        display_name=manifest.display_name,
        profile_code=profile.code,
        deployment_mode=manifest.deployment_mode,
        organization_id=organization.id,
        business_id=business.id,
        primary_branch_id=branch.id,
        config={
            "profile_version": 1,
            "enabled_modules": list(profile.enabled_modules),
            "dataset_code": profile.dataset_code,
            "locale": manifest.locale or profile.default_locale,
            "currency": manifest.currency or profile.base_currency,
        },
        status="provisioned",
    )
    session.add(instance)
    session.flush()
    return instance
