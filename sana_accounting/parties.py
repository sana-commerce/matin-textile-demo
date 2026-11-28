"""Shared party registry service."""
from __future__ import annotations
from dataclasses import dataclass
from typing import Callable, Optional
from uuid import UUID

class PartyError(ValueError):
    """Party validation failed."""

@dataclass(frozen=True)
class Party:
    business_instance_id: UUID
    party_kind: str
    display_name: str
    legal_name: Optional[str] = None
    primary_phone: Optional[str] = None
    primary_email: Optional[str] = None

class PartyService:
    def __init__(self, connection_factory: Callable[[], object]):
        self._connection_factory = connection_factory

    def create(self, party: Party) -> UUID:
        if party.party_kind not in ("person","organization"):
            raise PartyError("Party kind must be person or organization.")
        if not party.display_name or not party.display_name.strip():
            raise PartyError("Display name is required.")
        if party.primary_email and len(party.primary_email)>254:
            raise PartyError("Email address is too long.")
        if party.primary_phone and len(party.primary_phone)>40:
            raise PartyError("Phone number is too long.")
        conn=self._connection_factory()
        try:
            cur=conn.cursor()
            cur.execute("SELECT id FROM sana_party WHERE business_instance_id=%s AND display_name=%s AND COALESCE(primary_phone,'')=COALESCE(%s,'') AND is_active=true ORDER BY created_at LIMIT 1",
                        (str(party.business_instance_id),party.display_name.strip(),party.primary_phone))
            existing=cur.fetchone()
            if existing:
                conn.commit()
                return UUID(str(existing[0]))
            cur.execute("""INSERT INTO sana_party
                (business_instance_id,party_kind,display_name,legal_name,primary_phone,primary_email)
                VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
                (str(party.business_instance_id),party.party_kind,party.display_name.strip(),
                 party.legal_name,party.primary_phone,party.primary_email))
            party_id=UUID(str(cur.fetchone()[0]))
            conn.commit()
            return party_id
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
