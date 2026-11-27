"""Transactional bootstrap of a dedicated SANA database into a business instance.

Infrastructure creation (database, DNS, secrets, object storage) belongs to a
separate deployment adapter. This module initializes records inside an
already-created, migrated database and supports explicit adoption of legacy
organization/branch rows without replacing their identifiers or history.
"""
from __future__ import annotations

from dataclasses import dataclass
from sqlalchemy import select
from sqlalchemy.orm import Session

from .business_profiles import get_business_profile
from .instance_models import SanaInstance
from .models import Branch, Organization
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
    adopt_legacy_organization_id: str | None = None
    adopt_legacy_branch_id: str | None = None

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
        if bool(self.adopt_legacy_organization_id) != bool(self.adopt_legacy_branch_id):
            raise ValueError("legacy organization and branch IDs must be supplied together")
        get_business_profile(self.profile_code)


class InstanceProvisioningError(RuntimeError):
    pass


def provision_business_instance(session: Session, manifest: InstanceManifest) -> SanaInstance:
    """Create an instance and business, optionally adopting named legacy rows.

    Adoption is opt-in and identity-based: the exact organization and branch
    IDs must be supplied, and their codes/relationship are revalidated. Existing
    organization, branch, membership, and business data are never rewritten.
    A database remains a single-instance security boundary.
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
            and (
                not manifest.adopt_legacy_organization_id
                or current.organization_id == manifest.adopt_legacy_organization_id
            )
            and (
                not manifest.adopt_legacy_branch_id
                or current.primary_branch_id == manifest.adopt_legacy_branch_id
            )
        )
        if not same:
            raise InstanceProvisioningError(
                "This database is already registered to a different SANA instance"
            )
        return current

    existing_business = session.scalar(
        select(Business.id).where(Business.business_code == manifest.business_code)
    )
    if existing_business:
        raise InstanceProvisioningError(
            "business_code already exists outside instance bootstrap"
        )

    if manifest.adopt_legacy_organization_id:
        organization = session.get(
            Organization, manifest.adopt_legacy_organization_id
        )
        branch = session.get(Branch, manifest.adopt_legacy_branch_id)
        if not organization or not branch:
            raise InstanceProvisioningError(
                "The explicitly selected legacy organization or branch does not exist"
            )
        if (
            organization.code != manifest.organization_code
            or branch.code != manifest.branch_code
            or branch.organization_id != organization.id
        ):
            raise InstanceProvisioningError(
                "Legacy organization/branch identity or relationship does not match the manifest"
            )
        if not organization.is_active or not branch.is_active:
            raise InstanceProvisioningError(
                "An inactive legacy organization or branch cannot be adopted"
            )
    else:
        if session.scalar(
            select(Organization.id).where(Organization.code == manifest.organization_code)
        ):
            raise InstanceProvisioningError(
                "organization_code already exists; explicit legacy adoption is required"
            )
        organization = Organization(
            code=manifest.organization_code,
            legal_name=manifest.legal_name,
            display_name=manifest.display_name,
            default_locale=manifest.locale or profile.default_locale,
            base_currency=manifest.currency or profile.base_currency,
        )
        session.add(organization)
        session.flush()
        branch = Branch(
            organization_id=organization.id,
            code=manifest.branch_code,
            name=manifest.branch_name,
            branch_type="headquarters",
            is_active=True,
        )
        session.add(branch)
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
