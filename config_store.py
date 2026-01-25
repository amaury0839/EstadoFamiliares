import base64
import hashlib
import hmac
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from estado_financiero import HISTORY_DIR


CONFIG_DB_NAME = "config.sqlite"


def get_config_db_path(history_dir: Optional[str] = None) -> str:
    target = history_dir or HISTORY_DIR
    os.makedirs(target, exist_ok=True)
    return os.path.join(target, CONFIG_DB_NAME)


def init_config_db(history_dir: Optional[str] = None) -> str:
    db_path = get_config_db_path(history_dir)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                username TEXT PRIMARY KEY,
                password_hash TEXT NOT NULL,
                salt TEXT NOT NULL,
                role TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS app_secrets (
                name TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
    return db_path


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _hash_password(password: str, salt: str) -> str:
    digest = hashlib.sha256(f"{salt}{password}".encode("utf-8")).hexdigest()
    return digest


def _generate_salt() -> str:
    return base64.urlsafe_b64encode(os.urandom(16)).decode("utf-8")


def get_user_count(history_dir: Optional[str] = None) -> int:
    db_path = init_config_db(history_dir)
    with sqlite3.connect(db_path) as conn:
        row = conn.execute("SELECT COUNT(*) FROM users").fetchone()
    return int(row[0]) if row else 0


def list_users(history_dir: Optional[str] = None) -> List[Dict[str, Any]]:
    db_path = init_config_db(history_dir)
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT username, role, created_at FROM users ORDER BY username"
        ).fetchall()
    return [dict(row) for row in rows]


def create_user(
    username: str,
    password: str,
    role: str = "admin",
    history_dir: Optional[str] = None,
) -> tuple[bool, str]:
    username = username.strip()
    if not username:
        return False, "El usuario no puede estar vacío."
    if not password:
        return False, "La clave no puede estar vacía."
    db_path = init_config_db(history_dir)
    salt = _generate_salt()
    password_hash = _hash_password(password, salt)
    created_at = _utc_now()
    try:
        with sqlite3.connect(db_path) as conn:
            conn.execute(
                """
                INSERT INTO users (username, password_hash, salt, role, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (username, password_hash, salt, role, created_at),
            )
        return True, "Usuario creado."
    except sqlite3.IntegrityError:
        return False, "El usuario ya existe."


def verify_user(username: str, password: str, history_dir: Optional[str] = None) -> bool:
    db_path = init_config_db(history_dir)
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT password_hash, salt FROM users WHERE username = ?",
            (username,),
        ).fetchone()
    if not row:
        return False
    expected_hash, salt = row
    candidate = _hash_password(password, salt)
    return hmac.compare_digest(candidate, expected_hash)


def update_user_password(
    username: str,
    new_password: str,
    history_dir: Optional[str] = None,
) -> tuple[bool, str]:
    if not new_password:
        return False, "La nueva clave no puede estar vacía."
    db_path = init_config_db(history_dir)
    salt = _generate_salt()
    password_hash = _hash_password(new_password, salt)
    with sqlite3.connect(db_path) as conn:
        cursor = conn.execute(
            """
            UPDATE users
            SET password_hash = ?, salt = ?
            WHERE username = ?
            """,
            (password_hash, salt, username),
        )
    if cursor.rowcount == 0:
        return False, "No se encontró el usuario."
    return True, "Clave actualizada."


def delete_user(username: str, history_dir: Optional[str] = None) -> tuple[bool, str]:
    db_path = init_config_db(history_dir)
    with sqlite3.connect(db_path) as conn:
        cursor = conn.execute("DELETE FROM users WHERE username = ?", (username,))
    if cursor.rowcount == 0:
        return False, "No se encontró el usuario."
    return True, "Usuario eliminado."


def get_secret(name: str, history_dir: Optional[str] = None) -> Optional[str]:
    db_path = init_config_db(history_dir)
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT value FROM app_secrets WHERE name = ?",
            (name,),
        ).fetchone()
    if not row:
        return None
    return str(row[0])


def set_secret(name: str, value: str, history_dir: Optional[str] = None) -> None:
    db_path = init_config_db(history_dir)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO app_secrets (name, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(name) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
            """,
            (name, value, _utc_now()),
        )


def delete_secret(name: str, history_dir: Optional[str] = None) -> None:
    db_path = init_config_db(history_dir)
    with sqlite3.connect(db_path) as conn:
        conn.execute("DELETE FROM app_secrets WHERE name = ?", (name,))


def list_secrets(history_dir: Optional[str] = None) -> List[str]:
    db_path = init_config_db(history_dir)
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute("SELECT name FROM app_secrets ORDER BY name").fetchall()
    return [row[0] for row in rows]
