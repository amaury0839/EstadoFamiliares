import hashlib
import json
import os
import sqlite3
import tempfile
import time
import urllib.error
import urllib.request
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pandas as pd
import streamlit as st

from estado_financiero import (
    HISTORY_DIR,
    ai_extract_transactions_from_text,
    build_outputs,
    extract_text_from_pdf,
    prepare_history_transactions,
    process_folder,
    refine_descriptions_with_ai,
)
from google_drive_sync import (
    DriveConfig,
    delete_file_in_folder,
    download_file,
    find_file_in_folder,
    get_drive_file_info,
    get_drive_service,
    resolve_folder_id,
    upload_file,
)
from config_store import (
    create_user,
    delete_secret,
    delete_user,
    get_secret,
    get_user_count,
    init_config_db,
    list_secrets,
    list_users,
    set_secret,
    update_user_password,
    verify_user,
)


ALLOWED_EXTENSIONS = {".pdf", ".csv", ".xls", ".xlsx"}
DEFAULT_USERNAME = "aangeles"
DEFAULT_PASSWORD = "123angeles"
UPLOADS_DIR = os.path.join(HISTORY_DIR, "uploads")
EXECUTOR = ThreadPoolExecutor(max_workers=1)


def get_secret_value(name: str, default: str = "") -> str:
    try:
        value = get_secret(name)
        if value is None:
            value = st.secrets.get(name)
    except Exception:
        value = None
    if value is None or value == "":
        return os.getenv(name, default)
    return str(value)


def get_gemini_api_key() -> str:
    return get_secret_value("GEMINI_API_KEY", "")


def get_gemini_model() -> str:
    return get_secret_value("GEMINI_MODEL", "gemini-1.5-flash")


def is_drive_enabled() -> bool:
    return get_secret_value("GOOGLE_DRIVE_SYNC", "0") == "1"


def render_login() -> None:
    init_config_db()
    st.sidebar.header("Acceso")
    st.sidebar.caption("Usa las credenciales por defecto para ingresar.")
    with st.sidebar.form("login_form"):
        username = st.text_input("Usuario")
        password = st.text_input("Clave", type="password")
        submitted = st.form_submit_button("Ingresar")
        if submitted:
            if get_user_count() > 0:
                if verify_user(username, password):
                    st.session_state["authenticated"] = True
                    st.session_state["auth_user"] = username
                    st.sidebar.success("Acceso concedido.")
                else:
                    st.session_state["authenticated"] = False
                    st.sidebar.error("Usuario o clave incorrectos.")
            else:
                if username == DEFAULT_USERNAME and password == DEFAULT_PASSWORD:
                    st.session_state["authenticated"] = True
                    st.session_state["auth_user"] = username
                    st.sidebar.success("Acceso concedido.")
                else:
                    st.session_state["authenticated"] = False
                    st.sidebar.error("Usuario o clave incorrectos.")


def test_gemini_connection(api_key: str, model: str) -> tuple[bool, str]:
    if not api_key:
        return False, "Falta GEMINI_API_KEY."
    model = "-".join(model.strip().split())
    if not model:
        return False, "Falta el modelo Gemini (ej. gemini-1.5-flash)."
    payload = {
        "contents": [
            {
                "role": "user",
                "parts": [{"text": "Responde con la palabra OK."}],
            }
        ],
        "generationConfig": {
            "temperature": 0,
            "maxOutputTokens": 10,
        },
    }
    data = json.dumps(payload).encode("utf-8")
    def list_models(base_url: str) -> list[str]:
        request = urllib.request.Request(
            f"{base_url}?key={api_key}",
            headers={"Content-Type": "application/json"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                body = response.read().decode("utf-8")
        except urllib.error.HTTPError:
            return []
        except urllib.error.URLError:
            return []
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            return []
        models = payload.get("models", [])
        names = [
            entry.get("name", "").removeprefix("models/")
            for entry in models
            if isinstance(entry, dict)
        ]
        return [name for name in names if name]

    v1beta_endpoint = "https://generativelanguage.googleapis.com/v1beta/models"
    v1_endpoint = "https://generativelanguage.googleapis.com/v1/models"
    endpoints = [v1beta_endpoint]
    if model.startswith("gemini-2"):
        endpoints = [v1_endpoint, v1beta_endpoint]
    last_error = ""
    for base_url in endpoints:
        request = urllib.request.Request(
            f"{base_url}/{quote(model, safe='')}:generateContent?key={api_key}",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                body = response.read().decode("utf-8")
                break
        except urllib.error.HTTPError as exc:
            error_body = exc.read().decode("utf-8") if exc.fp else ""
            detail = error_body.strip() or exc.reason
            last_error = f"Error HTTP {exc.code}: {detail}"
            if exc.code != 404:
                return False, last_error
            models = list_models(base_url)
            if models:
                suggestions = ", ".join(models[:6])
                return False, f"{last_error} Modelos disponibles: {suggestions}"
        except urllib.error.URLError as exc:
            return False, f"Error de conexión: {exc.reason}"
    else:
        return False, last_error or "No se pudo conectar con Gemini."
    try:
        parts = json.loads(body)["candidates"][0]["content"]["parts"]
    except (KeyError, IndexError, TypeError, json.JSONDecodeError):
        return False, "Respuesta inesperada de la API."
    text = " ".join(part.get("text", "") for part in parts if isinstance(part, dict)).strip()
    if not text:
        return False, "No se recibió texto en la respuesta."
    return True, f"Respuesta: {text}"


def build_drive_config() -> DriveConfig:
    return DriveConfig(
        folder_id=get_secret_value("GOOGLE_DRIVE_FOLDER_ID") or None,
        folder_name=get_secret_value("GOOGLE_DRIVE_FOLDER_NAME", "EstadoFinanciero"),
        db_name=get_secret_value("GOOGLE_DRIVE_DB_NAME", "EstadoFinanciero.sqlite"),
        shared_drive_id=get_secret_value("GOOGLE_DRIVE_SHARED_DRIVE_ID") or None,
        delegate_subject=get_secret_value("GOOGLE_DRIVE_DELEGATE_SUBJECT") or None,
    )


def sanitize_for_sqlite(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    df = df.copy()
    object_columns = df.select_dtypes(include=["object"]).columns
    for column in object_columns:
        df[column] = df[column].map(
            lambda value: json.dumps(value, ensure_ascii=False)
            if isinstance(value, (list, dict, tuple, set))
            else value
        )
    return df


def create_sqlite_db(
    db_path: str,
    outputs: dict[str, pd.DataFrame],
    metas: list,
    duplicated_docs: list[dict[str, str]],
    logs: list[dict[str, str]],
) -> None:
    document_columns = [
        "path",
        "institution",
        "product",
        "last4",
        "currency",
        "period",
        "statement_date",
        "due_date",
        "holder",
        "doc_type",
        "status",
        "hash",
    ]
    documentos_df = pd.DataFrame([meta.__dict__ for meta in metas])
    if documentos_df.empty:
        documentos_df = pd.DataFrame(columns=document_columns)
    else:
        documentos_df = documentos_df.drop_duplicates(subset=["hash"])
    dup_df = pd.DataFrame(duplicated_docs)
    if dup_df.empty:
        dup_df = pd.DataFrame(columns=["documento", "duplicado_de"])
    log_df = pd.DataFrame(logs)
    if log_df.empty:
        log_df = pd.DataFrame(columns=["archivo", "error"])
    with sqlite3.connect(db_path) as conn:
        sanitize_for_sqlite(outputs["Transacciones"]).to_sql(
            "transacciones", conn, if_exists="replace", index=False
        )
        sanitize_for_sqlite(outputs["PnL_Mensual"]).to_sql(
            "pnl_mensual", conn, if_exists="replace", index=False
        )
        sanitize_for_sqlite(outputs["Cashflow_Mensual"]).to_sql(
            "cashflow_mensual", conn, if_exists="replace", index=False
        )
        sanitize_for_sqlite(outputs["Balance_Mensual"]).to_sql(
            "balance_mensual", conn, if_exists="replace", index=False
        )
        sanitize_for_sqlite(outputs["PendientesRevision"]).to_sql(
            "pendientes_revision", conn, if_exists="replace", index=False
        )
        sanitize_for_sqlite(documentos_df).to_sql(
            "documentos", conn, if_exists="replace", index=False
        )
        sanitize_for_sqlite(dup_df).to_sql(
            "documentos_duplicados", conn, if_exists="replace", index=False
        )
        sanitize_for_sqlite(log_df).to_sql("logs", conn, if_exists="replace", index=False)


def get_drive_service_and_folder(config: DriveConfig) -> tuple[object | None, str | None, str]:
    service, error = get_drive_service(config.delegate_subject)
    if error:
        return None, error, ""
    folder_id, error = resolve_folder_id(service, config)
    if error:
        return None, error, ""
    return service, None, folder_id or ""


def get_local_db_path(drive_enabled: bool, drive_db_name: str) -> str:
    os.makedirs(HISTORY_DIR, exist_ok=True)
    return os.path.join(HISTORY_DIR, drive_db_name)


def parse_drive_timestamp(value: str) -> float:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return 0.0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def sync_drive_db(
    drive_enabled: bool,
    drive_config: DriveConfig,
    local_db_path: str,
    drive_status_placeholder,
    interval_seconds: int = 60,
    force: bool = False,
) -> None:
    if not drive_enabled or not st.session_state.get("drive_ready"):
        return
    now = time.time()
    last_sync = st.session_state.get("drive_last_sync", 0.0)
    if not force and now - last_sync < interval_seconds:
        return
    st.session_state["drive_last_sync"] = now

    service, error, resolved_folder_id = get_drive_service_and_folder(drive_config)
    if error:
        drive_status_placeholder.warning(f"No se pudo conectar a Drive: {error}")
        return

    file_info, info_error = get_drive_file_info(
        service,
        resolved_folder_id,
        drive_config.db_name,
        shared_drive_id=drive_config.shared_drive_id,
    )
    if info_error:
        drive_status_placeholder.warning(info_error)
        return
    if not file_info:
        return

    remote_modified = parse_drive_timestamp(str(file_info.get("modifiedTime", "")))
    local_mtime = os.path.getmtime(local_db_path) if os.path.exists(local_db_path) else 0.0
    last_remote = st.session_state.get("drive_last_remote_modified", 0.0)

    if remote_modified and remote_modified > local_mtime + 1:
        ok, download_error = download_file(
            service,
            file_info["id"],
            local_db_path,
        )
        if ok:
            st.session_state["drive_last_remote_modified"] = remote_modified
            drive_status_placeholder.success("BD sincronizada desde Google Drive.")
        elif download_error:
            drive_status_placeholder.warning(download_error)
        return

    if local_mtime and local_mtime > (remote_modified or 0) + 1:
        last_upload = st.session_state.get("drive_last_uploaded_mtime", 0.0)
        if local_mtime > last_upload + 1:
            ok, upload_error = upload_file(
                service,
                resolved_folder_id,
                drive_config.db_name,
                local_db_path,
                shared_drive_id=drive_config.shared_drive_id,
                delegate_subject=drive_config.delegate_subject,
            )
            if ok:
                st.session_state["drive_last_uploaded_mtime"] = local_mtime
                drive_status_placeholder.success("BD sincronizada hacia Google Drive.")
            elif upload_error:
                drive_status_placeholder.warning(upload_error)

    if remote_modified and remote_modified > last_remote:
        st.session_state["drive_last_remote_modified"] = remote_modified


def table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    query = "SELECT name FROM sqlite_master WHERE type='table' AND name=?"
    return conn.execute(query, (table_name,)).fetchone() is not None


def append_sqlite_history(
    db_path: str,
    transactions: pd.DataFrame,
    metas: list,
    duplicated_docs: list[dict[str, str]],
    logs: list[dict[str, str]],
) -> dict[str, int]:
    history_transactions = prepare_history_transactions(transactions)
    if history_transactions.empty and not metas:
        return {"transacciones": 0, "documentos": 0}

    with sqlite3.connect(db_path) as conn:
        existing_ids: set[str] = set()
        if table_exists(conn, "transacciones"):
            existing_ids = set(pd.read_sql("SELECT id FROM transacciones", conn)["id"])
        new_transactions = history_transactions
        if existing_ids:
            new_transactions = history_transactions[
                ~history_transactions["id"].isin(existing_ids)
            ]

        if not new_transactions.empty:
            new_transactions.to_sql(
                "transacciones",
                conn,
                if_exists="append" if existing_ids else "replace",
                index=False,
            )

        documentos_df = pd.DataFrame([meta.__dict__ for meta in metas])
        if not documentos_df.empty:
            if table_exists(conn, "documentos"):
                existing_docs = pd.read_sql("SELECT * FROM documentos", conn)
                documentos_df = pd.concat([existing_docs, documentos_df], ignore_index=True)
                documentos_df = documentos_df.drop_duplicates(subset=["hash", "path"])
            documentos_df.to_sql("documentos", conn, if_exists="replace", index=False)

        if duplicated_docs:
            dup_df = pd.DataFrame(duplicated_docs)
            dup_df.to_sql("documentos_duplicados", conn, if_exists="append", index=False)

        if logs:
            log_df = pd.DataFrame(logs)
            log_df.to_sql("logs", conn, if_exists="append", index=False)

    return {
        "transacciones": int(new_transactions.shape[0]) if not new_transactions.empty else 0,
        "documentos": int(documentos_df.shape[0]) if not documentos_df.empty else 0,
    }


def load_transactions_db(db_path: str) -> pd.DataFrame:
    if not os.path.exists(db_path):
        return pd.DataFrame()
    with sqlite3.connect(db_path) as conn:
        if not table_exists(conn, "transacciones"):
            return pd.DataFrame()
        return pd.read_sql("SELECT * FROM transacciones", conn)


def reset_local_db(db_path: str) -> tuple[bool, str]:
    if not os.path.exists(db_path):
        return False, "La BD local no existe."
    try:
        os.remove(db_path)
    except OSError as exc:
        return False, f"No se pudo eliminar la BD local: {exc}"
    return True, "BD local eliminada."


def reprocess_transactions_with_ai(
    db_path: str,
    gemini_api_key: str,
    gemini_model: str,
    use_ai_ocr: bool,
    ocr_mode: str,
    drive_enabled: bool,
    drive_config: DriveConfig,
) -> tuple[int, int, list[dict[str, str]]]:
    if not os.path.exists(db_path):
        return 0, 0, [{"archivo": db_path, "error": "No se encontró la BD local."}]
    transactions = load_transactions_db(db_path)
    if transactions.empty or "documento" not in transactions.columns:
        return 0, 0, [{"archivo": db_path, "error": "No hay transacciones para reprocesar."}]

    updated_rows = 0
    processed_docs = 0
    logs: list[dict[str, str]] = []
    unique_docs = [doc for doc in transactions["documento"].dropna().unique() if doc]
    for doc_path in unique_docs:
        if not str(doc_path).lower().endswith(".pdf"):
            continue
        resolved_path = str(doc_path)
        if not os.path.exists(resolved_path):
            if drive_enabled:
                resolved_path, drive_error = download_document_from_drive(
                    resolved_path,
                    drive_config,
                )
                if drive_error:
                    logs.append({"archivo": doc_path, "error": drive_error})
                    continue
            else:
                logs.append({"archivo": doc_path, "error": "Documento no encontrado en disco."})
                continue
        text = extract_text_from_pdf(
            resolved_path,
            gemini_api_key=gemini_api_key or None,
            gemini_model=gemini_model,
            use_ai_ocr=use_ai_ocr and bool(gemini_api_key),
            ocr_mode=ocr_mode,
        )
        if not text:
            logs.append({"archivo": doc_path, "error": "No se pudo extraer texto del PDF."})
            continue
        ai_transactions = ai_extract_transactions_from_text(
            text,
            provider="gemini",
            openai_api_key=None,
            openai_model="gpt-4o-mini",
            gemini_api_key=gemini_api_key or None,
            gemini_model=gemini_model,
        )
        if not ai_transactions:
            logs.append({"archivo": doc_path, "error": "IA no detectó transacciones."})
            continue
        doc_mask = transactions["documento"] == doc_path
        doc_df = transactions.loc[doc_mask].copy()
        doc_df, refine_logs = refine_descriptions_with_ai(
            doc_df,
            ai_transactions,
            source_path=str(doc_path),
        )
        for entry in refine_logs:
            logs.append(entry)
        for column in doc_df.columns:
            if column not in transactions.columns:
                transactions[column] = ""
        transactions.loc[doc_mask, doc_df.columns] = doc_df.values
        if "descripcion_original" in doc_df.columns:
            updated_rows += int((doc_df["descripcion_original"].astype(str) != "").sum())
        processed_docs += 1

    if processed_docs:
        with sqlite3.connect(db_path) as conn:
            sanitize_for_sqlite(transactions).to_sql(
                "transacciones",
                conn,
                if_exists="replace",
                index=False,
            )
    return updated_rows, processed_docs, logs


def hash_uploaded_file(file) -> str:
    return hashlib.sha256(file.getbuffer().tobytes()).hexdigest()


def build_monthly_summary(transactions: pd.DataFrame) -> pd.DataFrame:
    if transactions.empty:
        return pd.DataFrame()
    df = transactions.copy()
    df["fecha"] = pd.to_datetime(df["fecha"], errors="coerce")
    df = df.dropna(subset=["fecha"])
    if df.empty:
        return pd.DataFrame()
    df["mes"] = df["fecha"].dt.to_period("M").astype(str)
    df["monto_base"] = pd.to_numeric(df.get("monto_base", df.get("monto", 0)), errors="coerce").fillna(0.0)
    ingresos = df[df["monto_base"] > 0].groupby("mes")["monto_base"].sum()
    egresos = df[df["monto_base"] < 0].groupby("mes")["monto_base"].sum()
    resumen = pd.DataFrame({
        "mes": sorted(df["mes"].unique()),
    })
    resumen["ingresos"] = resumen["mes"].map(ingresos).fillna(0.0)
    resumen["egresos"] = resumen["mes"].map(egresos).fillna(0.0)
    resumen["neto"] = resumen["ingresos"] + resumen["egresos"]
    return resumen




def ensure_upload_dir(base_dir: str = UPLOADS_DIR) -> str:
    os.makedirs(base_dir, exist_ok=True)
    return base_dir


def persist_uploaded_files(
    uploaded_files: list,
    job_dir: Path,
) -> list[Path]:
    job_dir.mkdir(parents=True, exist_ok=True)
    seen_names: set[str] = set()
    saved_paths: list[Path] = []
    for file in uploaded_files:
        original = Path(file.name)
        suffix = original.suffix.lower()
        if suffix not in ALLOWED_EXTENSIONS:
            continue
        candidate = original.name
        index = 1
        while candidate in seen_names:
            candidate = f"{original.stem}_{index}{original.suffix}"
            index += 1
        seen_names.add(candidate)
        dest = job_dir / candidate
        dest.write_bytes(file.getbuffer())
        saved_paths.append(dest)
    return saved_paths


def hash_uploaded_file(file) -> str:
    return hashlib.sha256(file.getbuffer().tobytes()).hexdigest()


def download_document_from_drive(
    document_path: str,
    drive_config: DriveConfig,
) -> tuple[str, str | None]:
    if not drive_config.folder_id:
        return document_path, "Drive no está configurado para recuperar el PDF."
    service, error = get_drive_service(drive_config.delegate_subject)
    if error:
        return document_path, f"No se pudo conectar a Drive: {error}"
    filename = Path(document_path).name
    file_id = find_file_in_folder(
        service,
        drive_config.folder_id,
        filename,
        shared_drive_id=drive_config.shared_drive_id,
    )
    if not file_id:
        return document_path, "PDF no encontrado en el shared drive."
    cache_dir = Path(ensure_upload_dir()) / "drive_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached_path = cache_dir / filename
    ok, download_error = download_file(service, file_id, str(cached_path))
    if not ok:
        return document_path, download_error or "No se pudo descargar el PDF desde Drive."
    return str(cached_path), None


def cleanup_processed_uploads(job_dir: Path) -> None:
    for path in job_dir.iterdir():
        if path.is_file() and path.suffix.lower() in ALLOWED_EXTENSIONS:
            try:
                path.unlink()
            except OSError:
                continue


def run_processing_job(
    job_dir: Path,
    output_name: str,
    gemini_api_key: str,
    gemini_model: str,
    use_ai: bool,
    use_ai_ocr: bool,
    ocr_mode: str,
    use_ai_validation: bool,
    use_ai_extraction: bool,
    use_ai_postprocess: bool,
    local_db_path: str,
) -> dict[str, Any]:
    output_path = job_dir / output_name
    transactions, metas, duplicated_docs, logs = process_folder(
        str(job_dir),
        str(output_path),
        use_ai=use_ai,
        ai_provider="gemini",
        gemini_api_key=gemini_api_key or None,
        gemini_model=gemini_model,
        use_ai_ocr=use_ai_ocr and bool(gemini_api_key),
        ocr_mode=ocr_mode,
        use_ai_validation=use_ai_validation,
        use_ai_extraction=use_ai_extraction,
        use_ai_postprocess=use_ai_postprocess,
    )
    outputs = build_outputs(transactions, metas)
    if local_db_path:
        create_sqlite_db(local_db_path, outputs, metas, duplicated_docs, logs)
    summary_path = output_path.with_name(f"{output_path.stem}_Resumen.txt")
    cleanup_processed_uploads(job_dir)
    return {
        "output_path": str(output_path),
        "summary_path": str(summary_path),
        "transactions_count": int(transactions.shape[0]) if not transactions.empty else 0,
        "documents_count": len(metas),
    }


def ingest_uploaded_files(
    uploaded_files: list,
    db_path: str,
    gemini_api_key: str,
    gemini_model: str,
    use_ai: bool,
    use_ai_ocr: bool,
    ocr_mode: str,
    use_ai_validation: bool,
    use_ai_extraction: bool,
    use_ai_postprocess: bool,
    drive_enabled: bool,
    drive_config: DriveConfig,
    drive_status_placeholder,
) -> tuple[int, int]:
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        for file in uploaded_files:
            dest = tmp_path / file.name
            dest.write_bytes(file.getbuffer())

        output_path = tmp_path / "EstadoFinanciero.xlsx"
        transactions, metas, duplicated_docs, logs = process_folder(
            str(tmp_path),
            str(output_path),
            use_ai=use_ai,
            ai_provider="gemini",
            gemini_api_key=gemini_api_key or None,
            gemini_model=gemini_model,
            use_ai_ocr=use_ai_ocr and bool(gemini_api_key),
            ocr_mode=ocr_mode,
            use_ai_validation=use_ai_validation,
            use_ai_extraction=use_ai_extraction,
            use_ai_postprocess=use_ai_postprocess,
        )

        counts = append_sqlite_history(
            db_path,
            transactions,
            metas,
            duplicated_docs,
            logs,
        )

        if drive_enabled and os.path.exists(db_path) and st.session_state.get("drive_ready"):
            service, error, resolved_folder_id = get_drive_service_and_folder(drive_config)
            if error:
                drive_status_placeholder.warning(f"No se pudo conectar a Drive: {error}")
            else:
                ok, upload_error = upload_file(
                    service,
                    resolved_folder_id,
                    drive_config.db_name,
                    db_path,
                    shared_drive_id=drive_config.shared_drive_id,
                    delegate_subject=drive_config.delegate_subject,
                )
                if ok:
                    drive_status_placeholder.success("BD actualizada en Google Drive.")
                elif upload_error:
                    drive_status_placeholder.warning(upload_error)

    return counts["transacciones"], counts["documentos"]


def apply_theme() -> None:
    st.markdown(
        """
        <style>
            :root {
                --brand-900: #0f172a;
                --brand-700: #1e293b;
                --brand-600: #2563eb;
                --brand-500: #3b82f6;
                --brand-100: #e0ecff;
                --accent-500: #06b6d4;
                --success-500: #10b981;
                --warning-500: #f59e0b;
                --danger-500: #ef4444;
                --surface: #ffffff;
                --surface-2: #f8fafc;
                --surface-3: #eef2ff;
            }

            html, body, [class*="css"] {
                font-family: "Inter", "Segoe UI", system-ui, sans-serif;
            }

            .stApp {
                background: linear-gradient(180deg, #f8fafc 0%, #ffffff 60%);
            }

            .hero {
                padding: 2.5rem 2.5rem 2rem;
                border-radius: 24px;
                background: radial-gradient(circle at top left, #dbeafe, transparent 55%),
                            linear-gradient(120deg, #0f172a, #1d4ed8);
                color: #ffffff;
                box-shadow: 0 20px 45px rgba(15, 23, 42, 0.25);
                margin-bottom: 2rem;
            }

            .hero h1 {
                font-size: 2.4rem;
                font-weight: 700;
                margin-bottom: 0.6rem;
            }

            .hero p {
                font-size: 1.05rem;
                margin-bottom: 1.2rem;
                opacity: 0.9;
            }

            .pill {
                display: inline-flex;
                align-items: center;
                gap: 0.4rem;
                padding: 0.3rem 0.9rem;
                border-radius: 999px;
                font-size: 0.85rem;
                background: rgba(255, 255, 255, 0.2);
                color: #e2e8f0;
            }

            .panel {
                background: var(--surface);
                border-radius: 18px;
                padding: 1.5rem;
                border: 1px solid #e2e8f0;
                box-shadow: 0 10px 30px rgba(15, 23, 42, 0.06);
            }

            .panel-title {
                font-size: 1.1rem;
                font-weight: 600;
                color: var(--brand-900);
                margin-bottom: 0.4rem;
            }

            .step-card {
                background: var(--surface-2);
                border-radius: 16px;
                padding: 1.1rem;
                border: 1px solid #e2e8f0;
                min-height: 140px;
            }

            .step-badge {
                display: inline-flex;
                align-items: center;
                justify-content: center;
                width: 32px;
                height: 32px;
                border-radius: 10px;
                background: var(--brand-500);
                color: #fff;
                font-weight: 600;
                margin-bottom: 0.6rem;
            }

            .highlight {
                background: var(--surface-3);
                border-radius: 16px;
                padding: 1rem 1.4rem;
                border: 1px solid #dbeafe;
                color: var(--brand-700);
            }

            .sidebar-card {
                background: #0f172a;
                border-radius: 16px;
                padding: 1rem;
                color: #e2e8f0;
            }

            .sidebar-card strong {
                color: #fff;
            }

            .status-pill {
                display: inline-flex;
                align-items: center;
                gap: 0.4rem;
                font-size: 0.85rem;
                padding: 0.3rem 0.7rem;
                border-radius: 999px;
                background: rgba(255, 255, 255, 0.12);
                margin-top: 0.4rem;
            }
        </style>
        """,
        unsafe_allow_html=True,
    )

@st.dialog("Conexiones externas")
def render_connections_dialog() -> None:
    st.subheader("OCR con Gemini")
    st.caption("Las credenciales se leen desde los secrets del entorno.")
    st.code("GEMINI_API_KEY", language="text")
    st.code(f"Modelo: {get_gemini_model()}", language="text")
    if st.button("Probar conexión con Gemini", key="test_gemini_connection"):
        with st.spinner("Probando conexión..."):
            ok, message = test_gemini_connection(
                get_gemini_api_key(),
                get_gemini_model(),
            )
        if ok:
            st.success(f"Conexión exitosa. {message}")
        else:
            st.error(message)
    st.divider()
    st.subheader("Google Drive")
    st.caption("La configuración se lee desde los secrets del entorno.")
    st.code("GOOGLE_DRIVE_FOLDER_ID", language="text")
    st.code("GOOGLE_DRIVE_SHARED_DRIVE_ID", language="text")
    st.code("GOOGLE_DRIVE_DELEGATE_SUBJECT", language="text")
    st.code("GOOGLE_DRIVE_DB_NAME", language="text")
    st.code("GOOGLE_DRIVE_SYNC", language="text")
    if st.button("Probar conexión con Google Drive", key="test_drive_connection"):
        with st.spinner("Probando conexión..."):
            service, error, _folder_id = get_drive_service_and_folder(build_drive_config())
        if error:
            st.error(error)
        elif service:
            st.success("Conexión exitosa con Google Drive.")
        else:
            st.error("No se pudo inicializar la conexión con Google Drive.")


st.set_page_config(
    page_title="App de control financiero - Finanzas Angeles Delgado",
    page_icon="📊",
    layout="wide",
)

apply_theme()

if "authenticated" not in st.session_state:
    st.session_state["authenticated"] = False
if "processed_hashes" not in st.session_state:
    st.session_state["processed_hashes"] = set()

if not st.session_state["authenticated"]:
    render_login()
    st.markdown(
        """
        <div class="hero">
            <span class="pill">Panel financiero familiar</span>
            <h1>Finanzas claras, decisiones rápidas.</h1>
            <p>Inicia sesión para cargar documentos, consolidar resultados y descargar reportes listos para compartir.</p>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.info("Inicia sesión para cargar tus documentos y generar el estado financiero.")
    st.stop()

st.markdown(
    """
    <div class="hero">
        <span class="pill">Plataforma financiera</span>
        <h1>Control financiero familiar con diseño moderno.</h1>
        <p>Centraliza documentos, detecta duplicados y construye reportes ejecutivos con IA y flujos automáticos.</p>
        <span class="pill">Reportes • OCR • Drive</span>
    </div>
    """,
    unsafe_allow_html=True,
)

with st.sidebar:
    st.header("Conexiones")
    if st.button("Agregar conexiones"):
        render_connections_dialog()
    st.caption("Configura Gemini y Google Drive desde el pop up.")
    st.divider()
    st.markdown(
        """
        <div class="sidebar-card">
            <strong>Estado actual</strong>
            <div class="status-pill">🧠 Gemini: {gemini_status}</div>
            <div class="status-pill">☁️ Drive: {drive_status}</div>
        </div>
        """.format(
            gemini_status=(
                "Configurado" if get_gemini_api_key() else "Sin configurar"
            ),
            drive_status=(
                "Sincronizando" if is_drive_enabled() else "Sin sincronización"
            ),
        ),
        unsafe_allow_html=True,
    )
    drive_config = build_drive_config()
    drive_status_placeholder = st.empty()

gemini_api_key = get_gemini_api_key()
gemini_model = get_gemini_model()
drive_enabled = is_drive_enabled()
resolved_drive_folder_id = st.session_state.get("resolved_drive_folder_id", "")

drive_config = DriveConfig(
    folder_id=resolved_drive_folder_id or drive_config.folder_id,
    folder_name=drive_config.folder_name,
    db_name=drive_config.db_name,
    shared_drive_id=drive_config.shared_drive_id,
    delegate_subject=drive_config.delegate_subject,
)
local_db_path = get_local_db_path(drive_enabled, drive_config.db_name)

if drive_enabled and "drive_db_ready" not in st.session_state:
    with st.spinner("Conectando con Google Drive..."):
        service, error, resolved_folder_id = get_drive_service_and_folder(drive_config)
        if error:
            drive_status_placeholder.warning(error)
        else:
            if resolved_folder_id:
                st.session_state["resolved_drive_folder_id"] = resolved_folder_id
                drive_config = DriveConfig(
                    folder_id=resolved_folder_id,
                    folder_name=drive_config.folder_name,
                    db_name=drive_config.db_name,
                    shared_drive_id=drive_config.shared_drive_id,
                    delegate_subject=drive_config.delegate_subject,
                )
            st.session_state["drive_ready"] = True
            file_id = find_file_in_folder(
                service,
                drive_config.folder_id or "",
                drive_config.db_name,
                shared_drive_id=drive_config.shared_drive_id,
            )
            if file_id:
                ok, download_error = download_file(service, file_id, local_db_path)
                if ok:
                    drive_status_placeholder.success("BD descargada desde Google Drive.")
                else:
                    drive_status_placeholder.warning(download_error or "No se pudo descargar la BD.")
            else:
                drive_status_placeholder.info("No hay BD en Drive. Se creará una nueva.")
            st.session_state["drive_db_ready"] = True
elif not drive_enabled:
    st.session_state.pop("drive_db_ready", None)
    st.session_state.pop("resolved_drive_folder_id", None)

sync_drive_db(
    drive_enabled=drive_enabled,
    drive_config=drive_config,
    local_db_path=local_db_path,
    drive_status_placeholder=drive_status_placeholder,
)

tab_carga, tab_transacciones, tab_estado, tab_config = st.tabs(
    ["Carga", "Transacciones", "Estado mensual", "Configuración"]
)

with tab_carga:
    st.markdown("## Flujo de trabajo inteligente")
    flow_col1, flow_col2, flow_col3 = st.columns(3)
    with flow_col1:
        st.markdown(
            """
            <div class="step-card">
                <div class="step-badge">1</div>
                <div class="panel-title">Carga inteligente</div>
                <p>Sube PDFs, CSV o XLSX y validamos duplicados en segundos.</p>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with flow_col2:
        st.markdown(
            """
            <div class="step-card">
                <div class="step-badge">2</div>
                <div class="panel-title">Procesamiento automático</div>
                <p>Clasificamos transacciones y generamos salidas listas para análisis.</p>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with flow_col3:
        st.markdown(
            """
            <div class="step-card">
                <div class="step-badge">3</div>
                <div class="panel-title">Reporte ejecutivo</div>
                <p>Descarga Excel, resumen ejecutivo y base consolidada para Drive.</p>
            </div>
            """,
            unsafe_allow_html=True,
        )

    st.markdown(
        """
        <div class="highlight">
            <strong>Arquitectura de diseño:</strong> bloques jerárquicos, tarjetas informativas y una
            narrativa paso a paso para guiar al usuario desde la carga hasta la descarga.
        </div>
        """,
        unsafe_allow_html=True,
    )

    st.markdown("## Opciones de IA")
    st.caption("Define cómo se ejecuta el OCR y la validación con IA.")
    use_ai = st.toggle("Usar IA para categorizar transacciones", value=True)
    ai_col1, ai_col2, ai_col3, ai_col4, ai_col5 = st.columns(5)
    with ai_col1:
        use_ai_ocr = st.toggle("Usar OCR con IA", value=True)
    with ai_col2:
        ocr_mode_label = st.selectbox(
            "Modo OCR IA",
            options=["Auto (solo si falta texto)", "Forzar OCR IA"],
            index=0,
        )
    with ai_col3:
        use_ai_validation = st.toggle("Validar transacciones con IA", value=True)
    with ai_col4:
        use_ai_extraction = st.toggle(
            "Extraer transacciones con IA",
            value=True,
        )
    with ai_col5:
        use_ai_postprocess = st.toggle(
            "Reprocesar descripciones con IA",
            value=True,
        )

    ai_ready = bool(gemini_api_key)
    if (use_ai_ocr or use_ai_validation or use_ai_extraction or use_ai_postprocess) and not ai_ready:
        st.warning("Configura GEMINI_API_KEY para habilitar los procesos de IA.")
    use_ai_validation = use_ai_validation and ai_ready
    use_ai_extraction = use_ai_extraction and ai_ready
    use_ai_postprocess = use_ai_postprocess and ai_ready

    st.markdown("## Centro de carga")
    upload_col, config_col = st.columns([2, 1])
    with upload_col:
        st.markdown('<div class="panel">', unsafe_allow_html=True)
        st.markdown("<div class=\"panel-title\">Sube tus documentos</div>", unsafe_allow_html=True)
        st.caption("Asegúrate de incluir extractos bancarios y reportes de tarjetas.")
        uploaded_files = st.file_uploader(
            "Documentos PDF/CSV/XLSX",
            type=["pdf", "csv", "xls", "xlsx"],
            accept_multiple_files=True,
        )
        st.markdown("</div>", unsafe_allow_html=True)

    with config_col:
        st.markdown('<div class="panel">', unsafe_allow_html=True)
        st.markdown("<div class=\"panel-title\">Configuración de salida</div>", unsafe_allow_html=True)
        output_name = st.text_input(
            "Nombre del archivo de salida",
            value="EstadoFinanciero.xlsx",
        )
        st.caption("Usa un nombre descriptivo para compartirlo fácilmente.")
        st.markdown("</div>", unsafe_allow_html=True)

    if uploaded_files:
        st.markdown("### Archivos listos para procesar")
        st.caption("Revisa los documentos antes de lanzar el procesamiento.")
        st.markdown('<div class="panel">', unsafe_allow_html=True)
        for file in uploaded_files:
            st.write(f"✅ {file.name}")
        st.markdown("</div>", unsafe_allow_html=True)

    st.markdown("## Generación del estado financiero")
    st.caption("Inicia el procesamiento cuando la lista de archivos esté completa.")

    processing_future: Future | None = st.session_state.get("processing_future")
    processing_result = st.session_state.get("processing_result")
    processing_error = st.session_state.get("processing_error")

    if processing_future and processing_future.done() and not processing_result and not processing_error:
        try:
            processing_result = processing_future.result()
            st.session_state["processing_result"] = processing_result
            processing_hashes = st.session_state.pop("processing_hashes", set())
            if processing_hashes:
                processed_hashes = st.session_state.get("processed_hashes", set())
                st.session_state["processed_hashes"] = processed_hashes.union(processing_hashes)
        except Exception as exc:
            st.session_state["processing_error"] = str(exc)
        finally:
            st.session_state.pop("processing_future", None)

    if st.button("Procesar en segundo plano", type="primary"):
        if not uploaded_files:
            st.warning("Sube al menos un documento para continuar.")
        elif processing_future and not processing_future.done():
            st.warning("Ya hay un procesamiento en curso.")
        else:
            processed_hashes = st.session_state.get("processed_hashes", set())
            hash_groups: dict[str, list] = {}
            for file in uploaded_files:
                digest = hash_uploaded_file(file)
                hash_groups.setdefault(digest, []).append(file)
            duplicate_names = [
                file.name for files in hash_groups.values() if len(files) > 1 for file in files
            ]
            if duplicate_names:
                st.warning(
                    "Se detectaron archivos duplicados y se ignorarán copias repetidas: "
                    + ", ".join(sorted(set(duplicate_names)))
                )
            new_hashes = [digest for digest in hash_groups if digest not in processed_hashes]
            new_files = [hash_groups[digest][0] for digest in new_hashes]
            if not new_files:
                st.info("Todos los archivos ya fueron procesados previamente.")
                st.stop()
            sanitized_name = output_name.strip() or "EstadoFinanciero.xlsx"
            if not sanitized_name.lower().endswith(".xlsx"):
                sanitized_name = f"{sanitized_name}.xlsx"
            job_root = Path(ensure_upload_dir())
            job_dir = job_root / datetime.utcnow().strftime("%Y%m%d_%H%M%S")
            saved_paths = persist_uploaded_files(new_files, job_dir)
            if not saved_paths:
                st.warning("No se encontraron archivos válidos para procesar.")
            else:
                future = EXECUTOR.submit(
                    run_processing_job,
                    job_dir,
                    sanitized_name,
                    gemini_api_key,
                    gemini_model,
                    use_ai,
                    use_ai_ocr,
                    "force" if "Forzar" in ocr_mode_label else "auto",
                    use_ai_validation,
                    use_ai_extraction,
                    use_ai_postprocess,
                    local_db_path,
                )
                st.session_state["processing_future"] = future
                st.session_state["processing_hashes"] = set(new_hashes)
                st.session_state.pop("processing_result", None)
                st.session_state.pop("processing_error", None)
                st.session_state.pop("drive_upload_done", None)
                st.info(
                    f"Procesamiento en segundo plano iniciado. Archivos: {len(saved_paths)}."
                )

    processing_future = st.session_state.get("processing_future")
    processing_result = st.session_state.get("processing_result")
    processing_error = st.session_state.get("processing_error")

    if processing_future and not processing_future.done():
        st.info("Procesamiento en curso. Puedes navegar a otras secciones mientras termina.")

    if processing_error:
        st.error(f"No se pudo generar el archivo: {processing_error}")

    if processing_result:
        output_path = Path(processing_result["output_path"])
        summary_path = Path(processing_result["summary_path"])
        st.success(
            "Estado financiero generado en segundo plano. "
            f"Transacciones: {processing_result['transactions_count']} · "
            f"Documentos: {processing_result['documents_count']}."
        )
        if drive_enabled and st.session_state.get("drive_ready"):
            upload_flag = st.session_state.get("drive_upload_done")
            if not upload_flag and os.path.exists(local_db_path):
                service, error, resolved_folder_id = get_drive_service_and_folder(drive_config)
                if error:
                    st.warning(f"No se pudo conectar a Drive: {error}")
                else:
                    ok, upload_error = upload_file(
                        service,
                        resolved_folder_id,
                        drive_config.db_name,
                        local_db_path,
                        shared_drive_id=drive_config.shared_drive_id,
                        delegate_subject=drive_config.delegate_subject,
                    )
                    if ok:
                        st.session_state["drive_upload_done"] = True
                        st.success("BD guardada en Google Drive.")
                    elif upload_error:
                        st.warning(upload_error)

        if output_path.exists():
            st.download_button(
                "Descargar Excel",
                data=output_path.read_bytes(),
                file_name=output_path.name,
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        if summary_path.exists():
            st.download_button(
                "Descargar resumen",
                data=summary_path.read_text(encoding="utf-8"),
                file_name=summary_path.name,
                mime="text/plain",
            )
        if drive_enabled and os.path.exists(local_db_path):
            st.download_button(
                "Descargar BD (SQLite)",
                data=Path(local_db_path).read_bytes(),
                file_name=drive_config.db_name,
                mime="application/octet-stream",
            )

    st.caption(
        "Consejo: incluye PDFs y tablas exportadas del banco para mayor precisión y categorización."
    )

with tab_transacciones:
    st.markdown("## Pantalla de transacciones")
    st.caption("Consulta la base consolidada de movimientos cargados.")
    with st.expander("Reprocesar transacciones con IA"):
        st.caption(
            "Relee los PDFs ya cargados y mejora las descripciones con IA antes de guardar en la BD. "
            "Si Drive está activo, intentará recuperar PDFs desde el shared drive."
        )
        reprocess_col1, reprocess_col2 = st.columns(2)
        with reprocess_col1:
            reprocess_use_ai_ocr = st.toggle("Usar OCR con IA", value=True, key="reprocess_ocr")
        with reprocess_col2:
            reprocess_ocr_mode_label = st.selectbox(
                "Modo OCR IA",
                options=["Auto (solo si falta texto)", "Forzar OCR IA"],
                index=0,
                key="reprocess_ocr_mode",
            )
        if st.button("Reprocesar transacciones con IA", type="primary"):
            if not gemini_api_key:
                st.warning("Configura GEMINI_API_KEY antes de reprocesar.")
            else:
                with st.spinner("Reprocesando transacciones con IA..."):
                    updated_rows, processed_docs, reprocess_logs = reprocess_transactions_with_ai(
                        local_db_path,
                        gemini_api_key,
                        gemini_model,
                        reprocess_use_ai_ocr,
                        "force" if "Forzar" in reprocess_ocr_mode_label else "auto",
                        drive_enabled,
                        drive_config,
                    )
                if processed_docs == 0:
                    st.info("No se reprocesaron documentos. Revisa que existan PDFs locales.")
                else:
                    st.success(
                        f"Reprocesamiento completado. Docs: {processed_docs} · "
                        f"Filas ajustadas: {updated_rows}."
                    )
                if reprocess_logs:
                    st.caption("Eventos recientes:")
                    st.dataframe(pd.DataFrame(reprocess_logs[:10]), use_container_width=True)
    transactions_db = load_transactions_db(local_db_path)
    if transactions_db.empty:
        st.info("Todavía no hay transacciones cargadas en la BD.")
    else:
        with st.container():
            st.markdown('<div class="panel">', unsafe_allow_html=True)
            st.markdown(
                "<div class=\"panel-title\">Filtros rápidos</div>",
                unsafe_allow_html=True,
            )
            search_term = st.text_input("Buscar descripción o cuenta", value="")
            date_range = st.date_input(
                "Rango de fechas",
                value=None,
            )
            st.markdown("</div>", unsafe_allow_html=True)

        filtered = transactions_db.copy()
        if search_term:
            search_lower = search_term.lower()
            filtered = filtered[
                filtered["descripcion"].astype(str).str.lower().str.contains(search_lower)
                | filtered["cuenta"].astype(str).str.lower().str.contains(search_lower)
            ]
        if date_range:
            if isinstance(date_range, tuple) and len(date_range) == 2:
                start_date, end_date = date_range
                if start_date and end_date:
                    filtered = filtered[
                        (pd.to_datetime(filtered["fecha"]) >= pd.to_datetime(start_date))
                        & (pd.to_datetime(filtered["fecha"]) <= pd.to_datetime(end_date))
                    ]
        total = filtered["monto_base"].sum() if "monto_base" in filtered.columns else 0
        st.metric("Total filtrado", f"{total:,.2f}")
        st.dataframe(filtered, use_container_width=True)

with tab_estado:
    st.markdown("## Estado financiero mensual")
    st.caption("Explora el resumen del flujo financiero por mes.")
    transactions_db = load_transactions_db(local_db_path)
    if transactions_db.empty:
        st.info("Todavía no hay transacciones cargadas en la BD.")
    else:
        monthly_summary = build_monthly_summary(transactions_db)
        if monthly_summary.empty:
            st.info("No hay fechas válidas para construir el resumen mensual.")
        else:
            month_options = monthly_summary["mes"].tolist()
            selected_month = st.selectbox(
                "Selecciona un mes",
                options=month_options,
                index=len(month_options) - 1,
            )
            month_row = monthly_summary[monthly_summary["mes"] == selected_month].iloc[0]
            metric_col1, metric_col2, metric_col3 = st.columns(3)
            metric_col1.metric("Ingresos", f"{month_row['ingresos']:,.2f}")
            metric_col2.metric("Egresos", f"{month_row['egresos']:,.2f}")
            metric_col3.metric("Neto", f"{month_row['neto']:,.2f}")

            st.markdown("### Resumen mensual")
            st.dataframe(monthly_summary, use_container_width=True)

            month_data = transactions_db.copy()
            month_data["fecha"] = pd.to_datetime(month_data["fecha"], errors="coerce")
            month_data = month_data.dropna(subset=["fecha"])
            month_data["mes"] = month_data["fecha"].dt.to_period("M").astype(str)
            month_data = month_data[month_data["mes"] == selected_month]
            month_data["monto_base"] = pd.to_numeric(
                month_data.get("monto_base", month_data.get("monto", 0)),
                errors="coerce",
            ).fillna(0.0)
            if month_data.empty:
                st.info("No hay movimientos para este mes.")
            else:
                by_category = (
                    month_data.groupby("categoria", dropna=False)["monto_base"]
                    .sum()
                    .sort_values()
                    .reset_index()
                )
                st.markdown("### Categorías del mes")
                st.bar_chart(by_category.set_index("categoria"))

with tab_config:
    st.markdown("## Configuración")
    st.caption("Gestiona usuarios, secrets y sincronización bajo demanda.")
    tab_users, tab_secrets, tab_sync, tab_ai = st.tabs(
        ["Usuarios", "Secrets", "Sincronización", "Diagnóstico IA"]
    )

    with tab_users:
        st.subheader("Usuarios")
        usuarios = list_users()
        if usuarios:
            st.dataframe(pd.DataFrame(usuarios), use_container_width=True)
        else:
            st.info("No hay usuarios creados. Usa el login por defecto y crea uno nuevo.")

        with st.form("crear_usuario_ui"):
            nuevo_usuario = st.text_input("Nuevo usuario", key="nuevo_usuario_ui")
            nueva_clave = st.text_input("Clave", type="password", key="nueva_clave_ui")
            nuevo_rol = st.selectbox(
                "Rol",
                options=["admin", "lectura"],
                index=0,
                key="rol_usuario_ui",
            )
            crear = st.form_submit_button("Crear usuario")
            if crear:
                ok, message = create_user(nuevo_usuario, nueva_clave, role=nuevo_rol)
                if ok:
                    st.success(message)
                else:
                    st.error(message)

        if usuarios:
            with st.expander("Actualizar clave"):
                usuario_reset = st.selectbox(
                    "Usuario",
                    options=[user["username"] for user in usuarios],
                    key="usuario_reset_ui",
                )
                nueva_password = st.text_input(
                    "Nueva clave",
                    type="password",
                    key="nueva_password_ui",
                )
                if st.button("Actualizar clave", key="actualizar_clave_ui"):
                    ok, message = update_user_password(usuario_reset, nueva_password)
                    if ok:
                        st.success(message)
                    else:
                        st.error(message)

            with st.expander("Eliminar usuario"):
                usuario_delete = st.selectbox(
                    "Usuario a eliminar",
                    options=[user["username"] for user in usuarios],
                    key="usuario_delete_ui",
                )
                confirmar = st.checkbox(
                    "Confirmo la eliminación de este usuario.",
                    key="confirmar_delete_ui",
                )
                if st.button("Eliminar usuario", disabled=not confirmar, key="delete_user_ui"):
                    ok, message = delete_user(usuario_delete)
                    if ok:
                        st.success(message)
                    else:
                        st.error(message)

    with tab_secrets:
        st.subheader("Secrets de la aplicación")
        st.caption("Estos valores se guardan en la base local de configuración.")
        secrets_guardados = list_secrets()
        if secrets_guardados:
            st.write("Secrets guardados:", ", ".join(secrets_guardados))

        with st.form("secrets_form_ui"):
            openai_key = st.text_input(
                "OPENAI_API_KEY",
                value=get_secret_value("OPENAI_API_KEY", ""),
                type="password",
            )
            openai_model = st.text_input(
                "OPENAI_MODEL",
                value=get_secret_value("OPENAI_MODEL", "gpt-4o-mini"),
            )
            gemini_key = st.text_input(
                "GEMINI_API_KEY",
                value=get_secret_value("GEMINI_API_KEY", ""),
                type="password",
            )
            gemini_model = st.text_input(
                "GEMINI_MODEL",
                value=get_secret_value("GEMINI_MODEL", "gemini-1.5-flash"),
            )
            drive_sync = st.toggle(
                "GOOGLE_DRIVE_SYNC",
                value=get_secret_value("GOOGLE_DRIVE_SYNC", "0") == "1",
            )
            drive_folder_name = st.text_input(
                "GOOGLE_DRIVE_FOLDER_NAME",
                value=get_secret_value("GOOGLE_DRIVE_FOLDER_NAME", "EstadoFinanciero"),
            )
            drive_folder_id_value = st.text_input(
                "GOOGLE_DRIVE_FOLDER_ID",
                value=get_secret_value("GOOGLE_DRIVE_FOLDER_ID", ""),
            )
            drive_shared_id_value = st.text_input(
                "GOOGLE_DRIVE_SHARED_DRIVE_ID",
                value=get_secret_value("GOOGLE_DRIVE_SHARED_DRIVE_ID", ""),
            )
            drive_delegate = st.text_input(
                "GOOGLE_DRIVE_DELEGATE_SUBJECT",
                value=get_secret_value("GOOGLE_DRIVE_DELEGATE_SUBJECT", ""),
            )
            drive_db_name_value = st.text_input(
                "GOOGLE_DRIVE_DB_NAME",
                value=get_secret_value("GOOGLE_DRIVE_DB_NAME", "EstadoFinanciero.sqlite"),
            )
            drive_service_json = st.text_area(
                "GOOGLE_DRIVE_SERVICE_ACCOUNT_JSON",
                value=get_secret_value("GOOGLE_DRIVE_SERVICE_ACCOUNT_JSON", ""),
                height=140,
            )
            drive_service_file = st.text_input(
                "GOOGLE_DRIVE_SERVICE_ACCOUNT_FILE",
                value=get_secret_value("GOOGLE_DRIVE_SERVICE_ACCOUNT_FILE", ""),
            )
            limpiar_vacios = st.checkbox("Eliminar secrets que queden vacíos", value=False)
            guardar = st.form_submit_button("Guardar secrets")
            if guardar:
                updates = {
                    "OPENAI_API_KEY": openai_key,
                    "OPENAI_MODEL": openai_model,
                    "GEMINI_API_KEY": gemini_key,
                    "GEMINI_MODEL": gemini_model,
                    "GOOGLE_DRIVE_SYNC": "1" if drive_sync else "0",
                    "GOOGLE_DRIVE_FOLDER_NAME": drive_folder_name,
                    "GOOGLE_DRIVE_FOLDER_ID": drive_folder_id_value,
                    "GOOGLE_DRIVE_SHARED_DRIVE_ID": drive_shared_id_value,
                    "GOOGLE_DRIVE_DELEGATE_SUBJECT": drive_delegate,
                    "GOOGLE_DRIVE_DB_NAME": drive_db_name_value,
                    "GOOGLE_DRIVE_SERVICE_ACCOUNT_JSON": drive_service_json,
                    "GOOGLE_DRIVE_SERVICE_ACCOUNT_FILE": drive_service_file,
                }
                for key, value in updates.items():
                    if limpiar_vacios and value.strip() == "":
                        delete_secret(key)
                    else:
                        set_secret(key, value.strip())
                st.success("Secrets actualizados.")

    with tab_sync:
        st.subheader("Sincronización bajo demanda")
        st.caption("Forza la sincronización de la base local con Google Drive.")
        if drive_enabled:
            if st.button("Sincronizar ahora", key="sync_now_ui"):
                sync_drive_db(
                    drive_enabled=drive_enabled,
                    drive_config=drive_config,
                    local_db_path=local_db_path,
                    drive_status_placeholder=drive_status_placeholder,
                    interval_seconds=0,
                    force=True,
                )
        else:
            st.info("Activa Google Drive en secrets para sincronizar la base de datos.")

        st.divider()
        st.subheader("Restablecer base de datos")
        st.caption("Elimina la BD local y opcionalmente la copia en Google Drive.")
        confirmar_reset = st.checkbox(
            "Confirmo que quiero borrar la base de datos.",
            key="confirm_reset_db_ui",
        )
        borrar_drive = st.checkbox(
            "Eliminar también la BD en Google Drive (recomendado si quieres empezar de cero).",
            value=False,
            disabled=not drive_enabled,
            key="delete_drive_db_ui",
        )
        if st.button("Borrar BD", disabled=not confirmar_reset, key="delete_db_ui"):
            ok, message = reset_local_db(local_db_path)
            if ok:
                st.success(message)
                st.session_state.pop("drive_last_sync", None)
                st.session_state.pop("drive_last_uploaded_mtime", None)
                st.session_state.pop("drive_last_remote_modified", None)
            else:
                st.error(message)
            if borrar_drive and drive_enabled:
                service, error, resolved_folder_id = get_drive_service_and_folder(drive_config)
                if error:
                    st.error(f"No se pudo conectar a Drive: {error}")
                else:
                    ok_drive, drive_message = delete_file_in_folder(
                        service,
                        resolved_folder_id,
                        drive_config.db_name,
                        shared_drive_id=drive_config.shared_drive_id,
                    )
                    if ok_drive:
                        st.success(drive_message)
                    else:
                        st.error(drive_message)
            elif drive_enabled:
                st.info("La BD podría restaurarse desde Drive si vuelves a sincronizar.")

    with tab_ai:
        st.subheader("Diagnóstico de IA y lectura de PDFs")
        st.caption("Revisa el estado de credenciales y la última lectura de documentos.")
        status_col1, status_col2 = st.columns(2)
        with status_col1:
            st.markdown("**Gemini**")
            st.write("API Key:", "Configurada" if gemini_api_key else "Faltante")
            st.write("Modelo:", gemini_model)
        with status_col2:
            st.markdown("**Base local**")
            st.write("Ruta BD:", local_db_path)
            st.write(
                "Transacciones:",
                int(load_transactions_db(local_db_path).shape[0]) if os.path.exists(local_db_path) else 0,
            )
        st.divider()
        st.markdown("**Recomendaciones**")
        st.write(
            "- Activa OCR IA cuando los PDFs sean escaneos o imágenes."
            "\n- Usa el reprocesamiento IA para homogeneizar descripciones."
        )
