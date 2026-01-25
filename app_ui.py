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

# CSS personalizado para mejorar la interfaz
CUSTOM_CSS = """
<style>
    /* Contenedor principal con mejor espaciado */
    .main .block-container {
        padding-top: 2rem;
        padding-bottom: 2rem;
    }

    /* Tarjetas de métricas mejoradas */
    .metric-card {
        background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
        border-radius: 16px;
        padding: 1.5rem;
        color: white;
        box-shadow: 0 4px 15px rgba(102, 126, 234, 0.3);
        margin-bottom: 1rem;
    }

    .metric-card.income {
        background: linear-gradient(135deg, #11998e 0%, #38ef7d 100%);
        box-shadow: 0 4px 15px rgba(17, 153, 142, 0.3);
    }

    .metric-card.expense {
        background: linear-gradient(135deg, #eb3349 0%, #f45c43 100%);
        box-shadow: 0 4px 15px rgba(235, 51, 73, 0.3);
    }

    .metric-card.balance {
        background: linear-gradient(135deg, #4facfe 0%, #00f2fe 100%);
        box-shadow: 0 4px 15px rgba(79, 172, 254, 0.3);
    }

    .metric-value {
        font-size: 2rem;
        font-weight: bold;
        margin: 0.5rem 0;
    }

    .metric-label {
        font-size: 0.9rem;
        opacity: 0.9;
    }

    /* Progreso de procesamiento PDF */
    .pdf-progress-container {
        background: #f8f9fa;
        border-radius: 12px;
        padding: 1.5rem;
        border: 1px solid #e9ecef;
        margin: 1rem 0;
    }

    .pdf-progress-header {
        display: flex;
        align-items: center;
        gap: 0.75rem;
        margin-bottom: 1rem;
        font-weight: 600;
        color: #1f2937;
    }

    .pdf-progress-step {
        display: flex;
        align-items: center;
        padding: 0.5rem 0;
        border-bottom: 1px solid #f0f0f0;
    }

    .pdf-progress-step:last-child {
        border-bottom: none;
    }

    .step-icon {
        width: 28px;
        height: 28px;
        border-radius: 50%;
        display: flex;
        align-items: center;
        justify-content: center;
        margin-right: 0.75rem;
        font-size: 0.9rem;
    }

    .step-icon.reading { background: #e0f2fe; color: #0284c7; }
    .step-icon.ocr { background: #fef3c7; color: #d97706; }
    .step-icon.success { background: #d1fae5; color: #059669; }
    .step-icon.error { background: #fee2e2; color: #dc2626; }

    /* Panel de estado financiero */
    .finance-panel {
        background: white;
        border-radius: 16px;
        padding: 1.5rem;
        box-shadow: 0 2px 10px rgba(0,0,0,0.05);
        border: 1px solid #f0f0f0;
        margin-bottom: 1.5rem;
    }

    .finance-panel-header {
        font-size: 1.1rem;
        font-weight: 600;
        color: #1f2937;
        margin-bottom: 1rem;
        display: flex;
        align-items: center;
        gap: 0.5rem;
    }

    /* Balance general mejorado */
    .balance-grid {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
        gap: 1rem;
        margin: 1rem 0;
    }

    .balance-item {
        background: #f8f9fa;
        border-radius: 12px;
        padding: 1rem;
        text-align: center;
    }

    .balance-item.assets {
        background: linear-gradient(135deg, #e8f5e9 0%, #c8e6c9 100%);
        border: 1px solid #a5d6a7;
    }

    .balance-item.liabilities {
        background: linear-gradient(135deg, #ffebee 0%, #ffcdd2 100%);
        border: 1px solid #ef9a9a;
    }

    .balance-item.equity {
        background: linear-gradient(135deg, #e3f2fd 0%, #bbdefb 100%);
        border: 1px solid #90caf9;
    }

    /* Resumen ejecutivo */
    .summary-box {
        background: linear-gradient(135deg, #f5f7fa 0%, #e4e8ed 100%);
        border-radius: 12px;
        padding: 1.5rem;
        border-left: 4px solid #667eea;
        margin: 1rem 0;
    }

    /* Alertas personalizadas */
    .alert-warning {
        background: #fff3cd;
        border: 1px solid #ffc107;
        border-radius: 8px;
        padding: 1rem;
        color: #856404;
    }

    .alert-info {
        background: #d1ecf1;
        border: 1px solid #17a2b8;
        border-radius: 8px;
        padding: 1rem;
        color: #0c5460;
    }

    /* Tabla de transacciones mejorada */
    .transaction-table {
        border-radius: 12px;
        overflow: hidden;
    }

    /* Header decorativo */
    .app-header {
        background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
        color: white;
        padding: 2rem;
        border-radius: 16px;
        margin-bottom: 2rem;
        text-align: center;
    }

    .app-header h1 {
        margin: 0;
        font-size: 1.8rem;
    }

    .app-header p {
        margin: 0.5rem 0 0 0;
        opacity: 0.9;
    }
</style>
"""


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


def render_metric_card(label: str, value: float, card_type: str = "default", delta: Optional[float] = None):
    """Renderiza una tarjeta de métrica con estilo mejorado."""
    delta_html = ""
    if delta is not None:
        delta_color = "#059669" if delta >= 0 else "#dc2626"
        delta_icon = "+" if delta >= 0 else ""
        delta_html = f'<div style="color: {delta_color}; font-size: 0.85rem;">{delta_icon}{delta:,.2f}</div>'

    return f"""
    <div class="metric-card {card_type}">
        <div class="metric-label">{label}</div>
        <div class="metric-value">${value:,.2f}</div>
        {delta_html}
    </div>
    """


def render_progress_step(icon: str, text: str, status: str = "reading"):
    """Renderiza un paso de progreso."""
    return f"""
    <div class="pdf-progress-step">
        <div class="step-icon {status}">{icon}</div>
        <div>{text}</div>
    </div>
    """


def render_balance_summary(balance_df: pd.DataFrame, transactions_df: pd.DataFrame):
    """Renderiza un resumen visual del balance general."""

    # Calcular totales de activos y pasivos desde transacciones
    if transactions_df.empty:
        total_ingresos = 0
        total_gastos = 0
    else:
        total_ingresos = transactions_df[transactions_df["monto"] > 0]["monto"].sum()
        total_gastos = abs(transactions_df[transactions_df["monto"] < 0]["monto"].sum())

    balance_neto = total_ingresos - total_gastos

    col1, col2, col3, col4 = st.columns(4)

    with col1:
        st.markdown(render_metric_card("Total Ingresos", total_ingresos, "income"), unsafe_allow_html=True)

    with col2:
        st.markdown(render_metric_card("Total Gastos", total_gastos, "expense"), unsafe_allow_html=True)

    with col3:
        st.markdown(render_metric_card("Balance Neto", balance_neto, "balance"), unsafe_allow_html=True)

    with col4:
        # Tasa de ahorro
        tasa_ahorro = (balance_neto / total_ingresos * 100) if total_ingresos > 0 else 0
        st.markdown(f"""
        <div class="metric-card" style="background: linear-gradient(135deg, #8b5cf6 0%, #a855f7 100%);">
            <div class="metric-label">Tasa de Ahorro</div>
            <div class="metric-value">{tasa_ahorro:.1f}%</div>
        </div>
        """, unsafe_allow_html=True)


def render_financial_dashboard(transactions_df: pd.DataFrame, outputs: Dict[str, pd.DataFrame], mes_seleccionado: Optional[str] = None):
    """Renderiza el dashboard financiero completo."""

    if transactions_df.empty:
        st.info("No hay datos disponibles para mostrar el dashboard.")
        return

    # Filtrar por mes si se especifica
    if mes_seleccionado:
        mes_df = transactions_df[transactions_df["mes"] == mes_seleccionado]
    else:
        mes_df = transactions_df

    # Métricas principales del mes
    ingresos = mes_df.loc[mes_df["monto_base"] > 0, "monto_base"].sum()
    gastos = abs(mes_df.loc[mes_df["monto_base"] < 0, "monto_base"].sum())
    neto = ingresos - gastos
    num_transacciones = len(mes_df)

    st.markdown("### Resumen del Periodo")

    col1, col2, col3, col4 = st.columns(4)

    with col1:
        st.markdown(render_metric_card("Ingresos", ingresos, "income"), unsafe_allow_html=True)

    with col2:
        st.markdown(render_metric_card("Gastos", gastos, "expense"), unsafe_allow_html=True)

    with col3:
        st.markdown(render_metric_card("Balance", neto, "balance"), unsafe_allow_html=True)

    with col4:
        st.markdown(f"""
        <div class="metric-card">
            <div class="metric-label">Transacciones</div>
            <div class="metric-value">{num_transacciones}</div>
        </div>
        """, unsafe_allow_html=True)

    # Gráficos lado a lado
    col_chart1, col_chart2 = st.columns(2)

    with col_chart1:
        st.markdown("#### Gastos por Categoria")
        pnl_data = outputs.get("PnL_Mensual", pd.DataFrame())
        if not pnl_data.empty:
            if mes_seleccionado:
                pnl_filtered = pnl_data[pnl_data["mes"] == mes_seleccionado]
            else:
                pnl_filtered = pnl_data

            if not pnl_filtered.empty:
                # Solo gastos (montos negativos)
                gastos_cat = pnl_filtered[pnl_filtered["monto_base"] < 0].copy()
                if not gastos_cat.empty:
                    gastos_cat["monto_abs"] = gastos_cat["monto_base"].abs()
                    chart_data = gastos_cat.groupby("categoria")["monto_abs"].sum().sort_values(ascending=True).tail(10)
                    st.bar_chart(chart_data)
                else:
                    st.info("No hay gastos en este periodo.")
            else:
                st.info("No hay datos de PnL para el periodo seleccionado.")
        else:
            st.info("No hay datos de PnL disponibles.")

    with col_chart2:
        st.markdown("#### Ingresos por Categoria")
        if not pnl_data.empty:
            if mes_seleccionado:
                pnl_filtered = pnl_data[pnl_data["mes"] == mes_seleccionado]
            else:
                pnl_filtered = pnl_data

            if not pnl_filtered.empty:
                # Solo ingresos (montos positivos)
                ingresos_cat = pnl_filtered[pnl_filtered["monto_base"] > 0].copy()
                if not ingresos_cat.empty:
                    chart_data = ingresos_cat.groupby("categoria")["monto_base"].sum().sort_values(ascending=True).tail(10)
                    st.bar_chart(chart_data)
                else:
                    st.info("No hay ingresos en este periodo.")
            else:
                st.info("No hay datos de PnL para el periodo seleccionado.")

    # Cashflow a lo largo del tiempo
    st.markdown("#### Evolucion del Cashflow")
    cashflow_data = outputs.get("Cashflow_Mensual", pd.DataFrame())
    if not cashflow_data.empty and "mes" in cashflow_data.columns:
        cashflow_pivot = cashflow_data.pivot_table(
            index="mes",
            values="monto_base",
            aggfunc="sum"
        ).sort_index()
        if not cashflow_pivot.empty:
            st.line_chart(cashflow_pivot)
        else:
            st.info("No hay datos de cashflow.")
    else:
        st.info("No hay datos de cashflow disponibles.")


def render_pending_review(pendientes_df: pd.DataFrame):
    """Renderiza las transacciones pendientes de revision con mejor formato."""

    if pendientes_df.empty:
        st.success("No hay transacciones pendientes de revision. Todas las categorias tienen alta confianza.")
        return

    num_pendientes = len(pendientes_df)

    st.markdown(f"""
    <div class="alert-warning">
        <strong>Atencion:</strong> Hay {num_pendientes} transacciones con confianza baja que requieren revision manual.
    </div>
    """, unsafe_allow_html=True)

    # Mostrar estadísticas de pendientes
    col1, col2, col3 = st.columns(3)

    with col1:
        confianza_promedio = pendientes_df["confianza"].mean() if "confianza" in pendientes_df.columns else 0
        st.metric("Confianza Promedio", f"{confianza_promedio:.1%}")

    with col2:
        monto_total = pendientes_df["monto"].sum() if "monto" in pendientes_df.columns else 0
        st.metric("Monto Total", f"${monto_total:,.2f}")

    with col3:
        st.metric("Transacciones", num_pendientes)

    # Tabla con formato condicional
    st.dataframe(
        pendientes_df,
        use_container_width=True,
        column_config={
            "confianza": st.column_config.ProgressColumn(
                "Confianza",
                help="Nivel de confianza de la categoria asignada",
                min_value=0,
                max_value=1,
                format="%.2f",
            ),
            "monto": st.column_config.NumberColumn(
                "Monto",
                format="$%.2f",
            ),
            "fecha": st.column_config.DateColumn(
                "Fecha",
                format="YYYY-MM-DD",
            ),
        }
    )


def render_documents_summary(metas: List, duplicated_docs: List[Dict[str, str]]):
    """Renderiza un resumen de los documentos procesados."""

    if not metas:
        st.info("No hay documentos procesados.")
        return

    # Estadísticas de documentos
    total_docs = len(metas)
    docs_activos = sum(1 for m in metas if m.status == "Activo")
    docs_duplicados = sum(1 for m in metas if m.status == "Duplicado")

    col1, col2, col3 = st.columns(3)

    with col1:
        st.metric("Total Documentos", total_docs)
    with col2:
        st.metric("Documentos Activos", docs_activos)
    with col3:
        st.metric("Duplicados Detectados", docs_duplicados)

    # Tabla de documentos
    documentos_df = pd.DataFrame([{
        "Archivo": os.path.basename(m.path),
        "Institucion": m.institution,
        "Producto": m.product,
        "Moneda": m.currency or "N/A",
        "Periodo": m.period or "N/A",
        "Fecha Corte": m.statement_date or "N/A",
        "Tipo": m.doc_type,
        "Estado": m.status,
    } for m in metas])

    st.dataframe(
        documentos_df,
        use_container_width=True,
        column_config={
            "Estado": st.column_config.TextColumn(
                "Estado",
                help="Estado del documento",
            ),
        }
    )

    if duplicated_docs:
        with st.expander(f"Ver {len(duplicated_docs)} documentos duplicados"):
            st.dataframe(pd.DataFrame(duplicated_docs), use_container_width=True)


def create_progress_callback(status_container, progress_bar, log_container):
    """Crea un callback mejorado para el progreso del procesamiento de PDFs."""

    logs_preview: List[str] = []
    progress_state = {
        "file_index": 0,
        "total_files": 1,
        "page": 0,
        "total_pages": 0,
        "current_file": "",
    }

    def progress_callback(payload: Dict[str, object]) -> None:
        event = payload.get("event")

        if event == "file_start":
            progress_state["file_index"] = int(payload.get("index") or 0)
            progress_state["total_files"] = int(payload.get("total") or 1)
            progress_state["page"] = 0
            progress_state["total_pages"] = 0
            progress_state["current_file"] = payload.get("filename", "")
            logs_preview.append(
                f"Procesando archivo {progress_state['file_index']}/{progress_state['total_files']}: "
                f"**{progress_state['current_file']}**"
            )

        elif event == "pdf_text_page":
            progress_state["page"] = int(payload.get("page") or 0)
            progress_state["total_pages"] = int(payload.get("total_pages") or 0)
            logs_preview.append(
                f"  Leyendo pagina {progress_state['page']}/{progress_state['total_pages']}"
            )

        elif event == "pdf_text_gemini":
            logs_preview.append(
                f"  Aplicando OCR con IA..."
            )

        elif event == "pdf_transactions_page":
            progress_state["page"] = int(payload.get("page") or 0)
            progress_state["total_pages"] = int(payload.get("total_pages") or 0)
            rows = int(payload.get("rows") or 0)
            if rows > 0:
                logs_preview.append(
                    f"  +{rows} transacciones encontradas en pagina {progress_state['page']}"
                )

        elif event == "file_error":
            error_msg = payload.get("error", "Error desconocido")
            logs_preview.append(
                f"  Error: {error_msg}"
            )

        elif event == "file_end":
            logs_preview.append(
                f"  Completado: {payload.get('filename')}"
            )

        # Calcular progreso
        total_files = max(progress_state["total_files"], 1)
        if event == "file_end":
            progress_value = progress_state["file_index"] / total_files
        elif progress_state["total_pages"]:
            file_progress = progress_state["page"] / progress_state["total_pages"]
            progress_value = (progress_state["file_index"] - 1 + file_progress) / total_files
        else:
            progress_value = (progress_state["file_index"] - 1) / total_files

        progress_bar.progress(min(max(progress_value, 0.0), 1.0))

        # Mostrar últimos logs
        if logs_preview:
            log_text = "\n".join(logs_preview[-8:])
            log_container.markdown(f"```\n{log_text}\n```")

    return progress_callback


# Configuración de la página
st.set_page_config(
    page_title="Control Financiero Familiar",
    page_icon="",
    layout="wide",
)

# Inyectar CSS personalizado
st.markdown(CUSTOM_CSS, unsafe_allow_html=True)

if "authenticated" not in st.session_state:
    st.session_state["authenticated"] = False
if "processed_hashes" not in st.session_state:
    st.session_state["processed_hashes"] = set()

if not st.session_state["authenticated"]:
    with st.sidebar:
        render_login()

    # Header decorativo para login
    st.markdown("""
    <div class="app-header">
        <h1>Control Financiero Familiar</h1>
        <p>Consolida y analiza tus finanzas en un solo lugar</p>
    </div>
    """, unsafe_allow_html=True)

    st.info("Inicia sesion para acceder a la consola financiera.")
    st.stop()

# Header principal
st.markdown("""
<div class="app-header">
    <h1>Control Financiero Familiar</h1>
    <p>Consolida y analiza tus finanzas familiares en un solo panel</p>
</div>
""", unsafe_allow_html=True)

with st.sidebar:
    menu_option = st.radio(
        "Menu Principal",
        options=["Carga de Documentos", "Transacciones", "Configuracion"],
        index=0,
    )

    st.divider()
    st.header("Configuracion IA")
    use_ai = st.toggle("Usar IA para categorizar", value=True)
    ai_provider = st.selectbox("Proveedor IA", options=["OpenAI", "Gemini"], index=0)
    default_key = get_runtime_secret("OPENAI_API_KEY", "")
    api_key = st.text_input("OPENAI_API_KEY", value=default_key, type="password")
    model = st.text_input(
        "Modelo OpenAI",
        value=get_runtime_secret("OPENAI_MODEL", "gpt-4o-mini"),
    )

    st.divider()
    st.subheader("OCR con IA")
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
    st.subheader("Validacion con IA")
    use_ai_validation = st.toggle("Validar transacciones con IA", value=True)
    use_ai_extraction = st.toggle(
        "Extraer transacciones con IA",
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
        help="Correo del usuario a delegar (requiere delegacion de dominio en Google Workspace).",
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
    st.subheader("Validacion Drive")
    if st.button("Validar conexion con Drive", key="drive_validate"):
        if not drive_enabled:
            st.warning("Activa la sincronizacion para validar la conexion.")
        else:
            with st.spinner("Validando conexion con Google Drive..."):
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
        "Entiendo que se borraran la BD local, el historico y la BD en Drive.",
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
        st.success("Informacion local reiniciada. Ya puedes empezar de cero.")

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
                drive_status_placeholder.info("No hay BD en Drive. Se creara una nueva.")
            st.session_state["drive_db_ready"] = True
elif not drive_enabled:
    st.session_state.pop("drive_db_ready", None)
    st.subheader("Historico")
    guardar_historico = st.toggle("Guardar en historico", value=True)
    mostrar_historico = st.toggle("Mostrar historico", value=True)
    mostrar_progreso_pdf = st.toggle("Mostrar lectura de PDF", value=True)

sync_drive_db(
    drive_enabled=drive_enabled,
    drive_config=drive_config,
    local_db_path=local_db_path,
    drive_status_placeholder=drive_status_placeholder,
)

# ==================== PAGINA DE CARGA ====================
if menu_option == "Carga de Documentos":
    st.markdown("### Cargar Documentos Financieros")
    st.markdown("Sube archivos PDF, CSV o Excel con estados de cuenta para procesarlos automaticamente.")

    uploaded_files = st.file_uploader(
        "Arrastra o selecciona archivos",
        type=["pdf", "csv", "xls", "xlsx"],
        accept_multiple_files=True,
        help="Formatos soportados: PDF, CSV, XLS, XLSX",
    )

    if uploaded_files:
        # Detección de duplicados
        hashes = hash_uploaded_files(uploaded_files)
        duplicate_groups = [
            {"hash": digest, "archivos": ", ".join(names), "cantidad": len(names)}
            for digest, names in hashes.items()
            if len(names) > 1
        ]

        if duplicate_groups:
            st.warning(f"Se detectaron {len(duplicate_groups)} grupos de archivos duplicados.")
            with st.expander("Ver archivos duplicados"):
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

        if st.button("Procesar y Analizar Archivos", type="primary"):
            # Contenedores para progreso
            status_container = st.status("Procesando documentos...", expanded=True)
            progress_bar = st.progress(0.0)
            log_container = st.empty()

            progress_callback = create_progress_callback(status_container, progress_bar, log_container)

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
                status_container.update(label="Procesamiento completado", state="complete", expanded=False)

                st.session_state["processed_hashes"] = processed_hashes.union(new_hashes)

                outputs = build_outputs(transactions, metas)
                summary = generate_summary(transactions)

                # Resumen ejecutivo
                st.markdown("---")
                st.markdown("### Resumen Ejecutivo")
                st.markdown(f"""
                <div class="summary-box">
                    <pre>{summary}</pre>
                </div>
                """, unsafe_allow_html=True)

                # Guardar en Drive si está habilitado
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

                # Dashboard financiero
                st.markdown("---")
                st.markdown("### Estado Financiero")

                transactions_df = outputs["Transacciones"].copy()

                if not transactions_df.empty:
                    # Selector de mes
                    transactions_df["mes"] = transactions_df["fecha"].astype(str).str.slice(0, 7)
                    meses = sorted(transactions_df["mes"].dropna().unique())

                    if meses:
                        col_filter1, col_filter2 = st.columns([1, 3])
                        with col_filter1:
                            mes_seleccionado = st.selectbox(
                                "Seleccionar Mes",
                                options=["Todos"] + list(meses),
                                index=len(meses) if meses else 0,
                            )

                        mes_filtro = None if mes_seleccionado == "Todos" else mes_seleccionado

                        # Renderizar dashboard
                        render_financial_dashboard(transactions_df, outputs, mes_filtro)
                    else:
                        st.info("No hay meses disponibles para analizar.")
                else:
                    st.info("No hay transacciones disponibles para mostrar.")

                # Balance General
                st.markdown("---")
                st.markdown("### Balance General")
                render_balance_summary(outputs["Balance_Mensual"], transactions_df)

                # Transacciones editables
                st.markdown("---")
                st.markdown("### Detalle de Transacciones")

                if not transactions_df.empty:
                    transactions_df["Eliminar"] = False
                    editable_transactions = st.data_editor(
                        transactions_df,
                        use_container_width=True,
                        num_rows="dynamic",
                        column_config={
                            "Eliminar": st.column_config.CheckboxColumn(
                                "Eliminar",
                                help="Marca para excluir la transaccion del analisis.",
                            ),
                            "monto": st.column_config.NumberColumn(
                                "Monto",
                                format="$%.2f",
                            ),
                            "confianza": st.column_config.ProgressColumn(
                                "Confianza",
                                min_value=0,
                                max_value=1,
                                format="%.2f",
                            ),
                        },
                    )

                # Pendientes de revisión
                st.markdown("---")
                st.markdown("### Transacciones Pendientes de Revision")
                render_pending_review(outputs["PendientesRevision"])

                # Documentos procesados
                st.markdown("---")
                st.markdown("### Documentos Procesados")
                render_documents_summary(metas, duplicated_docs)

                # Errores
                if logs:
                    st.markdown("---")
                    with st.expander(f"Ver {len(logs)} errores de procesamiento"):
                        st.dataframe(pd.DataFrame(logs), use_container_width=True)

                # Guardar historico
                if guardar_historico:
                    historico = save_history(transactions, metas)
                    st.success(
                        f"Historico actualizado: "
                        f"{historico['transacciones']} transacciones, "
                        f"{historico['documentos']} documentos."
                    )

                # Botones de descarga
                st.markdown("---")
                col_dl1, col_dl2 = st.columns(2)

                with col_dl1:
                    with open(output_path, "rb") as handle:
                        st.download_button(
                            "Descargar Excel",
                            data=handle.read(),
                            file_name="EstadoFinanciero.xlsx",
                            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        )

                with col_dl2:
                    if drive_enabled and os.path.exists(local_db_path):
                        with open(local_db_path, "rb") as handle:
                            st.download_button(
                                "Descargar BD (SQLite)",
                                data=handle.read(),
                                file_name=drive_config.db_name,
                                mime="application/x-sqlite3",
                            )
    else:
        st.info("Carga al menos un archivo para comenzar el analisis.")

# ==================== PAGINA DE TRANSACCIONES ====================
if menu_option == "Transacciones":
    st.markdown("### Consulta de Transacciones")
    st.caption("Explora y filtra todas las transacciones registradas en la base de datos.")

    transactions_db = load_transactions_db(local_db_path)

    if transactions_db.empty:
        st.info("Todavia no hay transacciones cargadas en la BD.")
        if mostrar_historico:
            st.caption("Buscando en el historico local...")
            historico_df = load_history()
            if historico_df.empty:
                st.info("No hay historico disponible aun.")
            else:
                st.dataframe(historico_df, use_container_width=True)
    else:
        transactions_db["fecha"] = pd.to_datetime(transactions_db["fecha"], errors="coerce")
        transactions_db["mes"] = transactions_db["fecha"].dt.strftime("%Y-%m")
        min_date = transactions_db["fecha"].min()
        max_date = transactions_db["fecha"].max()

        # Filtros mejorados
        st.markdown("#### Filtros")
        col_a, col_b, col_c, col_d = st.columns([2, 1, 1, 1])

        with col_a:
            rango = st.date_input(
                "Rango de fechas",
                value=(
                    min_date.date() if pd.notna(min_date) else None,
                    max_date.date() if pd.notna(max_date) else None,
                ),
            )

        with col_b:
            texto = st.text_input("Buscar descripcion", value="")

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

        with col_d:
            categorias = (
                sorted(transactions_db["categoria"].dropna().unique())
                if "categoria" in transactions_db.columns
                else []
            )
            categorias_seleccionadas = st.multiselect(
                "Categorias",
                options=categorias,
                default=[],
            )

        meses_disponibles = sorted(transactions_db["mes"].dropna().unique())
        meses_seleccionados = st.multiselect(
            "Meses disponibles",
            options=meses_disponibles,
            default=meses_disponibles,
        )

        # Aplicar filtros
        filtered = transactions_db.copy()

        if isinstance(rango, tuple) and len(rango) == 2 and all(rango):
            filtered = filtered[
                (filtered["fecha"] >= pd.to_datetime(rango[0]))
                & (filtered["fecha"] <= pd.to_datetime(rango[1]))
            ]

        if meses_seleccionados:
            filtered = filtered[filtered["mes"].isin(meses_seleccionados)]

        if monedas_seleccionadas:
            filtered = filtered[filtered["moneda"].isin(monedas_seleccionadas)]

        if categorias_seleccionadas:
            filtered = filtered[filtered["categoria"].isin(categorias_seleccionadas)]

        if texto:
            filtered = filtered[
                filtered["descripcion"].str.contains(texto, case=False, na=False)
            ]

        # Mostrar resumen
        st.markdown("---")

        col1, col2, col3, col4 = st.columns(4)

        with col1:
            st.metric("Transacciones", filtered.shape[0])

        with col2:
            total_ingresos = filtered[filtered["monto"] > 0]["monto"].sum()
            st.metric("Ingresos", f"${total_ingresos:,.2f}")

        with col3:
            total_gastos = abs(filtered[filtered["monto"] < 0]["monto"].sum())
            st.metric("Gastos", f"${total_gastos:,.2f}")

        with col4:
            neto = total_ingresos - total_gastos
            st.metric("Neto", f"${neto:,.2f}")

        # Tabla de transacciones
        st.markdown("---")
        st.dataframe(
            filtered,
            use_container_width=True,
            column_config={
                "monto": st.column_config.NumberColumn(
                    "Monto",
                    format="$%.2f",
                ),
                "fecha": st.column_config.DateColumn(
                    "Fecha",
                    format="YYYY-MM-DD",
                ),
                "confianza": st.column_config.ProgressColumn(
                    "Confianza",
                    min_value=0,
                    max_value=1,
                    format="%.2f",
                ),
            }
        )

# ==================== PAGINA DE CONFIGURACION ====================
if menu_option == "Configuracion":
    st.markdown("### Configuracion")
    st.caption("Administra usuarios, secrets y sincronizacion desde esta consola.")

    tab_usuarios, tab_secrets, tab_sync = st.tabs(
        ["Usuarios", "Secrets", "Sincronizacion"]
    )

    with tab_usuarios:
        st.subheader("Gestion de Usuarios")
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
        st.subheader("Secrets de la aplicacion")
        st.caption("Estos valores se guardan en la base local de configuracion.")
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
            gemini_model_cfg = st.text_input(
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
            limpiar_vacios = st.checkbox("Eliminar secrets que queden vacios", value=False)
            guardar = st.form_submit_button("Guardar secrets")

            if guardar:
                updates = {
                    "OPENAI_API_KEY": openai_key,
                    "OPENAI_MODEL": openai_model,
                    "GEMINI_API_KEY": gemini_key,
                    "GEMINI_MODEL": gemini_model_cfg,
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
        st.subheader("Sincronizacion bajo demanda")
        st.caption("Forza la sincronizacion de la base local con Google Drive.")

        if drive_enabled:
            if st.button("Sincronizar ahora", type="primary"):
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
