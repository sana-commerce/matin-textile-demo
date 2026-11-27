"""Explicit, idempotent first-boot SANA instance registration.

Set SANA_INSTANCE_BOOTSTRAP_MANIFEST to a JSON InstanceManifest only for a
controlled bootstrap deployment. The operation runs before the WSGI app starts,
inside one database transaction, and fails closed on any mismatch. Keeping the
same manifest is safe on restarts; remove the variable after verification.
"""
from __future__ import annotations

import json
import logging
import os

from .db import session_scope
from .instance_provisioning import InstanceManifest, provision_business_instance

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
            logger.info(
                "SANA instance bootstrap verified: code=%s profile=%s organization_id=%s business_id=%s branch_id=%s",
                instance.instance_code, instance.profile_code, instance.organization_id,
                instance.business_id, instance.primary_branch_id,
            )
        return True
    except Exception:
        logger.exception("SANA instance bootstrap failed; application startup aborted")
        raise
