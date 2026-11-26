# -*- coding: utf-8 -*-
"""SANA foundation: versioned configuration defaults and audit trail.

This module is an additive foundation for the Matin Textile demo. It intentionally
keeps business configuration separate from UI rendering and never stores secrets.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

CONFIG_DEFINITIONS = {
    "business_display_name": {
        "category": "identity", "label": "نام نمایشی کسب‌وکار",
        "type": "text", "default": "Matin Textile — قماش متین",
        "description": "نامی که در پنل و اسناد نمایشی استفاده می‌شود.",
        "max_length": 120,
    },
    "default_language": {
        "category": "localization", "label": "زبان پیش‌فرض",
        "type": "choice", "default": "fa", "choices": ["fa", "en"],
        "description": "زبان اولیه رابط کاربری.",
    },
    "secondary_language": {
        "category": "localization", "label": "زبان دوم",
        "type": "choice", "default": "en", "choices": ["fa", "en", "ar", "zh"],
        "description": "زبان جایگزین قابل انتخاب در نمونه فعلی.",
    },
    "currency_code": {
        "category": "finance", "label": "واحد پول پایه",
        "type": "choice", "default": "TOMAN", "choices": ["TOMAN", "IRR", "USD", "EUR"],
        "description": "واحد پول نمایشی داده‌های نمونه؛ تغییر آن داده‌های قبلی را تبدیل نمی‌کند.",
    },
    "timezone": {
        "category": "localization", "label": "منطقه زمانی",
        "type": "choice", "default": "Asia/Tehran",
        "choices": ["Asia/Tehran", "Asia/Baku", "UTC"],
        "description": "منطقه زمانی پیش‌فرض نمایش تاریخ و ساعت.",
    },
    "default_sales_unit": {
        "category": "operations", "label": "واحد پیش‌فرض فروش پارچه",
        "type": "choice", "default": "meter", "choices": ["meter", "roll"],
        "description": "واحد پیشنهادی فرم فروش در نمونه نساجی.",
    },
    "whole_roll_sales": {
        "category": "operations", "label": "سیاست فروش رول کامل",
        "type": "boolean", "default": True,
        "description": "سیاست پیش‌فرض نمونه Matin؛ فعال‌سازی فروش جزئی نیازمند توسعه گردش برش و باقیمانده است.",
    },
}

CATEGORY_LABELS = {
    "identity": "هویت کسب‌وکار",
    "localization": "زبان و منطقه",
    "finance": "مالی و واحد پول",
    "operations": "عملیات و فروش",
}

def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def init_foundation(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS sana_configuration_values (
        config_key TEXT PRIMARY KEY,
        config_value TEXT NOT NULL,
        updated_by INTEGER,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS sana_configuration_audit (
        id INTEGER PRIMARY KEY,
        config_key TEXT NOT NULL,
        old_value TEXT,
        new_value TEXT NOT NULL,
        changed_by INTEGER,
        changed_at TEXT NOT NULL,
        change_reason TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_sana_config_audit_key
      ON sana_configuration_audit(config_key, id DESC);
    """)
    for key, definition in CONFIG_DEFINITIONS.items():
        exists = conn.execute(
            "SELECT 1 FROM sana_configuration_values WHERE config_key=?", (key,)
        ).fetchone()
        if not exists:
            conn.execute(
                "INSERT INTO sana_configuration_values(config_key,config_value,updated_at) VALUES(?,?,?)",
                (key, json.dumps(definition["default"], ensure_ascii=False), _now()),
            )

def get_configuration(conn):
    result = {key: item["default"] for key, item in CONFIG_DEFINITIONS.items()}
    rows = conn.execute("SELECT config_key,config_value FROM sana_configuration_values").fetchall()
    for row in rows:
        if row["config_key"] in CONFIG_DEFINITIONS:
            try:
                result[row["config_key"]] = json.loads(row["config_value"])
            except (TypeError, ValueError):
                pass
    return result

def validate_configuration(key, value):
    definition = CONFIG_DEFINITIONS.get(key)
    if not definition:
        raise ValueError("تنظیم ناشناخته است.")
    kind = definition["type"]
    if kind == "boolean":
        if not isinstance(value, bool):
            raise ValueError("مقدار گزینه باید روشن یا خاموش باشد.")
    elif kind == "choice":
        if value not in definition["choices"]:
            raise ValueError("مقدار انتخاب‌شده مجاز نیست.")
    elif kind == "text":
        if not isinstance(value, str) or not value.strip():
            raise ValueError("این مقدار نمی‌تواند خالی باشد.")
        if len(value.strip()) > definition.get("max_length", 200):
            raise ValueError("طول مقدار بیش از حد مجاز است.")
        value = value.strip()
    return value

def update_configuration(conn, key, value, user_id, reason="تغییر از مرکز تنظیمات"):
    value = validate_configuration(key, value)
    old_row = conn.execute(
        "SELECT config_value FROM sana_configuration_values WHERE config_key=?", (key,)
    ).fetchone()
    old_value = old_row["config_value"] if old_row else None
    new_value = json.dumps(value, ensure_ascii=False)
    if old_value == new_value:
        return False
    now = _now()
    conn.execute(
        """INSERT INTO sana_configuration_values(config_key,config_value,updated_by,updated_at)
           VALUES(?,?,?,?)
           ON CONFLICT(config_key) DO UPDATE SET
             config_value=excluded.config_value,
             updated_by=excluded.updated_by,
             updated_at=excluded.updated_at""",
        (key, new_value, user_id, now),
    )
    conn.execute(
        """INSERT INTO sana_configuration_audit
           (config_key,old_value,new_value,changed_by,changed_at,change_reason)
           VALUES(?,?,?,?,?,?)""",
        (key, old_value, new_value, user_id, now, reason),
    )
    return True
