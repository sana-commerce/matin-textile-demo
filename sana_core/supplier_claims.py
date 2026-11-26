"""Supplier claim, evidence and follow-up workflow.

Claim resolution is deliberately separate from physical stock returns and AP credits.
A claim can be investigated and accepted without silently changing inventory or the ledger.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from sqlalchemy import select

from .db import session_scope
from .models import (
    AuditEvent, PurchaseOrder, PurchaseReceipt, SupplierAccount, SupplierBill,
    SupplierReturn, SupplierReturnLine, InventoryLot, PurchaseReceiptLine,
    SupplierCreditNote, SupplierClaim, SupplierClaimEvidence, SupplierClaimActivity,
)


class SupplierClaimRuleError(ValueError):
    """A supplier claim workflow invariant was violated."""


CLAIM_TYPES = {
    "quality_defect", "shortage", "delivery_damage",
    "price_variance", "documentation", "other",
}
EVIDENCE_TYPES = {"photo", "video", "document", "lab_report", "receipt", "sample", "other"}
CLAIM_TRANSITIONS = {
    "open": {"submitted", "closed"},
    "submitted": {"accepted", "partially_accepted", "rejected", "open"},
    "accepted": {"closed"},
    "partially_accepted": {"closed"},
    "rejected": {"closed"},
    "closed": set(),
    "settled": {"closed"},
}


def _amount(value, label: str) -> int:
    try:
        amount = int(value)
    except (TypeError, ValueError):
        raise SupplierClaimRuleError(f"{label} must be a non-negative integer amount.")
    if amount < 0:
        raise SupplierClaimRuleError(f"{label} must be a non-negative integer amount.")
    return amount


def _claim_activity(db, *, claim, activity_type: str, body: str,
                    direction: str | None = None, channel: str | None = None,
                    subject: str | None = None, occurred_at: datetime | None = None,
                    next_follow_up_at: datetime | None = None,
                    created_by: str | None = None) -> None:
    db.add(SupplierClaimActivity(
        supplier_claim_id=claim.id, activity_type=activity_type,
        direction=direction, channel=channel, subject=subject,
        body=body, occurred_at=occurred_at or datetime.now(timezone.utc),
        next_follow_up_at=next_follow_up_at, created_by=created_by,
    ))


def create_supplier_claim(
    *, organization_id: str, supplier_account_id: str, purchase_order_id: str,
    claim_no: str, claim_type: str, description: str,
    purchase_receipt_id: str | None = None, supplier_return_id: str | None = None,
    supplier_bill_id: str | None = None, requested_amount_minor: int = 0,
    reported_at: datetime | None = None, follow_up_at: datetime | None = None,
    created_by: str | None = None,
) -> str:
    number = (claim_no or "").strip()
    kind = (claim_type or "").strip().lower()
    details = (description or "").strip()
    requested = _amount(requested_amount_minor, "Requested amount")
    if not number or not details or kind not in CLAIM_TYPES:
        raise SupplierClaimRuleError("Claim number, description and a supported claim type are required.")
    with session_scope() as db:
        supplier = db.scalar(select(SupplierAccount).where(
            SupplierAccount.id == supplier_account_id,
            SupplierAccount.organization_id == organization_id,
            SupplierAccount.is_active.is_(True),
        ))
        order = db.scalar(select(PurchaseOrder).where(
            PurchaseOrder.id == purchase_order_id,
            PurchaseOrder.organization_id == organization_id,
            PurchaseOrder.supplier_account_id == supplier_account_id,
        ))
        if supplier is None or order is None:
            raise SupplierClaimRuleError("Claim supplier and purchase order must belong to the same organization and supplier.")
        receipt = None
        if purchase_receipt_id:
            receipt = db.scalar(select(PurchaseReceipt).where(
                PurchaseReceipt.id == purchase_receipt_id,
                PurchaseReceipt.organization_id == organization_id,
                PurchaseReceipt.purchase_order_id == purchase_order_id,
            ))
            if receipt is None:
                raise SupplierClaimRuleError("Claim receipt must belong to the selected purchase order.")
        returned = None
        if supplier_return_id:
            returned = db.scalar(select(SupplierReturn).where(
                SupplierReturn.id == supplier_return_id,
                SupplierReturn.organization_id == organization_id,
                SupplierReturn.supplier_account_id == supplier_account_id,
            ))
            origin_order_ids = set(db.scalars(
                select(PurchaseReceipt.purchase_order_id)
                .join(PurchaseOrder, PurchaseOrder.id == PurchaseReceipt.purchase_order_id)
                .join(PurchaseReceiptLine, PurchaseReceiptLine.receipt_id == PurchaseReceipt.id)
                .join(InventoryLot, InventoryLot.id == PurchaseReceiptLine.inventory_lot_id)
                .join(SupplierReturnLine, SupplierReturnLine.inventory_lot_id == InventoryLot.id)
                .where(
                    SupplierReturnLine.supplier_return_id == supplier_return_id,
                    PurchaseReceipt.organization_id == organization_id,
                    PurchaseOrder.organization_id == organization_id,
                    PurchaseOrder.supplier_account_id == supplier_account_id,
                )
            )) if returned else set()
            if returned is None or origin_order_ids != {purchase_order_id}:
                raise SupplierClaimRuleError("Claim return must trace exclusively to the selected purchase order and supplier.")
        bill = None
        if supplier_bill_id:
            bill = db.scalar(select(SupplierBill).where(
                SupplierBill.id == supplier_bill_id,
                SupplierBill.organization_id == organization_id,
                SupplierBill.supplier_account_id == supplier_account_id,
            ))
            if bill is None:
                raise SupplierClaimRuleError("Claim bill must belong to the selected supplier and organization.")
            if bill.purchase_order_id != purchase_order_id:
                raise SupplierClaimRuleError("Claim bill must reference the selected purchase order.")
        row = SupplierClaim(
            organization_id=organization_id, supplier_account_id=supplier_account_id,
            purchase_order_id=purchase_order_id, purchase_receipt_id=receipt.id if receipt else None,
            supplier_return_id=returned.id if returned else None,
            supplier_bill_id=bill.id if bill else None,
            claim_no=number, claim_type=kind, status="open",
            reported_at=reported_at or datetime.now(timezone.utc),
            currency=supplier.currency, requested_amount_minor=requested,
            approved_amount_minor=0, description=details,
            follow_up_at=follow_up_at, created_by=created_by,
        )
        db.add(row)
        db.flush()
        _claim_activity(db, claim=row, activity_type="created",
                        body=f"Claim {number} opened.", created_by=created_by)
        db.add(AuditEvent(
            organization_id=organization_id, actor_user_id=created_by,
            event_code="purchasing.supplier_claim.created",
            entity_type="supplier_claim", entity_id=row.id,
            details={"claim_no": number, "claim_type": kind, "purchase_order_id": purchase_order_id},
        ))
        return row.id


def add_supplier_claim_evidence(
    *, claim_id: str, evidence_type: str, title: str,
    storage_key: str | None = None, external_reference: str | None = None,
    content_sha256: str | None = None, note: str | None = None,
    recorded_at: datetime | None = None, created_by: str | None = None,
) -> str:
    kind, label = (evidence_type or "").strip().lower(), (title or "").strip()
    key, reference = (storage_key or "").strip() or None, (external_reference or "").strip() or None
    digest = (content_sha256 or "").strip().lower() or None
    if kind not in EVIDENCE_TYPES or not label or not (key or reference):
        raise SupplierClaimRuleError("Evidence needs a supported type, title and stored-file key or external reference.")
    if digest and not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise SupplierClaimRuleError("Evidence SHA-256 must contain exactly 64 hexadecimal characters.")
    with session_scope() as db:
        claim = db.scalar(select(SupplierClaim).where(
            SupplierClaim.id == claim_id
        ).with_for_update())
        if claim is None or claim.status in {"closed", "settled"}:
            raise SupplierClaimRuleError("Evidence can only be added to an active supplier claim.")
        row = SupplierClaimEvidence(
            supplier_claim_id=claim.id, evidence_type=kind, title=label,
            storage_key=key, external_reference=reference, content_sha256=digest,
            note=note, recorded_at=recorded_at or datetime.now(timezone.utc),
            created_by=created_by,
        )
        db.add(row)
        db.flush()
        _claim_activity(db, claim=claim, activity_type="evidence_added",
                        body=f"Evidence added: {label}", created_by=created_by)
        return row.id


def record_supplier_claim_communication(
    *, claim_id: str, direction: str, channel: str, body: str,
    subject: str | None = None, occurred_at: datetime | None = None,
    next_follow_up_at: datetime | None = None, created_by: str | None = None,
) -> str:
    direction = (direction or "").strip().lower()
    channel = (channel or "").strip().lower()
    message = (body or "").strip()
    if direction not in {"inbound", "outbound", "internal"} or channel not in {
        "phone", "email", "sms", "meeting", "portal", "other"
    } or not message:
        raise SupplierClaimRuleError("Communication needs a valid direction, channel and message.")
    with session_scope() as db:
        claim = db.scalar(select(SupplierClaim).where(
            SupplierClaim.id == claim_id
        ).with_for_update())
        if claim is None or claim.status in {"closed", "settled"}:
            raise SupplierClaimRuleError("Communication can only be logged on an active supplier claim.")
        when = occurred_at or datetime.now(timezone.utc)
        row = SupplierClaimActivity(
            supplier_claim_id=claim.id, activity_type="communication",
            direction=direction, channel=channel, subject=subject,
            body=message, occurred_at=when,
            next_follow_up_at=next_follow_up_at, created_by=created_by,
        )
        db.add(row)
        if next_follow_up_at:
            claim.follow_up_at = next_follow_up_at
        db.flush()
        return row.id


def transition_supplier_claim(
    *, claim_id: str, target_status: str, approved_amount_minor: int | None = None,
    resolution: str | None = None, follow_up_at: datetime | None = None,
    actor_user_id: str | None = None,
) -> None:
    target = (target_status or "").strip().lower()
    if target in {"settled"}:
        raise SupplierClaimRuleError("A claim is settled only by linking a posted supplier credit note.")
    with session_scope() as db:
        claim = db.scalar(select(SupplierClaim).where(
            SupplierClaim.id == claim_id
        ).with_for_update())
        if claim is None:
            raise SupplierClaimRuleError("Supplier claim was not found.")
        if target not in CLAIM_TRANSITIONS.get(claim.status, set()):
            raise SupplierClaimRuleError(f"Claim cannot move from {claim.status} to {target}.")
        if target in {"accepted", "partially_accepted"}:
            if approved_amount_minor is None:
                raise SupplierClaimRuleError("An accepted claim requires an approved amount.")
            approved = _amount(approved_amount_minor, "Approved amount")
            if approved > claim.requested_amount_minor:
                raise SupplierClaimRuleError("Approved amount cannot exceed the requested amount.")
            if target == "partially_accepted" and not (0 < approved < claim.requested_amount_minor):
                raise SupplierClaimRuleError("A partially accepted claim needs an amount below the requested amount.")
            claim.approved_amount_minor = approved
        elif approved_amount_minor is not None:
            raise SupplierClaimRuleError("Approved amount is only set when accepting a claim.")
        if target in {"accepted", "partially_accepted", "rejected", "closed"} and not (resolution or "").strip():
            raise SupplierClaimRuleError("A resolution note is required for this claim decision.")
        claim.status = target
        if resolution is not None:
            claim.resolution = resolution.strip()
        if follow_up_at is not None:
            claim.follow_up_at = follow_up_at
        _claim_activity(db, claim=claim, activity_type="status_change",
                        body=f"Status changed to {target}. {claim.resolution or ''}".strip(),
                        next_follow_up_at=follow_up_at, created_by=actor_user_id)
        db.add(AuditEvent(
            organization_id=claim.organization_id, actor_user_id=actor_user_id,
            event_code="purchasing.supplier_claim.status_changed",
            entity_type="supplier_claim", entity_id=claim.id,
            details={"status": target, "approved_amount_minor": claim.approved_amount_minor},
        ))



def get_supplier_claim_follow_ups(
    organization_id: str, as_of: datetime | None = None,
) -> list[dict]:
    """Return active supplier claims whose next follow-up is due or overdue."""
    when = as_of or datetime.now(timezone.utc)
    with session_scope() as db:
        claims = list(db.scalars(select(SupplierClaim).where(
            SupplierClaim.organization_id == organization_id,
            SupplierClaim.status.not_in({"settled", "closed", "rejected"}),
            SupplierClaim.follow_up_at.is_not(None),
            SupplierClaim.follow_up_at <= when,
        ).order_by(SupplierClaim.follow_up_at.asc(), SupplierClaim.created_at.asc())))
        return [{
            "claim_id": claim.id,
            "claim_no": claim.claim_no,
            "supplier_account_id": claim.supplier_account_id,
            "purchase_order_id": claim.purchase_order_id,
            "claim_type": claim.claim_type,
            "status": claim.status,
            "follow_up_at": claim.follow_up_at.isoformat(),
            "requested_amount_minor": claim.requested_amount_minor,
            "approved_amount_minor": claim.approved_amount_minor,
            "currency": claim.currency,
        } for claim in claims]


def settle_supplier_claim(
    *, claim_id: str, supplier_credit_note_id: str,
    actor_user_id: str | None = None,
) -> None:
    with session_scope() as db:
        claim = db.scalar(select(SupplierClaim).where(
            SupplierClaim.id == claim_id
        ).with_for_update())
        note = db.scalar(select(SupplierCreditNote).where(
            SupplierCreditNote.id == supplier_credit_note_id
        ).with_for_update())
        if claim is None or note is None:
            raise SupplierClaimRuleError("Claim or supplier credit note was not found.")
        if claim.supplier_credit_note_id == note.id and claim.status == "settled":
            return
        if claim.supplier_credit_note_id:
            raise SupplierClaimRuleError("Claim is already linked to a settlement credit note.")
        if claim.status not in {"accepted", "partially_accepted"}:
            raise SupplierClaimRuleError("Only an accepted claim can be financially settled.")
        if note.status != "posted" or note.organization_id != claim.organization_id:
            raise SupplierClaimRuleError("Claim settlement requires a posted credit note in the same organization.")
        if note.supplier_account_id != claim.supplier_account_id:
            raise SupplierClaimRuleError("Credit note supplier does not match the claim supplier.")
        bill = db.scalar(select(SupplierBill).where(
            SupplierBill.id == note.supplier_bill_id,
            SupplierBill.organization_id == claim.organization_id,
            SupplierBill.supplier_account_id == claim.supplier_account_id,
        ))
        if bill is None or bill.purchase_order_id != claim.purchase_order_id:
            raise SupplierClaimRuleError("Credit note bill must trace to the claim's exact purchase order.")
        if claim.supplier_bill_id and note.supplier_bill_id != claim.supplier_bill_id:
            raise SupplierClaimRuleError("Credit note bill does not match the claim bill.")
        if claim.supplier_return_id and note.supplier_return_id != claim.supplier_return_id:
            raise SupplierClaimRuleError("Credit note must reference the claim's physical return.")
        if note.currency != claim.currency or int(note.total_minor) > int(claim.approved_amount_minor):
            raise SupplierClaimRuleError("Credit note currency or amount exceeds the approved claim.")
        claim.supplier_credit_note_id = note.id
        claim.status = "settled"
        claim.resolution = (claim.resolution or "") + f" Settled by supplier credit note {note.credit_note_no}."
        _claim_activity(db, claim=claim, activity_type="settled",
                        body=f"Financial settlement posted through credit note {note.credit_note_no}.",
                        created_by=actor_user_id)
        db.add(AuditEvent(
            organization_id=claim.organization_id, actor_user_id=actor_user_id,
            event_code="purchasing.supplier_claim.settled",
            entity_type="supplier_claim", entity_id=claim.id,
            details={"supplier_credit_note_id": note.id, "amount_minor": note.total_minor},
        ))
