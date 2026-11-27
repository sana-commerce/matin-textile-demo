"""Versioned business profiles used to configure a SANA deployment.

Profiles select capabilities and defaults; they never fork application code or
silently grant privileged access.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BusinessProfile:
    code: str
    title: str
    business_type: str
    enabled_modules: tuple[str, ...]
    default_locale: str = "fa-IR"
    base_currency: str = "IRR"
    dataset_code: str = ""


PROFILES: dict[str, BusinessProfile] = {
    "retail": BusinessProfile(
        "retail", "خرده‌فروشی و فروشگاه محلی", "retail",
        ("catalog", "sales", "crm", "inventory", "purchasing", "accounting", "treasury"),
        dataset_code="retail-demo-v1",
    ),
    "wholesale": BusinessProfile(
        "wholesale", "عمده‌فروشی و بنکداری", "wholesale",
        ("catalog", "sales", "crm", "inventory", "purchasing", "accounting", "treasury", "credit"),
        dataset_code="wholesale-demo-v1",
    ),
    "distribution": BusinessProfile(
        "distribution", "توزیع و بازرگانی", "distribution",
        ("catalog", "sales", "crm", "inventory", "purchasing", "accounting", "treasury", "logistics"),
        dataset_code="distribution-demo-v1",
    ),
    "garment_manufacturing": BusinessProfile(
        "garment_manufacturing", "تولید پوشاک", "manufacturing",
        ("catalog", "sales", "crm", "inventory", "purchasing", "accounting", "treasury", "production", "quality", "costing"),
        dataset_code="garment-demo-v1",
    ),
    "textile_manufacturing": BusinessProfile(
        "textile_manufacturing", "تولید نساجی", "manufacturing",
        ("catalog", "sales", "crm", "inventory", "purchasing", "accounting", "treasury", "production", "quality", "costing"),
        dataset_code="textile-demo-v1",
    ),
}


def get_business_profile(code: str) -> BusinessProfile:
    normalized = (code or "").strip().lower()
    try:
        return PROFILES[normalized]
    except KeyError as exc:
        raise ValueError(f"Unsupported SANA business profile: {normalized or '<empty>'}") from exc
