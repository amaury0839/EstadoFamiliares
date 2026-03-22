from __future__ import annotations

import os
import shutil
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional


SUPPORTED_CURRENCIES = ("USD", "DOP", "EUR")
SUPPORTED_ACCOUNT_TYPES = (
    "Efectivo",
    "Banco",
    "Broker",
    "Crypto Wallet",
    "Otro Activo Liquido",
    "Pasivo",
)
SUPPORTED_BACKUP_PROVIDERS = (
    "iCloud Drive",
    "Google Drive",
    "Dropbox",
    "OneDrive",
    "Otra carpeta",
)


@dataclass(frozen=True)
class WealthSummary:
    base_currency: str
    total_assets_base: float
    total_liabilities_base: float
    net_worth_base: float
    accounts_count: int
    last_backup_at: Optional[str]


SCHEMA_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS wealth_profile (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        profile_name TEXT NOT NULL,
        portfolio_name TEXT NOT NULL,
        base_currency TEXT NOT NULL,
        display_currency TEXT NOT NULL,
        initial_unit_value REAL NOT NULL DEFAULT 100.0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS wealth_accounts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        account_name TEXT NOT NULL,
        account_type TEXT NOT NULL,
        institution_name TEXT,
        currency_code TEXT NOT NULL,
        balance_original REAL NOT NULL,
        notes TEXT,
        is_liability INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS wealth_fx_rates (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        rate_date TEXT NOT NULL,
        from_currency TEXT NOT NULL,
        to_currency TEXT NOT NULL,
        rate REAL NOT NULL,
        source TEXT NOT NULL DEFAULT 'MANUAL',
        created_at TEXT NOT NULL,
        UNIQUE(rate_date, from_currency, to_currency)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS wealth_backup_settings (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        provider_name TEXT NOT NULL,
        backup_folder TEXT NOT NULL,
        local_backup_folder TEXT NOT NULL,
        backup_on_close INTEGER NOT NULL DEFAULT 1,
        daily_backup INTEGER NOT NULL DEFAULT 1,
        keep_local_copy INTEGER NOT NULL DEFAULT 1,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS wealth_backup_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        backup_path TEXT NOT NULL,
        provider_name TEXT NOT NULL,
        backup_type TEXT NOT NULL,
        status TEXT NOT NULL,
        created_at TEXT NOT NULL,
        message TEXT
    )
    """,
]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def init_wealth_db(db_path: str) -> None:
    os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        for statement in SCHEMA_STATEMENTS:
            conn.execute(statement)
        row = conn.execute("SELECT COUNT(*) FROM wealth_profile").fetchone()
        if int(row[0]) == 0:
            now = _utc_now()
            conn.execute(
                """
                INSERT INTO wealth_profile (
                    id, profile_name, portfolio_name, base_currency, display_currency,
                    initial_unit_value, created_at, updated_at
                ) VALUES (1, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "Patrimonio Personal",
                    "Fondo Patrimonial Personal",
                    "USD",
                    "USD",
                    100.0,
                    now,
                    now,
                ),
            )
        row = conn.execute("SELECT COUNT(*) FROM wealth_backup_settings").fetchone()
        if int(row[0]) == 0:
            now = _utc_now()
            default_local = str((Path.home() / "Documents" / "PatrimonioApp" / "Backups" / "Local").expanduser())
            conn.execute(
                """
                INSERT INTO wealth_backup_settings (
                    id, provider_name, backup_folder, local_backup_folder,
                    backup_on_close, daily_backup, keep_local_copy, updated_at
                ) VALUES (1, ?, ?, ?, 1, 1, 1, ?)
                """,
                ("Otra carpeta", default_local, default_local, now),
            )


def get_profile(db_path: str) -> dict[str, Any]:
    init_wealth_db(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM wealth_profile WHERE id = 1").fetchone()
    return dict(row) if row else {}


def update_profile(
    db_path: str,
    profile_name: str,
    portfolio_name: str,
    base_currency: str,
    display_currency: str,
    initial_unit_value: float,
) -> None:
    init_wealth_db(db_path)
    if base_currency not in SUPPORTED_CURRENCIES:
        raise ValueError("Moneda base no soportada.")
    if display_currency not in SUPPORTED_CURRENCIES:
        raise ValueError("Moneda de presentacion no soportada.")
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            UPDATE wealth_profile
            SET profile_name = ?, portfolio_name = ?, base_currency = ?,
                display_currency = ?, initial_unit_value = ?, updated_at = ?
            WHERE id = 1
            """,
            (
                profile_name.strip() or "Patrimonio Personal",
                portfolio_name.strip() or "Fondo Patrimonial Personal",
                base_currency,
                display_currency,
                float(initial_unit_value),
                _utc_now(),
            ),
        )


def list_accounts(db_path: str) -> list[dict[str, Any]]:
    init_wealth_db(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT *
            FROM wealth_accounts
            ORDER BY is_liability ASC, currency_code, account_name
            """
        ).fetchall()
    return [dict(row) for row in rows]


def add_account(
    db_path: str,
    account_name: str,
    account_type: str,
    institution_name: str,
    currency_code: str,
    balance_original: float,
    notes: str = "",
    is_liability: bool = False,
) -> None:
    init_wealth_db(db_path)
    if currency_code not in SUPPORTED_CURRENCIES:
        raise ValueError("Moneda no soportada.")
    now = _utc_now()
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO wealth_accounts (
                account_name, account_type, institution_name, currency_code,
                balance_original, notes, is_liability, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                account_name.strip(),
                account_type,
                institution_name.strip(),
                currency_code,
                float(balance_original),
                notes.strip(),
                1 if is_liability else 0,
                now,
                now,
            ),
        )


def upsert_fx_rate(
    db_path: str,
    rate_date: str,
    from_currency: str,
    to_currency: str,
    rate: float,
    source: str = "MANUAL",
) -> None:
    init_wealth_db(db_path)
    if from_currency == to_currency:
        raise ValueError("La moneda origen y destino no pueden ser iguales.")
    now = _utc_now()
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO wealth_fx_rates (rate_date, from_currency, to_currency, rate, source, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(rate_date, from_currency, to_currency) DO UPDATE SET
                rate = excluded.rate,
                source = excluded.source,
                created_at = excluded.created_at
            """,
            (rate_date, from_currency, to_currency, float(rate), source, now),
        )


def list_fx_rates(db_path: str) -> list[dict[str, Any]]:
    init_wealth_db(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT rate_date, from_currency, to_currency, rate, source, created_at
            FROM wealth_fx_rates
            ORDER BY rate_date DESC, from_currency, to_currency
            """
        ).fetchall()
    return [dict(row) for row in rows]


def get_latest_fx_rate(db_path: str, from_currency: str, to_currency: str) -> Optional[float]:
    if from_currency == to_currency:
        return 1.0
    init_wealth_db(db_path)
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT rate
            FROM wealth_fx_rates
            WHERE from_currency = ? AND to_currency = ?
            ORDER BY rate_date DESC, id DESC
            LIMIT 1
            """,
            (from_currency, to_currency),
        ).fetchone()
        if row:
            return float(row[0])
        inverse = conn.execute(
            """
            SELECT rate
            FROM wealth_fx_rates
            WHERE from_currency = ? AND to_currency = ?
            ORDER BY rate_date DESC, id DESC
            LIMIT 1
            """,
            (to_currency, from_currency),
        ).fetchone()
    if inverse and float(inverse[0]) != 0:
        return 1.0 / float(inverse[0])
    return None


def convert_amount(db_path: str, amount: float, from_currency: str, to_currency: str) -> Optional[float]:
    rate = get_latest_fx_rate(db_path, from_currency, to_currency)
    if rate is None:
        return None
    return float(amount) * rate


def get_summary(db_path: str) -> WealthSummary:
    init_wealth_db(db_path)
    profile = get_profile(db_path)
    base_currency = profile.get("base_currency", "USD")
    total_assets_base = 0.0
    total_liabilities_base = 0.0
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        accounts = conn.execute("SELECT * FROM wealth_accounts").fetchall()
        backup_row = conn.execute(
            "SELECT created_at FROM wealth_backup_runs WHERE status = 'SUCCESS' ORDER BY id DESC LIMIT 1"
        ).fetchone()
    for account in accounts:
        value = convert_amount(db_path, float(account["balance_original"]), account["currency_code"], base_currency)
        if value is None:
            continue
        if int(account["is_liability"]):
            total_liabilities_base += value
        else:
            total_assets_base += value
    return WealthSummary(
        base_currency=base_currency,
        total_assets_base=round(total_assets_base, 2),
        total_liabilities_base=round(total_liabilities_base, 2),
        net_worth_base=round(total_assets_base - total_liabilities_base, 2),
        accounts_count=len(accounts),
        last_backup_at=backup_row[0] if backup_row else None,
    )


def get_backup_settings(db_path: str) -> dict[str, Any]:
    init_wealth_db(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM wealth_backup_settings WHERE id = 1").fetchone()
    return dict(row) if row else {}


def update_backup_settings(
    db_path: str,
    provider_name: str,
    backup_folder: str,
    local_backup_folder: str,
    backup_on_close: bool,
    daily_backup: bool,
    keep_local_copy: bool,
) -> None:
    init_wealth_db(db_path)
    now = _utc_now()
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            UPDATE wealth_backup_settings
            SET provider_name = ?, backup_folder = ?, local_backup_folder = ?,
                backup_on_close = ?, daily_backup = ?, keep_local_copy = ?, updated_at = ?
            WHERE id = 1
            """,
            (
                provider_name,
                backup_folder,
                local_backup_folder,
                1 if backup_on_close else 0,
                1 if daily_backup else 0,
                1 if keep_local_copy else 0,
                now,
            ),
        )


def create_backup_snapshot(db_path: str) -> tuple[bool, str]:
    init_wealth_db(db_path)
    settings = get_backup_settings(db_path)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    file_name = f"wealth_backup_{timestamp}.sqlite"
    local_folder = Path(settings["local_backup_folder"]).expanduser()
    cloud_folder = Path(settings["backup_folder"]).expanduser()
    local_folder.mkdir(parents=True, exist_ok=True)
    cloud_folder.mkdir(parents=True, exist_ok=True)
    local_target = local_folder / file_name
    try:
        shutil.copy2(db_path, local_target)
        message = f"Backup local creado en {local_target}"
        if str(cloud_folder) != str(local_folder):
            cloud_target = cloud_folder / file_name
            shutil.copy2(db_path, cloud_target)
            message = f"Backup local y cloud creado en {local_target} y {cloud_target}"
        _register_backup_run(db_path, str(local_target), settings["provider_name"], "FULL", "SUCCESS", message)
        return True, message
    except Exception as exc:
        _register_backup_run(db_path, str(local_target), settings["provider_name"], "FULL", "ERROR", str(exc))
        return False, f"No se pudo crear el backup: {exc}"


def _register_backup_run(
    db_path: str,
    backup_path: str,
    provider_name: str,
    backup_type: str,
    status: str,
    message: str,
) -> None:
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO wealth_backup_runs (
                backup_path, provider_name, backup_type, status, created_at, message
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (backup_path, provider_name, backup_type, status, _utc_now(), message),
        )


def list_backup_runs(db_path: str) -> list[dict[str, Any]]:
    init_wealth_db(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT backup_path, provider_name, backup_type, status, created_at, message
            FROM wealth_backup_runs
            ORDER BY id DESC
            LIMIT 20
            """
        ).fetchall()
    return [dict(row) for row in rows]


def get_migration_checklist() -> list[str]:
    return [
        "Crear un backup completo antes de cambiar de equipo.",
        "Verificar que el archivo exista en iCloud Drive, Google Drive, Dropbox o carpeta elegida.",
        "Instalar la app en la nueva Mac/PC.",
        "Usar 'Restaurar desde copia' en la primera apertura.",
        "Validar moneda base, tasas USD/DOP/EUR y patrimonio neto final.",
        "Crear un nuevo backup desde el equipo destino para confirmar que todo funciona.",
    ]
