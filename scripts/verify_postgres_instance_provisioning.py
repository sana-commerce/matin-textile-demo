"""PostgreSQL integration checks for dedicated SANA instance bootstrap."""
from uuid import uuid4

from sqlalchemy import func, select

from sana_core.db import session_factory
from sana_core.instance_models import SanaInstance
from sana_core.instance_provisioning import (
    InstanceManifest, InstanceProvisioningError, provision_business_instance,
)
from sana_core.models import Branch, Organization
from sana_core.party_models import Business, BusinessOrganizationLink


def main():
    suffix = uuid4().hex[:10]
    db = session_factory()()
    try:
        # Simulate the pre-existing legacy Matin organization and branch. The
        # instance bootstrap must explicitly adopt these exact rows, not clone
        # them or rewrite their identifiers.
        legacy_org = Organization(
            code=f"legacy-org-{suffix}",
            legal_name="Matin Textile Legal",
            display_name="Matin Textile",
            default_locale="fa-IR",
            base_currency="IRR",
        )
        db.add(legacy_org)
        db.flush()
        legacy_branch = Branch(
            organization_id=legacy_org.id,
            code="MAIN",
            name="شعبه اصلی",
            branch_type="headquarters",
            is_active=True,
        )
        db.add(legacy_branch)
        db.flush()
        legacy_org_id, legacy_branch_id = legacy_org.id, legacy_branch.id

        manifest = InstanceManifest(
            instance_code=f"matin-{suffix}",
            display_name="Matin Textile",
            legal_name="Matin Textile Legal",
            business_code=f"biz-{suffix}",
            organization_code=legacy_org.code,
            branch_code=legacy_branch.code,
            branch_name=legacy_branch.name,
            profile_code="wholesale",
            locale="fa-IR",
            currency="IRR",
            adopt_legacy_organization_id=legacy_org_id,
            adopt_legacy_branch_id=legacy_branch_id,
        )
        instance = provision_business_instance(db, manifest)
        db.commit()

        assert instance.id == "primary"
        assert instance.profile_code == "wholesale"
        assert "accounting" in instance.config["enabled_modules"]
        assert "credit" in instance.config["enabled_modules"]
        assert instance.organization_id == legacy_org_id
        assert instance.primary_branch_id == legacy_branch_id

        # Repeating the exact manifest is idempotent and returns the same IDs.
        repeated = provision_business_instance(db, manifest)
        db.commit()
        assert repeated.organization_id == instance.organization_id
        assert repeated.business_id == instance.business_id
        assert repeated.primary_branch_id == instance.primary_branch_id

        assert db.scalar(select(Organization.id).where(
            Organization.id == legacy_org_id)) is not None
        assert db.scalar(select(Branch.id).where(
            Branch.id == legacy_branch_id)) is not None
        assert db.scalar(select(Business.id).where(
            Business.id == instance.business_id)) is not None
        assert db.scalar(select(BusinessOrganizationLink.id).where(
            BusinessOrganizationLink.business_id == instance.business_id,
            BusinessOrganizationLink.organization_id == legacy_org_id,
        )) is not None
        assert db.scalar(select(func.count()).select_from(Organization).where(
            Organization.code == manifest.organization_code)) == 1
        assert db.scalar(select(func.count()).select_from(Branch).where(
            Branch.organization_id == legacy_org_id,
            Branch.code == manifest.branch_code,
        )) == 1

        # A mismatched branch identity must be rejected before any adoption.
        bad = InstanceManifest(
            instance_code=f"bad-{suffix}",
            display_name="Matin Textile",
            legal_name="Matin Textile Legal",
            business_code=f"bad-biz-{suffix}",
            organization_code=manifest.organization_code,
            branch_code="NOT-MAIN",
            branch_name="Wrong branch",
            profile_code="wholesale",
            adopt_legacy_organization_id=legacy_org_id,
            adopt_legacy_branch_id=legacy_branch_id,
        )
        try:
            provision_business_instance(db, bad)
        except InstanceProvisioningError:
            db.rollback()
        else:
            raise AssertionError("mismatched legacy branch must not be adopted")

        # A different instance cannot be bootstrapped into this database.
        conflicting = InstanceManifest(
            instance_code=f"other-{suffix}",
            display_name="Different Instance",
            legal_name="Different Legal",
            business_code=f"other-biz-{suffix}",
            organization_code=f"other-org-{suffix}",
            branch_code="main",
            branch_name="Main",
            profile_code="retail",
        )
        try:
            provision_business_instance(db, conflicting)
        except InstanceProvisioningError:
            db.rollback()
        else:
            raise AssertionError("a database must not host a second instance identity")

        assert db.scalar(select(SanaInstance.id).where(
            SanaInstance.id == "primary")) == "primary"
        assert db.scalar(select(Organization.id).where(
            Organization.code == conflicting.organization_code)) is None
        print(
            "PostgreSQL dedicated-instance bootstrap: explicit legacy adoption, "
            "preserved organization/branch IDs, wholesale profile, idempotency "
            "and single-instance isolation passed."
        )
    finally:
        db.close()


if __name__ == "__main__":
    main()
