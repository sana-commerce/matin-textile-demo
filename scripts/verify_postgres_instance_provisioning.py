"""PostgreSQL integration checks for dedicated SANA instance bootstrap."""
from uuid import uuid4

from sqlalchemy import select

from sana_core.db import session_factory
from sana_core.instance_models import SanaInstance
from sana_core.instance_provisioning import (
    InstanceManifest, InstanceProvisioningError, provision_business_instance,
)
from sana_core.models import Branch, Organization
from sana_core.party_models import Business, BusinessOrganizationLink


def main():
    suffix = uuid4().hex[:10]
    manifest = InstanceManifest(
        instance_code=f"ci-{suffix}",
        display_name="SANA CI Retail",
        legal_name="SANA CI Retail Legal",
        business_code=f"biz-{suffix}",
        organization_code=f"org-{suffix}",
        branch_code="main",
        branch_name="شعبه اصلی",
        profile_code="retail",
    )
    db = session_factory()()
    try:
        instance = provision_business_instance(db, manifest)
        db.commit()
        assert instance.id == "primary"
        assert instance.profile_code == "retail"
        assert "accounting" in instance.config["enabled_modules"]

        # Repeating the exact manifest is idempotent and returns the same IDs.
        repeated = provision_business_instance(db, manifest)
        db.commit()
        assert repeated.organization_id == instance.organization_id
        assert repeated.business_id == instance.business_id
        assert repeated.primary_branch_id == instance.primary_branch_id

        assert db.scalar(select(Organization.id).where(
            Organization.id == instance.organization_id)) is not None
        assert db.scalar(select(Business.id).where(
            Business.id == instance.business_id)) is not None
        assert db.scalar(select(Branch.id).where(
            Branch.id == instance.primary_branch_id)) is not None
        assert db.scalar(select(BusinessOrganizationLink.id).where(
            BusinessOrganizationLink.business_id == instance.business_id,
            BusinessOrganizationLink.organization_id == instance.organization_id,
        )) is not None

        # A different business cannot be bootstrapped into this database.
        conflicting = InstanceManifest(
            instance_code=f"other-{suffix}",
            display_name="Different Instance",
            legal_name="Different Legal",
            business_code=f"other-biz-{suffix}",
            organization_code=f"other-org-{suffix}",
            branch_code="main",
            branch_name="Main",
            profile_code="wholesale",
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
        print("PostgreSQL dedicated-instance bootstrap: create, profile config, "
              "idempotency and single-instance isolation passed.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
