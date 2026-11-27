import pytest

from sana_core.business_profiles import get_business_profile
from sana_core.instance_provisioning import InstanceManifest


@pytest.mark.parametrize("code,business_type", [
    ("retail", "retail"),
    ("wholesale", "wholesale"),
    ("distribution", "distribution"),
    ("garment_manufacturing", "manufacturing"),
    ("textile_manufacturing", "manufacturing"),
])
def test_business_profiles_are_resolvable(code, business_type):
    profile = get_business_profile(code)
    assert profile.business_type == business_type
    assert "accounting" in profile.enabled_modules
    assert profile.dataset_code.endswith("-demo-v1")


def test_unknown_profile_fails_closed():
    with pytest.raises(ValueError):
        get_business_profile("unknown")


def test_manifest_requires_explicit_valid_profile_and_deployment():
    manifest = InstanceManifest(
        instance_code="shop-a", display_name="Shop A", legal_name="Shop A LLC",
        business_code="shop-a-business", organization_code="shop-a-org",
        branch_code="main", branch_name="Main", profile_code="retail",
    )
    manifest.validate()
    with pytest.raises(ValueError):
        InstanceManifest(
            instance_code="shop-b", display_name="Shop B", legal_name="Shop B LLC",
            business_code="shop-b-business", organization_code="shop-b-org",
            branch_code="main", branch_name="Main", profile_code="retail",
            deployment_mode="shared_multi_tenant",
        ).validate()
