"""Shared PostgreSQL repositories. All methods use the caller's transaction."""
from __future__ import annotations
from dataclasses import dataclass
from datetime import date
from typing import Optional
from uuid import UUID
from .context import BusinessContext


class RepositoryError(ValueError):
    """A scoped repository operation is invalid or its resource is unavailable."""


def _scope(context: BusinessContext) -> str:
    if not isinstance(context, BusinessContext):
        raise RepositoryError("An explicit business context is required.")
    return str(context.business_instance_id)


@dataclass(frozen=True)
class BusinessRecord:
    id: UUID
    code: str
    display_name: str
    status: str
    base_currency: str
    timezone: str
    default_language: str


@dataclass(frozen=True)
class PartyRecord:
    id: UUID
    party_kind: str
    display_name: str
    legal_name: Optional[str]
    primary_phone: Optional[str]
    primary_email: Optional[str]
    is_active: bool


@dataclass(frozen=True)
class LedgerRecord:
    id: UUID
    code: str
    name: str
    base_currency: str
    fiscal_year_label: str
    status: str


@dataclass(frozen=True)
class BusinessUnitRecord:
    id: UUID
    parent_id: Optional[UUID]
    code: str
    name: str
    unit_type: str
    is_active: bool


class BusinessRepository:
    def get(self, connection, context: BusinessContext) -> Optional[BusinessRecord]:
        cur = connection.cursor()
        try:
            cur.execute("""SELECT id,code,display_name,status,base_currency,timezone,default_language
                           FROM sana_business_instance WHERE id=%s""", (_scope(context),))
            row = cur.fetchone()
            return BusinessRecord(UUID(str(row[0])), row[1], row[2], row[3],
                                  str(row[4]).strip(), row[5], row[6]) if row else None
        finally:
            cur.close()


class AccessRepository:
    """Checks membership and permission inside the caller's current transaction."""
    def require_membership(self, connection, context: BusinessContext) -> UUID:
        if context.actor_user_id is None:
            raise RepositoryError("An authenticated actor is required.")
        cur = connection.cursor()
        try:
            cur.execute("""SELECT m.id
                           FROM sana_business_membership m
                           JOIN sana_business_instance b ON b.id=m.business_instance_id
                           JOIN sana_user_identity u ON u.id=m.user_id
                           WHERE m.business_instance_id=%s AND m.user_id=%s
                             AND m.status='active' AND b.status='active' AND u.status='active'""",
                        (_scope(context), str(context.actor_user_id)))
            row = cur.fetchone()
            if row is None:
                raise RepositoryError("The actor has no active membership in this business.")
            return UUID(str(row[0]))
        finally:
            cur.close()

    def require_permission(self, connection, context: BusinessContext, permission_code: str) -> UUID:
        if not permission_code or len(permission_code) > 120:
            raise RepositoryError("A valid permission code is required.")
        if context.actor_user_id is None:
            raise RepositoryError("An authenticated actor is required.")
        cur = connection.cursor()
        try:
            cur.execute("""SELECT m.id
                           FROM sana_business_membership m
                           JOIN sana_business_instance b ON b.id=m.business_instance_id
                           JOIN sana_user_identity u ON u.id=m.user_id
                           JOIN sana_role_permission rp ON rp.role_id=m.role_id
                           JOIN sana_permission p ON p.code=rp.permission_code
                           WHERE m.business_instance_id=%s AND m.user_id=%s
                             AND m.status='active' AND b.status='active' AND u.status='active'
                             AND p.code=%s""",
                        (_scope(context), str(context.actor_user_id), permission_code))
            row = cur.fetchone()
            if row is None:
                raise RepositoryError("The actor is not authorized for this operation.")
            return UUID(str(row[0]))
        finally:
            cur.close()


class LedgerRepository:
    def get(self, connection, context: BusinessContext, ledger_id: UUID) -> Optional[LedgerRecord]:
        cur = connection.cursor()
        try:
            cur.execute("""SELECT l.id,l.code,l.name,l.base_currency,l.fiscal_year_label,l.status
                           FROM sana_ledger l
                           JOIN sana_business_instance b ON b.id=l.business_instance_id
                           WHERE l.id=%s AND l.business_instance_id=%s""",
                        (str(ledger_id), _scope(context)))
            row = cur.fetchone()
            return LedgerRecord(UUID(str(row[0])), row[1], row[2], str(row[3]).strip(),
                                 row[4], row[5]) if row else None
        finally:
            cur.close()

    def list(self, connection, context: BusinessContext) -> list[LedgerRecord]:
        cur = connection.cursor()
        try:
            cur.execute("""SELECT id,code,name,base_currency,fiscal_year_label,status
                           FROM sana_ledger WHERE business_instance_id=%s
                           ORDER BY fiscal_year_label DESC,code""", (_scope(context),))
            return [LedgerRecord(UUID(str(r[0])),r[1],r[2],str(r[3]).strip(),r[4],r[5])
                    for r in cur.fetchall()]
        finally:
            cur.close()


class PartyRepository:
    def create(self, connection, context: BusinessContext, *, party_kind: str,
               display_name: str, legal_name: Optional[str] = None,
               primary_phone: Optional[str] = None,
               primary_email: Optional[str] = None) -> UUID:
        if party_kind not in ("person", "organization"):
            raise RepositoryError("Party kind must be person or organization.")
        name = display_name.strip() if isinstance(display_name, str) else ""
        if not name or len(name) > 200:
            raise RepositoryError("Party display name must contain 1–200 characters.")
        cur = connection.cursor()
        try:
            cur.execute("""INSERT INTO sana_party
                           (business_instance_id,party_kind,display_name,legal_name,primary_phone,primary_email)
                           VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (_scope(context),party_kind,name,legal_name,primary_phone,primary_email))
            row = cur.fetchone()
            return UUID(str(row[0]))
        finally:
            cur.close()

    def get(self, connection, context: BusinessContext, party_id: UUID) -> Optional[PartyRecord]:
        cur = connection.cursor()
        try:
            cur.execute("""SELECT id,party_kind,display_name,legal_name,primary_phone,primary_email,is_active
                           FROM sana_party WHERE id=%s AND business_instance_id=%s""",
                        (str(party_id),_scope(context)))
            r=cur.fetchone()
            return PartyRecord(UUID(str(r[0])),r[1],r[2],r[3],r[4],r[5],r[6]) if r else None
        finally:
            cur.close()

    def search(self, connection, context: BusinessContext, *, query: str = "",
               active_only: bool = True, limit: int = 50) -> list[PartyRecord]:
        if type(limit) is not int or not 1 <= limit <= 200:
            raise RepositoryError("Party search limit must be between 1 and 200.")
        term = query.strip()
        cur = connection.cursor()
        try:
            cur.execute("""SELECT id,party_kind,display_name,legal_name,primary_phone,primary_email,is_active
                           FROM sana_party
                           WHERE business_instance_id=%s
                             AND (%s='' OR display_name ILIKE %s OR legal_name ILIKE %s
                                  OR primary_phone ILIKE %s OR primary_email ILIKE %s)
                             AND (%s=false OR is_active=true)
                           ORDER BY display_name,id LIMIT %s""",
                        (_scope(context),term,f"%{term}%",f"%{term}%",f"%{term}%",
                         f"%{term}%",active_only,limit))
            return [PartyRecord(UUID(str(r[0])),r[1],r[2],r[3],r[4],r[5],r[6])
                    for r in cur.fetchall()]
        finally:
            cur.close()


class BusinessUnitRepository:
    VALID_TYPES = {"head_office","branch","warehouse","factory","workshop","department","other"}

    def create(self, connection, context: BusinessContext, *, code: str, name: str,
               unit_type: str, parent_id: Optional[UUID] = None) -> UUID:
        code_value = code.strip() if isinstance(code,str) else ""
        name_value = name.strip() if isinstance(name,str) else ""
        if not code_value or len(code_value)>60 or not name_value or len(name_value)>160:
            raise RepositoryError("Business unit code and name are required and must fit their limits.")
        if unit_type not in self.VALID_TYPES:
            raise RepositoryError("Unsupported business unit type.")
        cur=connection.cursor()
        try:
            cur.execute("""INSERT INTO sana_business_unit
                           (business_instance_id,parent_id,code,name,unit_type)
                           VALUES (%s,%s,%s,%s,%s) RETURNING id""",
                        (_scope(context),str(parent_id) if parent_id else None,
                         code_value,name_value,unit_type))
            return UUID(str(cur.fetchone()[0]))
        finally:
            cur.close()

    def list(self, connection, context: BusinessContext, *, active_only: bool = True) -> list[BusinessUnitRecord]:
        cur=connection.cursor()
        try:
            cur.execute("""SELECT id,parent_id,code,name,unit_type,is_active
                           FROM sana_business_unit WHERE business_instance_id=%s
                             AND (%s=false OR is_active=true)
                           ORDER BY code""",(_scope(context),active_only))
            return [BusinessUnitRecord(UUID(str(r[0])),UUID(str(r[1])) if r[1] else None,
                                       r[2],r[3],r[4],r[5]) for r in cur.fetchall()]
        finally:
            cur.close()
