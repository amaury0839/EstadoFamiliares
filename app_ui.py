import hashlib
import os
import sqlite3
import tempfile
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional

import pandas as pd
import streamlit as st

from estado_financiero import (
    HISTORY_DIR,
    build_outputs,
    clear_history,
    generate_summary,
    load_history,
    prepare_history_transactions,
    process_folder,
    save_history,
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
    validate_drive_connection,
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


DEFAULT_USERNAME = "aangeles"
DEFAULT_PASSWORD = "123angeles"


def get_runtime_secret(name: str, default: str = "") -> str:
    stored = get_secret(name)
    if stored is not None and stored != "":
        return stored
    return os.getenv(name, default)


def render_login() -> None:
    init_config_db()
    st.sidebar.header("Acceso")
    st.sidebar.caption("Usa el usuario por defecto para ingresar.")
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


def hash_uploaded_files(uploaded_files: List) -> Dict[str, List[str]]:
    hashes: Dict[str, List[str]] = {}
    for uploaded in uploaded_files:
        digest = hashlib.sha256(uploaded.getbuffer().tobytes()).hexdigest()
        hashes.setdefault(digest, []).append(uploaded.name)
    return hashes


def build_drive_config() -> DriveConfig:
    return DriveConfig(
        folder_id=get_runtime_secret("GOOGLE_DRIVE_FOLDER_ID") or None,
        folder_name=get_runtime_secret("GOOGLE_DRIVE_FOLDER_NAME", "EstadoFinanciero"),
        db_name=get_runtime_secret("GOOGLE_DRIVE_DB_NAME", "EstadoFinanciero.sqlite"),
        shared_drive_id=get_runtime_secret("GOOGLE_DRIVE_SHARED_DRIVE_ID") or None,
        delegate_subject=get_runtime_secret("GOOGLE_DRIVE_DELEGATE_SUBJECT") or None,
    )


def create_sqlite_db(
    db_path: str,
    outputs: Dict[str, pd.DataFrame],
    metas: List,
    duplicated_docs: List[Dict[str, str]],
    logs: List[Dict[str, str]],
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
        outputs["Transacciones"].to_sql("transacciones", conn, if_exists="replace", index=False)
        outputs["PnL_Mensual"].to_sql("pnl_mensual", conn, if_exists="replace", index=False)
        outputs["Cashflow_Mensual"].to_sql(
            "cashflow_mensual", conn, if_exists="replace", index=False
        )
        outputs["Balance_Mensual"].to_sql("balance_mensual", conn, if_exists="replace", index=False)
        outputs["PendientesRevision"].to_sql(
            "pendientes_revision", conn, if_exists="replace", index=False
        )
        documentos_df.to_sql("documentos", conn, if_exists="replace", index=False)
        dup_df.to_sql("documentos_duplicados", conn, if_exists="replace", index=False)
        log_df.to_sql("logs", conn, if_exists="replace", index=False)


def get_drive_service_and_folder(config: DriveConfig) -> tuple[Optional[object], Optional[str], str]:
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


def reset_local_data(db_path: str) -> Dict[str, int]:
    removed = {"db": 0}
    if os.path.exists(db_path):
        os.remove(db_path)
        removed["db"] = 1
    clear_history()
    st.session_state["processed_hashes"] = set()
    st.session_state.pop("drive_last_sync", None)
    st.session_state.pop("drive_last_remote_modified", None)
    st.session_state.pop("drive_last_uploaded_mtime", None)
    return removed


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
    metas: List,
    duplicated_docs: List[Dict[str, str]],
    logs: List[Dict[str, str]],
) -> Dict[str, int]:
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
                documentos_df = documentos_df.drop_duplicates(subset=["hash"])
            else:
                documentos_df = documentos_df.drop_duplicates(subset=["hash"])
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


def hash_uploaded_file(file) -> str:
    return hashlib.sha256(file.getbuffer().tobytes()).hexdigest()


def ingest_uploaded_files(
    uploaded_files: List,
    db_path: str,
    use_ai: bool,
    ai_provider: str,
    openai_model: str,
    openai_api_key: Optional[str],
    gemini_api_key: Optional[str],
    gemini_model: str,
    use_ai_validation: bool,
    use_ai_extraction: bool,
    use_ai_ocr: bool,
    ocr_mode: str,
    drive_enabled: bool,
    drive_config: DriveConfig,
    drive_status_placeholder,
    guardar_historico: bool,
) -> Dict[str, int]:
    with tempfile.TemporaryDirectory() as temp_dir:
        for uploaded in uploaded_files:
            target_path = os.path.join(temp_dir, uploaded.name)
            with open(target_path, "wb") as handle:
                handle.write(uploaded.getbuffer())

        output_path = os.path.join(temp_dir, "EstadoFinanciero.xlsx")
        transactions, metas, duplicated_docs, logs = process_folder(
            temp_dir,
            output_path,
            use_ai=use_ai,
            ai_provider=ai_provider,
            openai_model=openai_model,
            openai_api_key=openai_api_key,
            gemini_api_key=gemini_api_key,
            gemini_model=gemini_model,
            use_ai_validation=use_ai_validation,
            use_ai_extraction=use_ai_extraction,
            use_ai_ocr=use_ai_ocr and bool(gemini_api_key),
            ocr_mode=ocr_mode,
        )

        counts = append_sqlite_history(
            db_path,
            transactions,
            metas,
            duplicated_docs,
            logs,
        )

        if guardar_historico:
            save_history(transactions, metas)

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

    return counts


st.set_page_config(
    page_title="App de control financiero - Finanzas Angeles Delgado",
    layout="wide",
)

if "authenticated" not in st.session_state:
    st.session_state["authenticated"] = False
if "processed_hashes" not in st.session_state:
    st.session_state["processed_hashes"] = set()

if not st.session_state["authenticated"]:
    with st.sidebar:
        render_login()
    st.title("App de control financiero de Finanzas Angeles Delgado")
    st.info("Inicia sesión para acceder a la consola financiera.")
    st.stop()

st.title("App de control financiero de Finanzas Angeles Delgado")
st.markdown(
    """
    <div style="padding: 1rem; border-radius: 12px; background: #f6fbff; border: 1px solid #d6e4ff;">
        <strong>Consolida y analiza tus finanzas familiares en un solo panel.</strong><br/>
        Sube documentos bancarios, revisa duplicados y exporta el reporte final.
    </div>
    """,
    unsafe_allow_html=True,
)
st.write("Carga archivos PDF/CSV/XLSX para generar el consolidado y detectar duplicados.")

with st.sidebar:
    menu_option = st.radio(
        "Menú",
        options=["Carga", "Transacciones", "Configuración"],
        index=0,
    )
    st.header("Configuración IA")
    use_ai = st.toggle("Usar IA para categorizar", value=True)
    ai_provider = st.selectbox("Proveedor IA", options=["OpenAI", "Gemini"], index=0)
    default_key = get_runtime_secret("OPENAI_API_KEY", "")
    api_key = st.text_input("OPENAI_API_KEY", value=default_key, type="password")
    model = st.text_input(
        "Modelo OpenAI",
        value=get_runtime_secret("OPENAI_MODEL", "gpt-4o-mini"),
    )
    st.divider()
    st.subheader("OCR con Gemini")
    use_ai_ocr = st.toggle("Usar OCR con IA", value=True)
    ocr_mode_label = st.selectbox(
        "Modo OCR IA",
        options=["Auto (solo si falta texto)", "Forzar OCR IA"],
        index=0,
    )
    gemini_default = get_runtime_secret("GEMINI_API_KEY", "")
    gemini_api_key = st.text_input("GEMINI_API_KEY", value=gemini_default, type="password")
    gemini_model = st.text_input(
        "Modelo Gemini",
        value=get_runtime_secret("GEMINI_MODEL", "gemini-1.5-flash"),
    )
    st.divider()
    st.subheader("Validación con IA")
    use_ai_validation = st.toggle("Validar transacciones con IA", value=True)
    use_ai_extraction = st.toggle(
        "Extraer transacciones con IA (estados de cuenta)",
        value=True,
    )
    st.divider()
    st.header("Google Drive")
    drive_enabled = st.toggle(
        "Sincronizar base de datos",
        value=get_runtime_secret("GOOGLE_DRIVE_SYNC", "0") == "1",
    )
    drive_config = build_drive_config()
    drive_folder_id = st.text_input(
        "GOOGLE_DRIVE_FOLDER_ID",
        value=drive_config.folder_id or "",
        help="Opcional si ya existe la carpeta en Drive.",
    )
    drive_shared_id = st.text_input(
        "GOOGLE_DRIVE_SHARED_DRIVE_ID",
        value=drive_config.shared_drive_id or "",
        help="Usa el ID de una unidad compartida si tu cuenta de servicio no tiene cuota.",
    )
    drive_delegate_subject = st.text_input(
        "GOOGLE_DRIVE_DELEGATE_SUBJECT",
        value=drive_config.delegate_subject or "",
        help="Correo del usuario a delegar (requiere delegación de dominio en Google Workspace).",
    )
    drive_db_name = st.text_input("Nombre de la BD", value=drive_config.db_name)
    drive_status_placeholder = st.empty()

drive_config = DriveConfig(
    folder_id=drive_folder_id or None,
    folder_name=drive_config.folder_name,
    db_name=drive_db_name.strip() or drive_config.db_name,
    shared_drive_id=drive_shared_id or None,
    delegate_subject=drive_delegate_subject or None,
)
ai_needs_openai = use_ai or use_ai_validation or use_ai_extraction
local_db_path = get_local_db_path(drive_enabled, drive_config.db_name)
guardar_historico = True
mostrar_historico = True
mostrar_progreso_pdf = True

with st.sidebar:
    st.divider()
    st.subheader("Validación Drive")
    if st.button("Validar conexión con Drive", key="drive_validate"):
        if not drive_enabled:
            st.warning("Activa la sincronización para validar la conexión.")
        else:
            with st.spinner("Validando conexión con Google Drive..."):
                service, error, _ = get_drive_service_and_folder(drive_config)
                if error:
                    st.warning(error)
                else:
                    ok, message = validate_drive_connection(service, drive_config)
                    if ok:
                        st.success(message)
                    else:
                        st.warning(message)

    st.subheader("Reinicio de datos")
    confirm_reset = st.checkbox(
        "Entiendo que se borrarán la BD local, el histórico y la BD en Drive.",
        value=False,
        key="reset_confirm",
    )
    if st.button("Borrar todo y empezar de 0", disabled=not confirm_reset):
        reset_local_data(local_db_path)
        if drive_enabled:
            service, error, resolved_folder_id = get_drive_service_and_folder(drive_config)
            if error:
                st.warning(error)
            else:
                ok, message = delete_file_in_folder(
                    service,
                    resolved_folder_id,
                    drive_config.db_name,
                    shared_drive_id=drive_config.shared_drive_id,
                )
                if ok:
                    st.success(message)
                else:
                    st.warning(message)
        st.success("Información local reiniciada. Ya puedes empezar de cero.")

if drive_enabled and "drive_db_ready" not in st.session_state:
    with st.spinner("Conectando con Google Drive..."):
        service, error, resolved_folder_id = get_drive_service_and_folder(drive_config)
        if error:
            drive_status_placeholder.warning(error)
        else:
            st.session_state["drive_folder_id"] = resolved_folder_id
            st.session_state["drive_ready"] = True
            file_id = find_file_in_folder(
                service,
                resolved_folder_id,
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
    st.subheader("Histórico")
    guardar_historico = st.toggle("Guardar en histórico", value=True)
    mostrar_historico = st.toggle("Mostrar histórico", value=True)
    mostrar_progreso_pdf = st.toggle("Mostrar lectura de PDF", value=True)

sync_drive_db(
    drive_enabled=drive_enabled,
    drive_config=drive_config,
    local_db_path=local_db_path,
    drive_status_placeholder=drive_status_placeholder,
)

if menu_option == "Carga":
    uploaded_files = st.file_uploader(
        "Archivos financieros (PDF, CSV, XLS, XLSX)",
        type=["pdf", "csv", "xls", "xlsx"],
        accept_multiple_files=True,
    )

    if uploaded_files:
        hashes = hash_uploaded_files(uploaded_files)
        duplicate_groups = [
            {"hash": digest, "archivos": ", ".join(names), "cantidad": len(names)}
            for digest, names in hashes.items()
            if len(names) > 1
        ]
        if duplicate_groups:
            st.subheader("Archivos duplicados detectados (hash)")
            st.dataframe(pd.DataFrame(duplicate_groups), use_container_width=True)
        else:
            st.success("No se detectaron archivos duplicados en la carga.")

        processed_hashes = st.session_state.get("processed_hashes", set())
        current_hashes = {hash_uploaded_file(file): file for file in uploaded_files}
        new_hashes = [digest for digest in current_hashes if digest not in processed_hashes]
        if new_hashes:
            new_files = [current_hashes[digest] for digest in new_hashes]
            with st.spinner("Procesando nuevos archivos y cargando en la BD..."):
                counts = ingest_uploaded_files(
                    new_files,
                    local_db_path,
                    use_ai=use_ai,
                    ai_provider="gemini" if ai_provider == "Gemini" else "openai",
                    openai_model=model,
                    openai_api_key=api_key if ai_needs_openai else None,
                    gemini_api_key=gemini_api_key or None,
                    gemini_model=gemini_model,
                    use_ai_validation=use_ai_validation,
                    use_ai_extraction=use_ai_extraction,
                    use_ai_ocr=use_ai_ocr and bool(gemini_api_key),
                    ocr_mode="force" if "Forzar" in ocr_mode_label else "auto",
                    drive_enabled=drive_enabled,
                    drive_config=drive_config,
                    drive_status_placeholder=drive_status_placeholder,
                    guardar_historico=guardar_historico,
                )
        with tempfile.TemporaryDirectory() as temp_dir:
            for uploaded in uploaded_files:
                target_path = os.path.join(temp_dir, uploaded.name)
                with open(target_path, "wb") as handle:
                    handle.write(uploaded.getbuffer())

            output_path = os.path.join(temp_dir, "EstadoFinanciero.xlsx")
            transactions, metas, duplicated_docs, logs = process_folder(
                temp_dir,
                output_path,
                use_ai=use_ai,
                ai_provider="gemini" if ai_provider == "Gemini" else "openai",
                openai_model=model,
                openai_api_key=api_key if ai_needs_openai else None,
                gemini_api_key=gemini_api_key or None,
                gemini_model=gemini_model,
                progress_callback=progress_callback if mostrar_progreso_pdf else None,
                use_ai_ocr=use_ai_ocr and bool(gemini_api_key),
                ocr_mode="force" if "Forzar" in ocr_mode_label else "auto",
                use_ai_validation=use_ai_validation,
                use_ai_extraction=use_ai_extraction,
            )
            st.session_state["processed_hashes"] = processed_hashes.union(new_hashes)
            st.success(
                "Archivos procesados. "
                f"Nuevas transacciones: {counts['transacciones']} · "
                f"Documentos registrados: {counts['documentos']}."
            )

        if st.button("Procesar archivos"):
            status = st.status("Procesando documentos...", expanded=True)
            progress_bar = st.progress(0.0)
            log_placeholder = st.empty()
            logs_preview: List[str] = []
            progress_state = {
                "file_index": 0,
                "total_files": max(len(uploaded_files), 1),
                "page": 0,
                "total_pages": 0,
            }

            def progress_callback(payload: Dict[str, object]) -> None:
                event = payload.get("event")
                if event == "file_start":
                    progress_state["file_index"] = int(payload.get("index") or 0)
                    progress_state["total_files"] = int(payload.get("total") or 1)
                    progress_state["page"] = 0
                    progress_state["total_pages"] = 0
                    logs_preview.append(
                        f"📄 Leyendo {payload.get('filename')} ({progress_state['file_index']}/"
                        f"{progress_state['total_files']})"
                    )
                elif event == "pdf_text_page":
                    progress_state["page"] = int(payload.get("page") or 0)
                    progress_state["total_pages"] = int(payload.get("total_pages") or 0)
                    logs_preview.append(
                        f"🔎 Texto página {progress_state['page']}/{progress_state['total_pages']}"
                    )
                elif event == "pdf_text_gemini":
                    logs_preview.append("🤖 OCR Gemini en progreso")
                elif event == "pdf_transactions_page":
                    progress_state["page"] = int(payload.get("page") or 0)
                    progress_state["total_pages"] = int(payload.get("total_pages") or 0)
                    rows = int(payload.get("rows") or 0)
                    logs_preview.append(
                        f"✅ Transacciones página {progress_state['page']}/"
                        f"{progress_state['total_pages']} (+{rows})"
                    )
                elif event == "file_error":
                    logs_preview.append(
                        f"⚠️ Error en {payload.get('filename')}: {payload.get('error')}"
                    )
                elif event == "file_end":
                    logs_preview.append(f"✔️ Archivo terminado: {payload.get('filename')}")

                total_files = max(progress_state["total_files"], 1)
                if event == "file_end":
                    progress_value = (progress_state["file_index"]) / total_files
                elif progress_state["total_pages"]:
                    progress_value = (
                        (progress_state["file_index"] - 1)
                        + (progress_state["page"] / progress_state["total_pages"])
                    ) / total_files
                else:
                    progress_value = (progress_state["file_index"] - 1) / total_files

                progress_bar.progress(min(max(progress_value, 0.0), 1.0))
                if logs_preview:
                    log_placeholder.markdown("\n".join(logs_preview[-10:]))

            with tempfile.TemporaryDirectory() as temp_dir:
                for uploaded in uploaded_files:
                    target_path = os.path.join(temp_dir, uploaded.name)
                    with open(target_path, "wb") as handle:
                        handle.write(uploaded.getbuffer())

                output_path = os.path.join(temp_dir, "EstadoFinanciero.xlsx")
                transactions, metas, duplicated_docs, logs = process_folder(
                    temp_dir,
                    output_path,
                    use_ai=use_ai,
                    ai_provider="gemini" if ai_provider == "Gemini" else "openai",
                    openai_model=model,
                    openai_api_key=api_key if ai_needs_openai else None,
                    gemini_api_key=gemini_api_key or None,
                    gemini_model=gemini_model,
                    progress_callback=progress_callback if mostrar_progreso_pdf else None,
                    use_ai_ocr=use_ai_ocr and bool(gemini_api_key),
                    ocr_mode="force" if "Forzar" in ocr_mode_label else "auto",
                    use_ai_validation=use_ai_validation,
                    use_ai_extraction=use_ai_extraction,
                )
                progress_bar.progress(1.0)
                status.update(label="Procesamiento completado.", state="complete", expanded=False)
                outputs = build_outputs(transactions, metas)
                summary = generate_summary(transactions)

                st.subheader("Resumen ejecutivo")
                st.text(summary)

                if drive_enabled and st.session_state.get("drive_ready"):
                    create_sqlite_db(local_db_path, outputs, metas, duplicated_docs, logs)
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
                            st.success("BD guardada en Google Drive.")
                        elif upload_error:
                            st.warning(upload_error)

                st.subheader("Estado financiero mensual")
                transactions_df = outputs["Transacciones"].copy()
                edited_outputs = outputs
                if transactions_df.empty:
                    st.info("No hay transacciones disponibles para editar o graficar.")
                else:
                    transactions_df["Eliminar"] = False
                    editable_transactions = st.data_editor(
                        transactions_df,
                        use_container_width=True,
                        num_rows="dynamic",
                        column_config={
                            "Eliminar": st.column_config.CheckboxColumn(
                                "Eliminar",
                                help="Marca para excluir la transacción del análisis.",
                            ),
                        },
                    )

                    cleaned_transactions = editable_transactions.loc[
                        ~editable_transactions["Eliminar"]
                    ].drop(columns=["Eliminar"])
                    cleaned_transactions["mes"] = cleaned_transactions["fecha"].astype(str).str.slice(
                        0, 7
                    )
                    edited_outputs = build_outputs(cleaned_transactions, metas)

                    meses = sorted(cleaned_transactions["mes"].dropna().unique())
                    if meses:
                        mes_seleccionado = st.selectbox(
                            "Mes de análisis",
                            options=meses,
                            index=len(meses) - 1,
                        )
                    else:
                        mes_seleccionado = None

                    if mes_seleccionado:
                        mes_df = cleaned_transactions[
                            cleaned_transactions["mes"] == mes_seleccionado
                        ]
                        ingresos = mes_df.loc[mes_df["monto_base"] > 0, "monto_base"].sum()
                        gastos = mes_df.loc[mes_df["monto_base"] < 0, "monto_base"].sum()
                        neto = ingresos + gastos

                        col1, col2, col3 = st.columns(3)
                        col1.metric("Ingresos", f"{ingresos:,.2f}")
                        col2.metric("Gastos", f"{gastos:,.2f}")
                        col3.metric("Neto", f"{neto:,.2f}")

                        st.markdown("**PnL por categoría**")
                        pnl_mes = edited_outputs["PnL_Mensual"]
                        pnl_mes = pnl_mes[pnl_mes["mes"] == mes_seleccionado]
                        if pnl_mes.empty:
                            st.info("Sin datos de PnL para el mes seleccionado.")
                        else:
                            pnl_chart = pnl_mes.groupby("categoria")["monto_base"].sum().sort_values()
                            st.bar_chart(pnl_chart)

                    st.markdown("**Cashflow mensual**")
                    cashflow = edited_outputs["Cashflow_Mensual"].pivot_table(
                        index="mes",
                        values="monto_base",
                        aggfunc="sum",
                    )
                    if cashflow.empty:
                        st.info("Sin datos de cashflow.")
                    else:
                        st.line_chart(cashflow)

                    st.subheader("Transacciones (editadas)")
                    st.dataframe(cleaned_transactions, use_container_width=True)

                st.subheader("PnL mensual")
                st.dataframe(edited_outputs["PnL_Mensual"], use_container_width=True)

                st.subheader("Cashflow mensual")
                st.dataframe(edited_outputs["Cashflow_Mensual"], use_container_width=True)

                st.subheader("Balance general (mensual)")
                st.dataframe(edited_outputs["Balance_Mensual"], use_container_width=True)

                st.subheader("Transacciones pendientes de revisión")
                st.dataframe(edited_outputs["PendientesRevision"], use_container_width=True)

                st.subheader("Documentos")
                documentos_df = pd.DataFrame([meta.__dict__ for meta in metas])
                st.dataframe(documentos_df, use_container_width=True)
                if duplicated_docs:
                    st.subheader("Documentos duplicados (metadata)")
                    st.dataframe(pd.DataFrame(duplicated_docs), use_container_width=True)

                if logs:
                    st.subheader("Errores")
                    st.dataframe(pd.DataFrame(logs), use_container_width=True)

                if guardar_historico:
                    historico = save_history(transactions, metas)
                    st.success(
                        "Histórico actualizado: "
                        f"{historico['transacciones']} transacciones, "
                        f"{historico['documentos']} documentos."
                    )

                with open(output_path, "rb") as handle:
                    st.download_button(
                        "Descargar Excel",
                        data=handle.read(),
                        file_name="EstadoFinanciero.xlsx",
                    )
                if drive_enabled and os.path.exists(local_db_path):
                    with open(local_db_path, "rb") as handle:
                        st.download_button(
                            "Descargar BD (SQLite)",
                            data=handle.read(),
                            file_name=drive_config.db_name,
                        )
    else:
        st.info("Carga al menos un archivo para comenzar.")

if menu_option == "Transacciones":
    st.header("Pantalla de transacciones")
    st.caption("Consulta la base consolidada desde la BD local o sincronizada.")
    transactions_db = load_transactions_db(local_db_path)
    if transactions_db.empty:
        st.info("Todavía no hay transacciones cargadas en la BD.")
        if mostrar_historico:
            st.caption("Buscando en el histórico local...")
            historico_df = load_history()
            if historico_df.empty:
                st.info("No hay histórico disponible aún.")
            else:
                st.dataframe(historico_df, use_container_width=True)
    else:
        transactions_db["fecha"] = pd.to_datetime(transactions_db["fecha"], errors="coerce")
        transactions_db["mes"] = transactions_db["fecha"].dt.strftime("%Y-%m")
        min_date = transactions_db["fecha"].min()
        max_date = transactions_db["fecha"].max()
        col_a, col_b, col_c = st.columns([2, 1, 1])
        with col_a:
            rango = st.date_input(
                "Rango de fechas",
                value=(
                    min_date.date() if pd.notna(min_date) else None,
                    max_date.date() if pd.notna(max_date) else None,
                ),
            )
        with col_b:
            texto = st.text_input("Buscar descripción", value="")
        with col_c:
            monedas = (
                sorted(transactions_db["moneda"].dropna().unique())
                if "moneda" in transactions_db.columns
                else []
            )
            monedas_seleccionadas = st.multiselect(
                "Monedas",
                options=monedas,
                default=monedas,
            )
        meses_disponibles = sorted(transactions_db["mes"].dropna().unique())
        meses_seleccionados = st.multiselect(
            "Meses disponibles",
            options=meses_disponibles,
            default=meses_disponibles,
        )
        filtered = transactions_db
        if isinstance(rango, tuple) and len(rango) == 2 and all(rango):
            filtered = filtered[
                (filtered["fecha"] >= pd.to_datetime(rango[0]))
                & (filtered["fecha"] <= pd.to_datetime(rango[1]))
            ]
        if meses_seleccionados:
            filtered = filtered[filtered["mes"].isin(meses_seleccionados)]
        if monedas_seleccionadas:
            filtered = filtered[filtered["moneda"].isin(monedas_seleccionadas)]
        if texto:
            filtered = filtered[
                filtered["descripcion"].str.contains(texto, case=False, na=False)
            ]
        if "moneda" in filtered.columns:
            neto_por_moneda = filtered.groupby("moneda")["monto"].sum().sort_index()
            neto_texto = " | ".join(
                f"{moneda}: {monto:,.2f}" for moneda, monto in neto_por_moneda.items()
            )
            st.caption(
                f"Transacciones encontradas: {filtered.shape[0]} | "
                f"Neto por moneda: {neto_texto}"
            )
        else:
            st.caption(
                f"Transacciones encontradas: {filtered.shape[0]} | "
                f"Neto: {filtered['monto'].sum():,.2f}"
            )
        st.dataframe(filtered, use_container_width=True)

if menu_option == "Configuración":
    st.header("Configuración")
    st.caption(
        "Administra usuarios, secrets y sincronización bajo demanda desde esta consola."
    )
    tab_usuarios, tab_secrets, tab_sync = st.tabs(
        ["Usuarios", "Secrets", "Sincronización"]
    )

    with tab_usuarios:
        st.subheader("Usuarios")
        usuarios = list_users()
        if usuarios:
            st.dataframe(pd.DataFrame(usuarios), use_container_width=True)
        else:
            st.info(
                "No hay usuarios registrados. Usa el usuario por defecto y crea uno nuevo."
            )
        with st.form("crear_usuario"):
            nuevo_usuario = st.text_input("Nuevo usuario")
            nueva_clave = st.text_input("Clave", type="password")
            nuevo_rol = st.selectbox("Rol", options=["admin", "lectura"], index=0)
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
                )
                nueva_password = st.text_input("Nueva clave", type="password")
                if st.button("Actualizar clave"):
                    ok, message = update_user_password(usuario_reset, nueva_password)
                    if ok:
                        st.success(message)
                    else:
                        st.error(message)

            with st.expander("Eliminar usuario"):
                usuario_delete = st.selectbox(
                    "Usuario a eliminar",
                    options=[user["username"] for user in usuarios],
                    key="delete_user_select",
                )
                confirmar = st.checkbox(
                    "Confirmo que deseo eliminar este usuario.",
                    key="confirm_delete_user",
                )
                if st.button("Eliminar usuario", disabled=not confirmar):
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

        with st.form("secrets_form"):
            openai_key = st.text_input(
                "OPENAI_API_KEY",
                value=get_runtime_secret("OPENAI_API_KEY", ""),
                type="password",
            )
            openai_model = st.text_input(
                "OPENAI_MODEL",
                value=get_runtime_secret("OPENAI_MODEL", "gpt-4o-mini"),
            )
            gemini_key = st.text_input(
                "GEMINI_API_KEY",
                value=get_runtime_secret("GEMINI_API_KEY", ""),
                type="password",
            )
            gemini_model = st.text_input(
                "GEMINI_MODEL",
                value=get_runtime_secret("GEMINI_MODEL", "gemini-1.5-flash"),
            )
            drive_sync = st.toggle(
                "GOOGLE_DRIVE_SYNC",
                value=get_runtime_secret("GOOGLE_DRIVE_SYNC", "0") == "1",
            )
            drive_folder_name = st.text_input(
                "GOOGLE_DRIVE_FOLDER_NAME",
                value=get_runtime_secret("GOOGLE_DRIVE_FOLDER_NAME", "EstadoFinanciero"),
            )
            drive_folder_id_value = st.text_input(
                "GOOGLE_DRIVE_FOLDER_ID",
                value=get_runtime_secret("GOOGLE_DRIVE_FOLDER_ID", ""),
            )
            drive_shared_id_value = st.text_input(
                "GOOGLE_DRIVE_SHARED_DRIVE_ID",
                value=get_runtime_secret("GOOGLE_DRIVE_SHARED_DRIVE_ID", ""),
            )
            drive_delegate = st.text_input(
                "GOOGLE_DRIVE_DELEGATE_SUBJECT",
                value=get_runtime_secret("GOOGLE_DRIVE_DELEGATE_SUBJECT", ""),
            )
            drive_db_name_value = st.text_input(
                "GOOGLE_DRIVE_DB_NAME",
                value=get_runtime_secret("GOOGLE_DRIVE_DB_NAME", "EstadoFinanciero.sqlite"),
            )
            drive_service_json = st.text_area(
                "GOOGLE_DRIVE_SERVICE_ACCOUNT_JSON",
                value=get_runtime_secret("GOOGLE_DRIVE_SERVICE_ACCOUNT_JSON", ""),
                height=140,
            )
            drive_service_file = st.text_input(
                "GOOGLE_DRIVE_SERVICE_ACCOUNT_FILE",
                value=get_runtime_secret("GOOGLE_DRIVE_SERVICE_ACCOUNT_FILE", ""),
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
            if st.button("Sincronizar ahora"):
                sync_drive_db(
                    drive_enabled=drive_enabled,
                    drive_config=drive_config,
                    local_db_path=local_db_path,
                    drive_status_placeholder=drive_status_placeholder,
                    interval_seconds=0,
                    force=True,
                )
        else:
            st.info("Activa Google Drive para sincronizar la base de datos.")
