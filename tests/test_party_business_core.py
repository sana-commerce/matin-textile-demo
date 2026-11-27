"""Metadata contract tests for the canonical Party and Business foundation."""
from sana_core.models import Base
import sana_core.party_models  # noqa: F401


def test_party_business_tables_are_registered():
    expected = {
        "parties",
        "party_persons",
        "party_legal_entities",
        "party_identifiers",
        "party_names",
        "party_contacts",
        "party_addresses",
        "party_relationships",
        "businesses",
        "business_organization_links",
        "locations",
        "business_branches",
    }
    assert expected.issubset(set(Base.metadata.tables))


def test_business_organization_link_is_many_to_many():
    table = Base.metadata.tables["business_organization_links"]
    foreign_keys = {fk.target_fullname for fk in table.foreign_keys}
    assert "businesses.id" in foreign_keys
    assert "organizations.id" in foreign_keys
    assert not any(col.name == "organization_id" for col in Base.metadata.tables["businesses"].columns)


def test_party_relationship_is_directional_and_self_link_blocked():
    table = Base.metadata.tables["party_relationships"]
    foreign_keys = {fk.target_fullname for fk in table.foreign_keys}
    assert "parties.id" in foreign_keys
    assert {"from_party_id", "to_party_id"}.issubset(set(table.columns.keys()))
    assert any("from_party_id <> to_party_id" in str(c.sqltext) for c in table.constraints if hasattr(c, "sqltext"))
