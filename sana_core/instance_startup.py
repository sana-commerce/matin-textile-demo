"""Explicit, idempotent first-boot SANA instance and identity registration.

Set SANA_INSTANCE_BOOTSTRAP_MANIFEST to a JSON InstanceManifest only for a
controlled bootstrap deployment. The operation runs before the WSGI app starts,
inside one database transaction, and fails closed on any mismatch. It adopts
only explicitly named legacy organization/branch rows and provisions canonical
identities for active members of that organization. Remove the variable after
verification; repeating the same manifest is safe.
"""
from __future__ import annotations

import json
import logging
import os

from sqlalchemy import select

from .db import session_scope
from .identity_bootstrap import ensure_identity_for_user_in_session
from .instance_provisioning import InstanceManifest, provision_business_instance
from .models import Membership, User

logger = logging.getLogger("sana.instance_bootstrap")


def run_configured_instance_bootstrap() -> bool:
    raw = os.environ.get("SANA_INSTANCE_BOOTSTRAP_MANIFEST", "").strip()
    if not raw:
        return False
    try:
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError("bootstrap manifest must be a JSON object")
        manifest = InstanceManifest(**payload)
        with session_scope() as db:
            instance = provision_business_instance(db, manifest)
            active_user_ids = db.scalars(
                select(User.id)
                .join(Membership, Membership.user_id == User.id)
                .where(
                    Membership.organization_id == instance.organization_id,
                    Membership.is_active.is_(True),
                    User.is_active.is_(True),
                )
                .distinct()
                .order_by(User.id)
            ).all()
            for user_id in active_user_ids:
                ensure_identity_for_user_in_session(db, user_id)
            logger.info(
                "SANA instance bootstrap verified: code=%s profile=%s organization_id=%s business_id=%s branch_id=%s canonical_users=%s",
                instance.instance_code, instance.profile_code, instance.organization_id,
                instance.business_id, instance.primary_branch_id, len(active_user_ids),
            )
        return True
    except Exception:
        logger.exception("SANA instance bootstrap failed; application startup aborted")
        raise
