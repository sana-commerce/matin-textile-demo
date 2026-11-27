from pathlib import Path

import pytest

from scripts.generate_instance_blueprint import (
    InstanceBlueprintConfig,
    build_instance_manifest,
    generate,
    render_blueprint,
)


def base(**overrides):
    values = {
        "slug": "Samin Fashion",
        "display_name": "Samin Fashion",
        "profile_code": "retail",
    }
    values.update(overrides)
    return InstanceBlueprintConfig(**values)


def test_demo_blueprint_has_its_own_database_and_app():
    yaml = render_blueprint(base())
    assert 'name: "sana-samin-fashion-web"' in yaml
    assert 'name: "sana-samin-fashion-db"' in yaml
    assert 'databaseName: "sana_samin_fashion"' in yaml
    assert "fromDatabase:" in yaml
    assert 'key: SANA_DATABASE_URL' in yaml
    assert 'key: SANA_INSTANCE_BOOTSTRAP_MANIFEST' in yaml
    assert 'profile_code' in yaml and '"retail"' in yaml
    assert 'postgresMajorVersion: "16"' in yaml
    assert 'autoDeployTrigger: "off"' in yaml
    assert "preDeployCommand:" not in yaml


def test_manifest_is_instance_specific_and_profile_aware():
    manifest = build_instance_manifest(base(slug="samin-fashion", profile_code="wholesale"))
    assert manifest["instance_code"] == "samin-fashion"
    assert manifest["organization_code"] == "ORG_SAMIN_FASHION"
    assert manifest["business_code"] == "BIZ_SAMIN_FASHION"
    assert manifest["profile_code"] == "wholesale"
    assert manifest["locale"] == "fa-IR"
    assert manifest["currency"] == "IRR"


def test_two_instances_never_share_resource_names():
    first = render_blueprint(base(slug="samin-fashion"))
    second = render_blueprint(base(slug="mehr-style"))
    assert "sana-samin-fashion-db" in first
    assert "sana-mehr-style-db" in second
    assert "sana-mehr-style-db" not in first
    assert "sana-samin-fashion-db" not in second


def test_production_requires_explicit_non_free_plans():
    with pytest.raises(ValueError, match="--web-plan"):
        render_blueprint(base(environment="production"))
    with pytest.raises(ValueError, match="non-free"):
        render_blueprint(base(environment="production", web_plan="free", database_plan="0.5c-1g"))
    yaml = render_blueprint(base(
        environment="production", web_plan="0.5c-512mb", database_plan="0.5c-1g"
    ))
    assert 'plan: "0.5c-512mb"' in yaml
    assert 'plan: "0.5c-1g"' in yaml
    assert "preDeployCommand: alembic upgrade head" in yaml
    assert "startCommand: gunicorn" in yaml
    assert "startCommand: alembic upgrade head && gunicorn" not in yaml


@pytest.mark.parametrize("slug", ["", "---", "a" * 37, "!!!"])
def test_invalid_slug_is_rejected(slug):
    with pytest.raises(ValueError):
        render_blueprint(base(slug=slug))


def test_unknown_profile_is_rejected():
    with pytest.raises(ValueError, match="Unsupported SANA business profile"):
        render_blueprint(base(profile_code="unknown"))


def test_generate_refuses_to_overwrite_existing_blueprint(tmp_path: Path):
    first = generate(base(slug="samin"), tmp_path)
    assert first.exists()
    with pytest.raises(FileExistsError):
        generate(base(slug="samin"), tmp_path)
