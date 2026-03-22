"""
Control Financiero Familiar - Interfaz Principal
Diseño moderno con tema oscuro/claro y componentes interactivos.
"""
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

from wealth_tracker import (
    SUPPORTED_ACCOUNT_TYPES,
    SUPPORTED_BACKUP_PROVIDERS,
    SUPPORTED_CURRENCIES,
    add_account,
    create_backup_snapshot,
    get_backup_settings,
    get_migration_checklist,
    get_profile,
    get_summary,
    init_wealth_db,
    list_accounts,
    list_backup_runs,
    list_fx_rates,
    update_backup_settings,
    update_profile,
    upsert_fx_rate,
)


DEFAULT_USERNAME = "aangeles"
DEFAULT_PASSWORD = "123angeles"

# ============================================================================
# TEMA Y ESTILOS GLOBALES
# ============================================================================

THEME_CSS = """
<style>
    /* === RESET Y BASE === */
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700&display=swap');

    .stApp {
        font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
    }

    /* Ocultar elementos por defecto de Streamlit */
    #MainMenu {visibility: hidden;}
    footer {visibility: hidden;}
    header {visibility: hidden;}

    /* === COLORES DEL TEMA === */
    :root {
        --primary: #6366f1;
        --primary-dark: #4f46e5;
        --primary-light: #818cf8;
        --success: #10b981;
        --success-light: #34d399;
        --warning: #f59e0b;
        --danger: #ef4444;
        --danger-light: #f87171;
        --info: #3b82f6;

        --bg-dark: #0f172a;
        --bg-card: #1e293b;
        --bg-card-hover: #334155;
        --text-primary: #f1f5f9;
        --text-secondary: #94a3b8;
        --text-muted: #64748b;
        --border: #334155;

        --gradient-1: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
        --gradient-2: linear-gradient(135deg, #f093fb 0%, #f5576c 100%);
        --gradient-3: linear-gradient(135deg, #4facfe 0%, #00f2fe 100%);
        --gradient-4: linear-gradient(135deg, #43e97b 0%, #38f9d7 100%);
        --gradient-5: linear-gradient(135deg, #fa709a 0%, #fee140 100%);
    }

    /* === CONTENEDOR PRINCIPAL === */
    .main .block-container {
        padding: 2rem 3rem;
        max-width: 1400px;
    }

    /* === SIDEBAR PERSONALIZADO === */
    section[data-testid="stSidebar"] {
        background: linear-gradient(180deg, #1e1e2e 0%, #2d2d44 100%);
        border-right: 1px solid rgba(255,255,255,0.1);
    }

    section[data-testid="stSidebar"] .stRadio > label {
        color: #e2e8f0 !important;
    }

    section[data-testid="stSidebar"] .stSelectbox label,
    section[data-testid="stSidebar"] .stTextInput label {
        color: #cbd5e1 !important;
    }

    /* === CARDS Y PANELES === */
    .glass-card {
        background: rgba(30, 41, 59, 0.7);
        backdrop-filter: blur(20px);
        border: 1px solid rgba(255, 255, 255, 0.1);
        border-radius: 20px;
        padding: 1.5rem;
        margin-bottom: 1rem;
        box-shadow: 0 8px 32px rgba(0, 0, 0, 0.3);
    }

    .stat-card {
        background: linear-gradient(145deg, #1e293b 0%, #0f172a 100%);
        border: 1px solid rgba(99, 102, 241, 0.2);
        border-radius: 16px;
        padding: 1.25rem;
        position: relative;
        overflow: hidden;
        transition: all 0.3s ease;
    }

    .stat-card::before {
        content: '';
        position: absolute;
        top: 0;
        left: 0;
        right: 0;
        height: 3px;
        background: var(--gradient-1);
    }

    .stat-card:hover {
        transform: translateY(-2px);
        box-shadow: 0 12px 40px rgba(99, 102, 241, 0.15);
    }

    .stat-card.income::before { background: var(--gradient-4); }
    .stat-card.expense::before { background: var(--gradient-2); }
    .stat-card.balance::before { background: var(--gradient-3); }
    .stat-card.savings::before { background: var(--gradient-5); }

    .stat-label {
        font-size: 0.75rem;
        font-weight: 500;
        text-transform: uppercase;
        letter-spacing: 0.05em;
        color: #94a3b8;
        margin-bottom: 0.5rem;
    }

    .stat-value {
        font-size: 1.75rem;
        font-weight: 700;
        color: #f1f5f9;
        line-height: 1.2;
    }

    .stat-value.income { color: #34d399; }
    .stat-value.expense { color: #f87171; }
    .stat-value.balance { color: #60a5fa; }
    .stat-value.savings { color: #fbbf24; }

    .stat-change {
        font-size: 0.8rem;
        margin-top: 0.5rem;
        display: flex;
        align-items: center;
        gap: 0.25rem;
    }

    .stat-change.positive { color: #34d399; }
    .stat-change.negative { color: #f87171; }

    /* === HERO HEADER === */
    .hero-section {
        background: linear-gradient(135deg, #1e1e2e 0%, #2d2d44 50%, #1e1e2e 100%);
        border-radius: 24px;
        padding: 3rem;
        margin-bottom: 2rem;
        position: relative;
        overflow: hidden;
        border: 1px solid rgba(99, 102, 241, 0.2);
    }

    .hero-section::before {
        content: '';
        position: absolute;
        top: -50%;
        right: -20%;
        width: 60%;
        height: 200%;
        background: radial-gradient(ellipse, rgba(99, 102, 241, 0.15) 0%, transparent 70%);
        pointer-events: none;
    }

    .hero-title {
        font-size: 2.5rem;
        font-weight: 700;
        background: linear-gradient(135deg, #f1f5f9 0%, #94a3b8 100%);
        -webkit-background-clip: text;
        -webkit-text-fill-color: transparent;
        background-clip: text;
        margin-bottom: 0.5rem;
    }

    .hero-subtitle {
        font-size: 1.1rem;
        color: #94a3b8;
        max-width: 600px;
    }

    /* === NAVEGACION POR TABS === */
    .nav-tabs {
        display: flex;
        gap: 0.5rem;
        background: rgba(15, 23, 42, 0.6);
        padding: 0.5rem;
        border-radius: 16px;
        margin-bottom: 2rem;
        border: 1px solid rgba(255, 255, 255, 0.05);
    }

    .nav-tab {
        padding: 0.75rem 1.5rem;
        border-radius: 12px;
        font-weight: 500;
        color: #94a3b8;
        cursor: pointer;
        transition: all 0.2s ease;
        border: none;
        background: transparent;
    }

    .nav-tab:hover {
        background: rgba(99, 102, 241, 0.1);
        color: #e2e8f0;
    }

    .nav-tab.active {
        background: var(--gradient-1);
        color: white;
        box-shadow: 0 4px 15px rgba(99, 102, 241, 0.3);
    }

    /* === PROGRESS BAR PERSONALIZADO === */
    .custom-progress {
        background: rgba(30, 41, 59, 0.8);
        border-radius: 12px;
        padding: 1.5rem;
        border: 1px solid rgba(255, 255, 255, 0.1);
    }

    .progress-header {
        display: flex;
        justify-content: space-between;
        align-items: center;
        margin-bottom: 1rem;
    }

    .progress-title {
        font-weight: 600;
        color: #f1f5f9;
        display: flex;
        align-items: center;
        gap: 0.5rem;
    }

    .progress-percentage {
        font-size: 0.9rem;
        color: #6366f1;
        font-weight: 600;
    }

    .progress-bar-container {
        height: 8px;
        background: rgba(99, 102, 241, 0.2);
        border-radius: 4px;
        overflow: hidden;
    }

    .progress-bar-fill {
        height: 100%;
        background: var(--gradient-1);
        border-radius: 4px;
        transition: width 0.3s ease;
    }

    .progress-log {
        margin-top: 1rem;
        padding: 1rem;
        background: rgba(15, 23, 42, 0.6);
        border-radius: 8px;
        font-family: 'Fira Code', monospace;
        font-size: 0.8rem;
        color: #94a3b8;
        max-height: 200px;
        overflow-y: auto;
    }

    .log-entry {
        padding: 0.25rem 0;
        border-bottom: 1px solid rgba(255, 255, 255, 0.05);
    }

    .log-entry:last-child {
        border-bottom: none;
    }

    .log-entry.success { color: #34d399; }
    .log-entry.warning { color: #fbbf24; }
    .log-entry.error { color: #f87171; }
    .log-entry.info { color: #60a5fa; }

    /* === FILE UPLOADER === */
    .upload-zone {
        background: linear-gradient(145deg, rgba(30, 41, 59, 0.5) 0%, rgba(15, 23, 42, 0.5) 100%);
        border: 2px dashed rgba(99, 102, 241, 0.4);
        border-radius: 20px;
        padding: 3rem;
        text-align: center;
        transition: all 0.3s ease;
        cursor: pointer;
    }

    .upload-zone:hover {
        border-color: #6366f1;
        background: rgba(99, 102, 241, 0.05);
    }

    .upload-icon {
        font-size: 3rem;
        margin-bottom: 1rem;
    }

    .upload-text {
        color: #94a3b8;
        font-size: 1rem;
    }

    .upload-hint {
        color: #64748b;
        font-size: 0.85rem;
        margin-top: 0.5rem;
    }

    /* === TABLAS === */
    .styled-table {
        width: 100%;
        border-collapse: separate;
        border-spacing: 0;
        background: rgba(30, 41, 59, 0.5);
        border-radius: 16px;
        overflow: hidden;
    }

    .styled-table th {
        background: rgba(99, 102, 241, 0.1);
        color: #e2e8f0;
        font-weight: 600;
        text-transform: uppercase;
        font-size: 0.75rem;
        letter-spacing: 0.05em;
        padding: 1rem;
        text-align: left;
        border-bottom: 1px solid rgba(255, 255, 255, 0.1);
    }

    .styled-table td {
        padding: 1rem;
        color: #cbd5e1;
        border-bottom: 1px solid rgba(255, 255, 255, 0.05);
    }

    .styled-table tr:hover td {
        background: rgba(99, 102, 241, 0.05);
    }

    /* === CHARTS CONTAINER === */
    .chart-container {
        background: rgba(30, 41, 59, 0.5);
        border: 1px solid rgba(255, 255, 255, 0.1);
        border-radius: 16px;
        padding: 1.5rem;
        margin-bottom: 1rem;
    }

    .chart-title {
        font-size: 1rem;
        font-weight: 600;
        color: #e2e8f0;
        margin-bottom: 1rem;
        display: flex;
        align-items: center;
        gap: 0.5rem;
    }

    /* === BADGES === */
    .badge {
        display: inline-flex;
        align-items: center;
        padding: 0.25rem 0.75rem;
        border-radius: 9999px;
        font-size: 0.75rem;
        font-weight: 500;
    }

    .badge-success {
        background: rgba(16, 185, 129, 0.2);
        color: #34d399;
    }

    .badge-warning {
        background: rgba(245, 158, 11, 0.2);
        color: #fbbf24;
    }

    .badge-danger {
        background: rgba(239, 68, 68, 0.2);
        color: #f87171;
    }

    .badge-info {
        background: rgba(59, 130, 246, 0.2);
        color: #60a5fa;
    }

    /* === ALERTS === */
    .alert {
        padding: 1rem 1.25rem;
        border-radius: 12px;
        display: flex;
        align-items: flex-start;
        gap: 0.75rem;
        margin-bottom: 1rem;
    }

    .alert-icon {
        font-size: 1.25rem;
        flex-shrink: 0;
    }

    .alert-content {
        flex: 1;
    }

    .alert-title {
        font-weight: 600;
        margin-bottom: 0.25rem;
    }

    .alert-success {
        background: rgba(16, 185, 129, 0.1);
        border: 1px solid rgba(16, 185, 129, 0.3);
        color: #34d399;
    }

    .alert-warning {
        background: rgba(245, 158, 11, 0.1);
        border: 1px solid rgba(245, 158, 11, 0.3);
        color: #fbbf24;
    }

    .alert-danger {
        background: rgba(239, 68, 68, 0.1);
        border: 1px solid rgba(239, 68, 68, 0.3);
        color: #f87171;
    }

    .alert-info {
        background: rgba(59, 130, 246, 0.1);
        border: 1px solid rgba(59, 130, 246, 0.3);
        color: #60a5fa;
    }

    /* === SUMMARY CARDS === */
    .summary-grid {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
        gap: 1rem;
        margin-bottom: 2rem;
    }

    .summary-card {
        background: linear-gradient(145deg, #1e293b 0%, #0f172a 100%);
        border-radius: 16px;
        padding: 1.5rem;
        border: 1px solid rgba(255, 255, 255, 0.1);
    }

    .summary-card-header {
        display: flex;
        justify-content: space-between;
        align-items: center;
        margin-bottom: 1rem;
    }

    .summary-card-title {
        font-size: 0.9rem;
        font-weight: 500;
        color: #94a3b8;
    }

    .summary-card-icon {
        width: 40px;
        height: 40px;
        border-radius: 10px;
        display: flex;
        align-items: center;
        justify-content: center;
        font-size: 1.25rem;
    }

    .summary-card-value {
        font-size: 1.75rem;
        font-weight: 700;
        color: #f1f5f9;
    }

    /* === SECTION HEADERS === */
    .section-header {
        display: flex;
        align-items: center;
        gap: 0.75rem;
        margin-bottom: 1.5rem;
        padding-bottom: 0.75rem;
        border-bottom: 1px solid rgba(255, 255, 255, 0.1);
    }

    .section-icon {
        width: 36px;
        height: 36px;
        border-radius: 10px;
        display: flex;
        align-items: center;
        justify-content: center;
        background: var(--gradient-1);
        font-size: 1rem;
    }

    .section-title {
        font-size: 1.25rem;
        font-weight: 600;
        color: #f1f5f9;
    }

    /* === DIVIDERS === */
    .divider {
        height: 1px;
        background: linear-gradient(90deg, transparent, rgba(99, 102, 241, 0.3), transparent);
        margin: 2rem 0;
    }

    /* === BUTTONS === */
    .btn-primary {
        background: var(--gradient-1);
        color: white;
        padding: 0.75rem 1.5rem;
        border-radius: 12px;
        border: none;
        font-weight: 600;
        cursor: pointer;
        transition: all 0.2s ease;
        box-shadow: 0 4px 15px rgba(99, 102, 241, 0.3);
    }

    .btn-primary:hover {
        transform: translateY(-2px);
        box-shadow: 0 6px 20px rgba(99, 102, 241, 0.4);
    }

    /* === LOGIN CARD === */
    .login-card {
        background: linear-gradient(145deg, #1e293b 0%, #0f172a 100%);
        border-radius: 24px;
        padding: 3rem;
        max-width: 400px;
        margin: 4rem auto;
        border: 1px solid rgba(99, 102, 241, 0.2);
        box-shadow: 0 20px 60px rgba(0, 0, 0, 0.4);
    }

    .login-header {
        text-align: center;
        margin-bottom: 2rem;
    }

    .login-logo {
        font-size: 3rem;
        margin-bottom: 1rem;
    }

    .login-title {
        font-size: 1.5rem;
        font-weight: 700;
        color: #f1f5f9;
        margin-bottom: 0.5rem;
    }

    .login-subtitle {
        color: #64748b;
        font-size: 0.9rem;
    }

    /* === ANIMATIONS === */
    @keyframes fadeIn {
        from { opacity: 0; transform: translateY(10px); }
        to { opacity: 1; transform: translateY(0); }
    }

    @keyframes pulse {
        0%, 100% { opacity: 1; }
        50% { opacity: 0.5; }
    }

    @keyframes slideIn {
        from { opacity: 0; transform: translateX(-20px); }
        to { opacity: 1; transform: translateX(0); }
    }

    .animate-fade-in {
        animation: fadeIn 0.5s ease forwards;
    }

    .animate-pulse {
        animation: pulse 2s ease-in-out infinite;
    }

    /* === RESPONSIVE === */
    @media (max-width: 768px) {
        .main .block-container {
            padding: 1rem;
        }

        .hero-title {
            font-size: 1.75rem;
        }

        .stat-value {
            font-size: 1.5rem;
        }

        .summary-grid {
            grid-template-columns: 1fr;
        }
    }
</style>
"""


# ============================================================================
# FUNCIONES AUXILIARES
# ============================================================================

def get_runtime_secret(name: str, default: str = "") -> str:
    stored = get_secret(name)
    if stored is not None and stored != "":
        return stored
    return os.getenv(name, default)


def hash_uploaded_files(uploaded_files: List) -> Dict[str, List[str]]:
    hashes: Dict[str, List[str]] = {}
    for uploaded in uploaded_files:
        digest = hashlib.sha256(uploaded.getbuffer().tobytes()).hexdigest()
        hashes.setdefault(digest, []).append(uploaded.name)
    return hashes


def hash_uploaded_file(file) -> str:
    return hashlib.sha256(file.getbuffer().tobytes()).hexdigest()


def build_drive_config() -> DriveConfig:
    return DriveConfig(
        folder_id=get_runtime_secret("GOOGLE_DRIVE_FOLDER_ID") or None,
        folder_name=get_runtime_secret("GOOGLE_DRIVE_FOLDER_NAME", "EstadoFinanciero"),
        db_name=get_runtime_secret("GOOGLE_DRIVE_DB_NAME", "EstadoFinanciero.sqlite"),
        shared_drive_id=get_runtime_secret("GOOGLE_DRIVE_SHARED_DRIVE_ID") or None,
        delegate_subject=get_runtime_secret("GOOGLE_DRIVE_DELEGATE_SUBJECT") or None,
    )


def get_local_db_path(drive_enabled: bool, drive_db_name: str) -> str:
    os.makedirs(HISTORY_DIR, exist_ok=True)
    return os.path.join(HISTORY_DIR, drive_db_name)


def table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    query = "SELECT name FROM sqlite_master WHERE type='table' AND name=?"
    return conn.execute(query, (table_name,)).fetchone() is not None


def load_transactions_db(db_path: str) -> pd.DataFrame:
    if not os.path.exists(db_path):
        return pd.DataFrame()
    with sqlite3.connect(db_path) as conn:
        if not table_exists(conn, "transacciones"):
            return pd.DataFrame()
        return pd.read_sql("SELECT * FROM transacciones", conn)


def parse_drive_timestamp(value: str) -> float:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return 0.0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def get_drive_service_and_folder(config: DriveConfig) -> tuple[Optional[object], Optional[str], str]:
    service, error = get_drive_service(config.delegate_subject)
    if error:
        return None, error, ""
    folder_id, error = resolve_folder_id(service, config)
    if error:
        return None, error, ""
    return service, None, folder_id or ""


# ============================================================================
# COMPONENTES DE UI
# ============================================================================

def render_hero():
    """Renderiza el header principal."""
    st.markdown("""
    <div class="hero-section animate-fade-in">
        <div class="hero-title">Control Financiero Familiar</div>
        <div class="hero-subtitle">
            Analiza, organiza y optimiza tus finanzas personales con inteligencia artificial.
            Sube tus estados de cuenta y obtiene insights automaticos.
        </div>
    </div>
    """, unsafe_allow_html=True)


def render_stat_card(label: str, value: str, card_type: str = "default", icon: str = ""):
    """Renderiza una tarjeta de estadistica."""
    return f"""
    <div class="stat-card {card_type}">
        <div class="stat-label">{icon} {label}</div>
        <div class="stat-value {card_type}">{value}</div>
    </div>
    """


def render_section_header(title: str, icon: str = ""):
    """Renderiza un header de seccion."""
    st.markdown(f"""
    <div class="section-header">
        <div class="section-icon">{icon}</div>
        <div class="section-title">{title}</div>
    </div>
    """, unsafe_allow_html=True)


def render_alert(message: str, alert_type: str = "info", title: str = ""):
    """Renderiza una alerta estilizada."""
    icons = {
        "success": "OK",
        "warning": "!",
        "danger": "X",
        "info": "i"
    }
    icon = icons.get(alert_type, "i")
    title_html = f'<div class="alert-title">{title}</div>' if title else ""

    st.markdown(f"""
    <div class="alert alert-{alert_type}">
        <div class="alert-icon">{icon}</div>
        <div class="alert-content">
            {title_html}
            <div>{message}</div>
        </div>
    </div>
    """, unsafe_allow_html=True)


def render_progress_panel(logs: List[str], progress: float):
    """Renderiza el panel de progreso de procesamiento."""
    progress_pct = int(progress * 100)

    log_entries = ""
    for log in logs[-8:]:
        log_class = "info"
        if "Error" in log or "error" in log:
            log_class = "error"
        elif "Completado" in log or "+" in log:
            log_class = "success"
        elif "OCR" in log or "IA" in log:
            log_class = "warning"
        log_entries += f'<div class="log-entry {log_class}">{log}</div>'

    st.markdown(f"""
    <div class="custom-progress">
        <div class="progress-header">
            <div class="progress-title">Procesando documentos...</div>
            <div class="progress-percentage">{progress_pct}%</div>
        </div>
        <div class="progress-bar-container">
            <div class="progress-bar-fill" style="width: {progress_pct}%"></div>
        </div>
        <div class="progress-log">
            {log_entries}
        </div>
    </div>
    """, unsafe_allow_html=True)


def render_financial_summary(transactions_df: pd.DataFrame, mes: Optional[str] = None):
    """Renderiza el resumen financiero con tarjetas."""

    if transactions_df.empty:
        render_alert("No hay transacciones para mostrar.", "info")
        return

    # Filtrar por mes si se especifica
    if mes and mes != "Todos":
        df = transactions_df[transactions_df["mes"] == mes]
    else:
        df = transactions_df

    if "monto_base" in df.columns:
        ingresos = df.loc[df["monto_base"] > 0, "monto_base"].sum()
        gastos = abs(df.loc[df["monto_base"] < 0, "monto_base"].sum())
    else:
        ingresos = df.loc[df["monto"] > 0, "monto"].sum()
        gastos = abs(df.loc[df["monto"] < 0, "monto"].sum())

    balance = ingresos - gastos
    tasa_ahorro = (balance / ingresos * 100) if ingresos > 0 else 0
    num_trans = len(df)

    col1, col2, col3, col4 = st.columns(4)

    with col1:
        st.markdown(render_stat_card("Ingresos", f"${ingresos:,.2f}", "income"), unsafe_allow_html=True)

    with col2:
        st.markdown(render_stat_card("Gastos", f"${gastos:,.2f}", "expense"), unsafe_allow_html=True)

    with col3:
        st.markdown(render_stat_card("Balance", f"${balance:,.2f}", "balance"), unsafe_allow_html=True)

    with col4:
        st.markdown(render_stat_card("Tasa Ahorro", f"{tasa_ahorro:.1f}%", "savings"), unsafe_allow_html=True)


def render_charts(outputs: Dict[str, pd.DataFrame], mes: Optional[str] = None):
    """Renderiza los graficos financieros."""

    col1, col2 = st.columns(2)

    with col1:
        st.markdown("""
        <div class="chart-container">
            <div class="chart-title">Gastos por Categoria</div>
        </div>
        """, unsafe_allow_html=True)

        pnl_data = outputs.get("PnL_Mensual", pd.DataFrame())
        if not pnl_data.empty:
            if mes and mes != "Todos":
                pnl_filtered = pnl_data[pnl_data["mes"] == mes]
            else:
                pnl_filtered = pnl_data

            gastos = pnl_filtered[pnl_filtered["monto_base"] < 0].copy()
            if not gastos.empty:
                gastos["monto_abs"] = gastos["monto_base"].abs()
                chart_data = gastos.groupby("categoria")["monto_abs"].sum().sort_values(ascending=True).tail(8)
                st.bar_chart(chart_data, use_container_width=True)
            else:
                st.info("Sin gastos en el periodo.")
        else:
            st.info("Sin datos disponibles.")

    with col2:
        st.markdown("""
        <div class="chart-container">
            <div class="chart-title">Evolucion Mensual</div>
        </div>
        """, unsafe_allow_html=True)

        cashflow = outputs.get("Cashflow_Mensual", pd.DataFrame())
        if not cashflow.empty and "mes" in cashflow.columns:
            pivot = cashflow.pivot_table(index="mes", values="monto_base", aggfunc="sum").sort_index()
            if not pivot.empty:
                st.line_chart(pivot, use_container_width=True)
            else:
                st.info("Sin datos de cashflow.")
        else:
            st.info("Sin datos disponibles.")


def render_transactions_table(df: pd.DataFrame):
    """Renderiza la tabla de transacciones con estilo."""

    if df.empty:
        render_alert("No hay transacciones para mostrar.", "info")
        return

    # Configurar columnas para mostrar
    display_cols = ["fecha", "descripcion", "monto", "categoria", "moneda"]
    available_cols = [c for c in display_cols if c in df.columns]

    st.dataframe(
        df[available_cols] if available_cols else df,
        use_container_width=True,
        height=400,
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
                format="%.0f%%",
            ),
        }
    )


def render_pending_review(pendientes_df: pd.DataFrame):
    """Renderiza la seccion de transacciones pendientes."""

    if pendientes_df.empty:
        render_alert("Todas las transacciones tienen alta confianza.", "success", "Sin pendientes")
        return

    num = len(pendientes_df)
    render_alert(
        f"Hay {num} transacciones que requieren revision manual por baja confianza en la categoria asignada.",
        "warning",
        "Revision requerida"
    )

    col1, col2, col3 = st.columns(3)
    with col1:
        avg_conf = pendientes_df["confianza"].mean() if "confianza" in pendientes_df.columns else 0
        st.metric("Confianza Promedio", f"{avg_conf:.0%}")
    with col2:
        total = pendientes_df["monto"].sum() if "monto" in pendientes_df.columns else 0
        st.metric("Monto Total", f"${total:,.2f}")
    with col3:
        st.metric("Transacciones", num)

    st.dataframe(pendientes_df, use_container_width=True, height=300)


def render_documents_panel(metas: List, duplicated_docs: List[Dict[str, str]]):
    """Renderiza el panel de documentos procesados."""

    if not metas:
        st.info("No hay documentos procesados.")
        return

    total = len(metas)
    activos = sum(1 for m in metas if m.status == "Activo")
    duplicados = len(duplicated_docs)

    col1, col2, col3 = st.columns(3)
    with col1:
        st.metric("Total Documentos", total)
    with col2:
        st.metric("Activos", activos)
    with col3:
        st.metric("Duplicados", duplicados)

    docs_data = [{
        "Archivo": os.path.basename(m.path),
        "Institucion": m.institution,
        "Tipo": m.doc_type,
        "Moneda": m.currency or "N/A",
        "Estado": m.status,
    } for m in metas]

    st.dataframe(pd.DataFrame(docs_data), use_container_width=True)


# ============================================================================
# FUNCIONES DE PROCESAMIENTO
# ============================================================================

def create_sqlite_db(
    db_path: str,
    outputs: Dict[str, pd.DataFrame],
    metas: List,
    duplicated_docs: List[Dict[str, str]],
    logs: List[Dict[str, str]],
) -> None:
    document_columns = [
        "path", "institution", "product", "last4", "currency",
        "period", "statement_date", "due_date", "holder",
        "doc_type", "status", "hash",
    ]
    documentos_df = pd.DataFrame([meta.__dict__ for meta in metas])
    if documentos_df.empty:
        documentos_df = pd.DataFrame(columns=document_columns)
    else:
        documentos_df = documentos_df.drop_duplicates(subset=["hash"])

    dup_df = pd.DataFrame(duplicated_docs) if duplicated_docs else pd.DataFrame(columns=["documento", "duplicado_de"])
    log_df = pd.DataFrame(logs) if logs else pd.DataFrame(columns=["archivo", "error"])

    with sqlite3.connect(db_path) as conn:
        outputs["Transacciones"].to_sql("transacciones", conn, if_exists="replace", index=False)
        outputs["PnL_Mensual"].to_sql("pnl_mensual", conn, if_exists="replace", index=False)
        outputs["Cashflow_Mensual"].to_sql("cashflow_mensual", conn, if_exists="replace", index=False)
        outputs["Balance_Mensual"].to_sql("balance_mensual", conn, if_exists="replace", index=False)
        outputs["PendientesRevision"].to_sql("pendientes_revision", conn, if_exists="replace", index=False)
        documentos_df.to_sql("documentos", conn, if_exists="replace", index=False)
        dup_df.to_sql("documentos_duplicados", conn, if_exists="replace", index=False)
        log_df.to_sql("logs", conn, if_exists="replace", index=False)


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
        service, resolved_folder_id, drive_config.db_name,
        shared_drive_id=drive_config.shared_drive_id,
    )
    if info_error:
        drive_status_placeholder.warning(info_error)
        return
    if not file_info:
        return

    remote_modified = parse_drive_timestamp(str(file_info.get("modifiedTime", "")))
    local_mtime = os.path.getmtime(local_db_path) if os.path.exists(local_db_path) else 0.0

    if remote_modified and remote_modified > local_mtime + 1:
        ok, download_error = download_file(service, file_info["id"], local_db_path)
        if ok:
            st.session_state["drive_last_remote_modified"] = remote_modified
            drive_status_placeholder.success("BD sincronizada desde Drive.")
        elif download_error:
            drive_status_placeholder.warning(download_error)
        return

    if local_mtime and local_mtime > (remote_modified or 0) + 1:
        last_upload = st.session_state.get("drive_last_uploaded_mtime", 0.0)
        if local_mtime > last_upload + 1:
            ok, upload_error = upload_file(
                service, resolved_folder_id, drive_config.db_name, local_db_path,
                shared_drive_id=drive_config.shared_drive_id,
                delegate_subject=drive_config.delegate_subject,
            )
            if ok:
                st.session_state["drive_last_uploaded_mtime"] = local_mtime
                drive_status_placeholder.success("BD sincronizada hacia Drive.")
            elif upload_error:
                drive_status_placeholder.warning(upload_error)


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
            new_transactions = history_transactions[~history_transactions["id"].isin(existing_ids)]

        if not new_transactions.empty:
            new_transactions.to_sql(
                "transacciones", conn,
                if_exists="append" if existing_ids else "replace",
                index=False,
            )

        documentos_df = pd.DataFrame([meta.__dict__ for meta in metas])
        if not documentos_df.empty:
            if table_exists(conn, "documentos"):
                existing_docs = pd.read_sql("SELECT * FROM documentos", conn)
                documentos_df = pd.concat([existing_docs, documentos_df], ignore_index=True)
            documentos_df = documentos_df.drop_duplicates(subset=["hash"])
            documentos_df.to_sql("documentos", conn, if_exists="replace", index=False)

        if duplicated_docs:
            pd.DataFrame(duplicated_docs).to_sql("documentos_duplicados", conn, if_exists="append", index=False)

        if logs:
            pd.DataFrame(logs).to_sql("logs", conn, if_exists="append", index=False)

    return {
        "transacciones": int(new_transactions.shape[0]) if not new_transactions.empty else 0,
        "documentos": int(documentos_df.shape[0]) if not documentos_df.empty else 0,
    }


# ============================================================================
# PAGINAS PRINCIPALES
# ============================================================================

def render_login_page():
    """Renderiza la pagina de login."""
    init_config_db()

    st.markdown("""
    <div class="login-card">
        <div class="login-header">
            <div class="login-logo">$</div>
            <div class="login-title">Control Financiero</div>
            <div class="login-subtitle">Inicia sesion para continuar</div>
        </div>
    </div>
    """, unsafe_allow_html=True)

    with st.form("login_form"):
        username = st.text_input("Usuario", placeholder="Tu usuario")
        password = st.text_input("Clave", type="password", placeholder="Tu clave")
        submitted = st.form_submit_button("Ingresar", use_container_width=True)

        if submitted:
            if get_user_count() > 0:
                if verify_user(username, password):
                    st.session_state["authenticated"] = True
                    st.session_state["auth_user"] = username
                    st.rerun()
                else:
                    st.error("Usuario o clave incorrectos.")
            else:
                if username == DEFAULT_USERNAME and password == DEFAULT_PASSWORD:
                    st.session_state["authenticated"] = True
                    st.session_state["auth_user"] = username
                    st.rerun()
                else:
                    st.error("Usuario o clave incorrectos.")

    st.caption("Usuario por defecto: aangeles / 123angeles")


def render_upload_page(local_db_path: str, drive_config: DriveConfig, drive_enabled: bool,
                       use_ai: bool, ai_provider: str, model: str, api_key: str,
                       gemini_api_key: str, gemini_model: str, use_ai_ocr: bool,
                       ocr_mode: str, use_ai_validation: bool, use_ai_extraction: bool,
                       drive_status_placeholder, guardar_historico: bool):
    """Renderiza la pagina de carga de documentos."""

    render_section_header("Cargar Documentos", "$")

    st.markdown("""
    <div class="upload-zone">
        <div class="upload-icon">+</div>
        <div class="upload-text">Arrastra tus archivos aqui o haz clic para seleccionar</div>
        <div class="upload-hint">Formatos soportados: PDF, CSV, XLS, XLSX</div>
    </div>
    """, unsafe_allow_html=True)

    uploaded_files = st.file_uploader(
        "Seleccionar archivos",
        type=["pdf", "csv", "xls", "xlsx"],
        accept_multiple_files=True,
        label_visibility="collapsed",
    )

    if uploaded_files:
        # Detectar duplicados
        hashes = hash_uploaded_files(uploaded_files)
        duplicates = [names for names in hashes.values() if len(names) > 1]

        if duplicates:
            render_alert(f"Se detectaron {len(duplicates)} grupos de archivos duplicados.", "warning")
        else:
            render_alert(f"{len(uploaded_files)} archivos listos para procesar.", "success")

        st.markdown("<div class='divider'></div>", unsafe_allow_html=True)

        if st.button("Procesar Archivos", type="primary", use_container_width=True):

            # Contenedores de progreso
            progress_container = st.empty()
            progress_bar = st.progress(0.0)
            log_container = st.empty()

            logs_preview: List[str] = []
            progress_state = {"value": 0.0}

            def progress_callback(payload: Dict[str, object]) -> None:
                event = payload.get("event")

                if event == "file_start":
                    idx = payload.get("index", 0)
                    total = payload.get("total", 1)
                    fname = payload.get("filename", "")
                    logs_preview.append(f"[{idx}/{total}] Procesando: {fname}")
                    progress_state["value"] = (int(idx) - 1) / int(total)

                elif event == "pdf_text_page":
                    page = payload.get("page", 0)
                    total_pages = payload.get("total_pages", 0)
                    logs_preview.append(f"    Leyendo pagina {page}/{total_pages}")

                elif event == "pdf_text_gemini":
                    logs_preview.append(f"    Aplicando OCR con IA...")

                elif event == "pdf_transactions_page":
                    rows = payload.get("rows", 0)
                    if rows:
                        logs_preview.append(f"    +{rows} transacciones encontradas")

                elif event == "file_error":
                    logs_preview.append(f"    Error: {payload.get('error', 'desconocido')}")

                elif event == "file_end":
                    logs_preview.append(f"    Completado: {payload.get('filename')}")
                    idx = payload.get("index", 0)
                    total = payload.get("total", 1)
                    progress_state["value"] = int(idx) / int(total)

                progress_bar.progress(min(progress_state["value"], 1.0))
                render_progress_panel(logs_preview, progress_state["value"])

            with tempfile.TemporaryDirectory() as temp_dir:
                for uploaded in uploaded_files:
                    target_path = os.path.join(temp_dir, uploaded.name)
                    with open(target_path, "wb") as handle:
                        handle.write(uploaded.getbuffer())

                output_path = os.path.join(temp_dir, "EstadoFinanciero.xlsx")

                ai_needs_openai = use_ai or use_ai_validation or use_ai_extraction

                transactions, metas, duplicated_docs, logs = process_folder(
                    temp_dir,
                    output_path,
                    use_ai=use_ai,
                    ai_provider="gemini" if ai_provider == "Gemini" else "openai",
                    openai_model=model,
                    openai_api_key=api_key if ai_needs_openai else None,
                    gemini_api_key=gemini_api_key or None,
                    gemini_model=gemini_model,
                    progress_callback=progress_callback,
                    use_ai_ocr=use_ai_ocr and bool(gemini_api_key),
                    ocr_mode=ocr_mode,
                    use_ai_validation=use_ai_validation,
                    use_ai_extraction=use_ai_extraction,
                )

                progress_bar.progress(1.0)

                # Construir outputs
                outputs = build_outputs(transactions, metas)
                summary = generate_summary(transactions)

                # Guardar en DB
                append_sqlite_history(local_db_path, transactions, metas, duplicated_docs, logs)

                if guardar_historico:
                    save_history(transactions, metas)

                # Subir a Drive
                if drive_enabled and st.session_state.get("drive_ready"):
                    create_sqlite_db(local_db_path, outputs, metas, duplicated_docs, logs)
                    service, error, folder_id = get_drive_service_and_folder(drive_config)
                    if not error:
                        upload_file(
                            service, folder_id, drive_config.db_name, local_db_path,
                            shared_drive_id=drive_config.shared_drive_id,
                            delegate_subject=drive_config.delegate_subject,
                        )

                st.markdown("<div class='divider'></div>", unsafe_allow_html=True)

                # Mostrar resultados
                render_alert(
                    f"Se procesaron {len(metas)} documentos con {len(transactions)} transacciones.",
                    "success",
                    "Procesamiento completado"
                )

                # Resumen
                st.markdown("### Resumen Ejecutivo")
                st.code(summary)

                # Dashboard
                st.markdown("<div class='divider'></div>", unsafe_allow_html=True)
                st.markdown("### Dashboard Financiero")

                transactions_df = outputs["Transacciones"].copy()
                if not transactions_df.empty:
                    transactions_df["mes"] = transactions_df["fecha"].astype(str).str.slice(0, 7)
                    meses = sorted(transactions_df["mes"].dropna().unique())

                    mes_sel = st.selectbox("Periodo", ["Todos"] + list(meses), index=0)

                    render_financial_summary(transactions_df, mes_sel)
                    st.markdown("<div class='divider'></div>", unsafe_allow_html=True)
                    render_charts(outputs, mes_sel)

                # Transacciones
                st.markdown("<div class='divider'></div>", unsafe_allow_html=True)
                render_section_header("Transacciones", "#")
                render_transactions_table(transactions_df)

                # Pendientes
                st.markdown("<div class='divider'></div>", unsafe_allow_html=True)
                render_section_header("Pendientes de Revision", "!")
                render_pending_review(outputs["PendientesRevision"])

                # Documentos
                st.markdown("<div class='divider'></div>", unsafe_allow_html=True)
                render_section_header("Documentos Procesados", "F")
                render_documents_panel(metas, duplicated_docs)

                # Descargas
                st.markdown("<div class='divider'></div>", unsafe_allow_html=True)
                col1, col2 = st.columns(2)

                with col1:
                    with open(output_path, "rb") as f:
                        st.download_button(
                            "Descargar Excel",
                            data=f.read(),
                            file_name="EstadoFinanciero.xlsx",
                            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                            use_container_width=True,
                        )

                with col2:
                    if os.path.exists(local_db_path):
                        with open(local_db_path, "rb") as f:
                            st.download_button(
                                "Descargar SQLite",
                                data=f.read(),
                                file_name=drive_config.db_name,
                                mime="application/x-sqlite3",
                                use_container_width=True,
                            )
    else:
        st.markdown("<div class='divider'></div>", unsafe_allow_html=True)
        st.info("Selecciona archivos para comenzar el analisis financiero.")


def render_transactions_page(local_db_path: str):
    """Renderiza la pagina de transacciones."""

    render_section_header("Consulta de Transacciones", "#")

    transactions_db = load_transactions_db(local_db_path)

    if transactions_db.empty:
        render_alert("No hay transacciones cargadas aun. Sube documentos en la seccion de Carga.", "info")

        # Intentar cargar historico
        historico = load_history()
        if not historico.empty:
            st.markdown("### Historico Local")
            st.dataframe(historico, use_container_width=True)
        return

    # Preparar datos
    transactions_db["fecha"] = pd.to_datetime(transactions_db["fecha"], errors="coerce")
    transactions_db["mes"] = transactions_db["fecha"].dt.strftime("%Y-%m")

    # Filtros
    st.markdown("### Filtros")
    col1, col2, col3, col4 = st.columns(4)

    with col1:
        min_date = transactions_db["fecha"].min()
        max_date = transactions_db["fecha"].max()
        rango = st.date_input(
            "Rango de fechas",
            value=(min_date.date() if pd.notna(min_date) else None,
                   max_date.date() if pd.notna(max_date) else None),
        )

    with col2:
        texto = st.text_input("Buscar", placeholder="Descripcion...")

    with col3:
        monedas = sorted(transactions_db["moneda"].dropna().unique()) if "moneda" in transactions_db.columns else []
        monedas_sel = st.multiselect("Monedas", monedas, default=monedas)

    with col4:
        categorias = sorted(transactions_db["categoria"].dropna().unique()) if "categoria" in transactions_db.columns else []
        categorias_sel = st.multiselect("Categorias", categorias)

    # Aplicar filtros
    filtered = transactions_db.copy()

    if isinstance(rango, tuple) and len(rango) == 2 and all(rango):
        filtered = filtered[
            (filtered["fecha"] >= pd.to_datetime(rango[0])) &
            (filtered["fecha"] <= pd.to_datetime(rango[1]))
        ]

    if monedas_sel:
        filtered = filtered[filtered["moneda"].isin(monedas_sel)]

    if categorias_sel:
        filtered = filtered[filtered["categoria"].isin(categorias_sel)]

    if texto:
        filtered = filtered[filtered["descripcion"].str.contains(texto, case=False, na=False)]

    st.markdown("<div class='divider'></div>", unsafe_allow_html=True)

    # Resumen
    render_financial_summary(filtered)

    st.markdown("<div class='divider'></div>", unsafe_allow_html=True)

    # Tabla
    render_transactions_table(filtered)




def format_money(amount: float, currency: str) -> str:
    return f"{currency} {amount:,.2f}"


def render_wealth_page(local_db_path: str) -> None:
    init_wealth_db(local_db_path)
    profile = get_profile(local_db_path)
    summary = get_summary(local_db_path)
    backup_settings = get_backup_settings(local_db_path)

    st.markdown("## Patrimonio Local-First")
    st.caption("Base inicial para el wealth tracker: moneda base, cuentas manuales, tasas FX y backups portables.")

    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Activos", format_money(summary.total_assets_base, summary.base_currency))
    col2.metric("Pasivos", format_money(summary.total_liabilities_base, summary.base_currency))
    col3.metric("Patrimonio Neto", format_money(summary.net_worth_base, summary.base_currency))
    col4.metric("Cuentas", summary.accounts_count)

    with st.expander("1. Perfil patrimonial y moneda base", expanded=True):
        with st.form("wealth_profile_form"):
            profile_name = st.text_input("Nombre del perfil", value=profile.get("profile_name", "Patrimonio Personal"))
            portfolio_name = st.text_input("Nombre del fondo/portafolio", value=profile.get("portfolio_name", "Fondo Patrimonial Personal"))
            cols = st.columns(3)
            with cols[0]:
                base_currency = st.selectbox("Moneda base", list(SUPPORTED_CURRENCIES), index=list(SUPPORTED_CURRENCIES).index(profile.get("base_currency", "USD")))
            with cols[1]:
                display_currency = st.selectbox("Moneda de presentacion", list(SUPPORTED_CURRENCIES), index=list(SUPPORTED_CURRENCIES).index(profile.get("display_currency", "USD")))
            with cols[2]:
                initial_unit_value = st.number_input("Valor cuota inicial", min_value=0.01, value=float(profile.get("initial_unit_value", 100.0)), step=1.0)
            submitted = st.form_submit_button("Guardar perfil")
            if submitted:
                update_profile(local_db_path, profile_name, portfolio_name, base_currency, display_currency, initial_unit_value)
                st.success("Perfil patrimonial actualizado.")
                st.rerun()

    left, right = st.columns([1.2, 1])
    with left:
        with st.expander("2. Cuentas y saldos manuales", expanded=True):
            with st.form("wealth_account_form"):
                name = st.text_input("Nombre de cuenta o activo liquido")
                cols = st.columns(4)
                with cols[0]:
                    account_type = st.selectbox("Tipo", list(SUPPORTED_ACCOUNT_TYPES))
                with cols[1]:
                    institution_name = st.text_input("Institucion")
                with cols[2]:
                    currency_code = st.selectbox("Moneda", list(SUPPORTED_CURRENCIES))
                with cols[3]:
                    balance_original = st.number_input("Saldo", value=0.0, step=100.0, format="%.2f")
                notes = st.text_area("Notas", placeholder="Ej. cuenta de ahorros, broker US, tarjeta principal...")
                is_liability = st.toggle("Es pasivo / deuda", value=False)
                submit_account = st.form_submit_button("Agregar cuenta")
                if submit_account:
                    add_account(local_db_path, name, account_type, institution_name, currency_code, balance_original, notes, is_liability)
                    st.success("Cuenta agregada.")
                    st.rerun()

            accounts = list_accounts(local_db_path)
            if accounts:
                accounts_df = pd.DataFrame(accounts)
                accounts_df["tipo"] = accounts_df["is_liability"].map({0: "Activo", 1: "Pasivo"})
                st.dataframe(accounts_df[["account_name", "account_type", "institution_name", "currency_code", "balance_original", "tipo", "notes"]], use_container_width=True)
            else:
                st.info("Aun no has agregado cuentas o pasivos manuales.")

    with right:
        with st.expander("3. Tasas de cambio USD / DOP / EUR", expanded=True):
            with st.form("fx_form"):
                cols = st.columns(4)
                with cols[0]:
                    rate_date = st.date_input("Fecha tasa")
                with cols[1]:
                    from_currency = st.selectbox("Desde", list(SUPPORTED_CURRENCIES), key="fx_from")
                with cols[2]:
                    to_currency = st.selectbox("Hacia", list(SUPPORTED_CURRENCIES), index=1, key="fx_to")
                with cols[3]:
                    rate = st.number_input("Tasa", min_value=0.000001, value=1.0, format="%.6f")
                source = st.text_input("Fuente", value="MANUAL")
                submit_fx = st.form_submit_button("Guardar tasa")
                if submit_fx:
                    upsert_fx_rate(local_db_path, rate_date.isoformat(), from_currency, to_currency, rate, source)
                    st.success("Tasa guardada.")
                    st.rerun()

            fx_rates = list_fx_rates(local_db_path)
            if fx_rates:
                st.dataframe(pd.DataFrame(fx_rates), use_container_width=True, height=260)
            else:
                st.warning("Registra al menos las tasas que necesites para convertir entre USD, DOP y EUR.")

    st.markdown("### 4. Backups y cambio de equipo")
    back_left, back_right = st.columns([1.1, 0.9])
    with back_left:
        with st.form("backup_settings_form"):
            provider_name = st.selectbox("Proveedor cloud", list(SUPPORTED_BACKUP_PROVIDERS), index=list(SUPPORTED_BACKUP_PROVIDERS).index(backup_settings.get("provider_name", "Otra carpeta")))
            backup_folder = st.text_input("Carpeta cloud sincronizada", value=backup_settings.get("backup_folder", ""))
            local_backup_folder = st.text_input("Carpeta backup local", value=backup_settings.get("local_backup_folder", ""))
            cols = st.columns(3)
            with cols[0]:
                backup_on_close = st.toggle("Backup al cerrar", value=bool(backup_settings.get("backup_on_close", 1)))
            with cols[1]:
                daily_backup = st.toggle("Backup diario", value=bool(backup_settings.get("daily_backup", 1)))
            with cols[2]:
                keep_local_copy = st.toggle("Mantener copia local", value=bool(backup_settings.get("keep_local_copy", 1)))
            save_backup_settings = st.form_submit_button("Guardar configuracion backup")
            if save_backup_settings:
                update_backup_settings(local_db_path, provider_name, backup_folder, local_backup_folder, backup_on_close, daily_backup, keep_local_copy)
                st.success("Configuracion de backup actualizada.")
                st.rerun()

        if st.button("Crear backup ahora", type="primary"):
            ok, message = create_backup_snapshot(local_db_path)
            if ok:
                st.success(message)
            else:
                st.error(message)

        backup_runs = list_backup_runs(local_db_path)
        if backup_runs:
            st.dataframe(pd.DataFrame(backup_runs), use_container_width=True, height=220)

    with back_right:
        st.markdown("#### Guia para cambiar de equipo")
        for step in get_migration_checklist():
            st.markdown(f"- {step}")
        st.info("Consejo: usa la misma passphrase de cifrado cuando implementemos backups cifrados para que puedas restaurar en otra Mac o PC sin friccion.")
        if summary.last_backup_at:
            st.caption(f"Ultimo backup exitoso: {summary.last_backup_at}")

def render_config_page(local_db_path: str, drive_config: DriveConfig, drive_enabled: bool, drive_status_placeholder):
    """Renderiza la pagina de configuracion."""

    render_section_header("Configuracion", "*")

    tab1, tab2, tab3 = st.tabs(["Usuarios", "Secrets", "Sincronizacion"])

    with tab1:
        st.markdown("### Gestion de Usuarios")

        usuarios = list_users()
        if usuarios:
            st.dataframe(pd.DataFrame(usuarios), use_container_width=True)
        else:
            st.info("No hay usuarios registrados.")

        with st.form("nuevo_usuario"):
            st.markdown("#### Crear Usuario")
            col1, col2 = st.columns(2)
            with col1:
                nuevo_user = st.text_input("Usuario")
            with col2:
                nueva_pass = st.text_input("Clave", type="password")
            rol = st.selectbox("Rol", ["admin", "lectura"])

            if st.form_submit_button("Crear"):
                ok, msg = create_user(nuevo_user, nueva_pass, role=rol)
                if ok:
                    st.success(msg)
                else:
                    st.error(msg)

        if usuarios:
            with st.expander("Actualizar Clave"):
                user_upd = st.selectbox("Usuario", [u["username"] for u in usuarios])
                new_pass = st.text_input("Nueva clave", type="password", key="new_pass")
                if st.button("Actualizar"):
                    ok, msg = update_user_password(user_upd, new_pass)
                    st.success(msg) if ok else st.error(msg)

            with st.expander("Eliminar Usuario"):
                user_del = st.selectbox("Usuario", [u["username"] for u in usuarios], key="del_user")
                confirm = st.checkbox("Confirmo eliminar")
                if st.button("Eliminar", disabled=not confirm):
                    ok, msg = delete_user(user_del)
                    st.success(msg) if ok else st.error(msg)

    with tab2:
        st.markdown("### Secrets")

        secrets = list_secrets()
        if secrets:
            st.write("Secrets guardados:", ", ".join(secrets))

        with st.form("secrets_form"):
            openai_key = st.text_input("OPENAI_API_KEY", value=get_runtime_secret("OPENAI_API_KEY"), type="password")
            openai_model = st.text_input("OPENAI_MODEL", value=get_runtime_secret("OPENAI_MODEL", "gpt-4o-mini"))
            gemini_key = st.text_input("GEMINI_API_KEY", value=get_runtime_secret("GEMINI_API_KEY"), type="password")
            gemini_model = st.text_input("GEMINI_MODEL", value=get_runtime_secret("GEMINI_MODEL", "gemini-1.5-flash"))

            st.markdown("#### Google Drive")
            drive_sync = st.toggle("GOOGLE_DRIVE_SYNC", value=get_runtime_secret("GOOGLE_DRIVE_SYNC") == "1")
            drive_folder = st.text_input("GOOGLE_DRIVE_FOLDER_ID", value=get_runtime_secret("GOOGLE_DRIVE_FOLDER_ID"))
            drive_db = st.text_input("GOOGLE_DRIVE_DB_NAME", value=get_runtime_secret("GOOGLE_DRIVE_DB_NAME", "EstadoFinanciero.sqlite"))
            service_json = st.text_area("GOOGLE_DRIVE_SERVICE_ACCOUNT_JSON", value=get_runtime_secret("GOOGLE_DRIVE_SERVICE_ACCOUNT_JSON"), height=100)

            if st.form_submit_button("Guardar"):
                updates = {
                    "OPENAI_API_KEY": openai_key,
                    "OPENAI_MODEL": openai_model,
                    "GEMINI_API_KEY": gemini_key,
                    "GEMINI_MODEL": gemini_model,
                    "GOOGLE_DRIVE_SYNC": "1" if drive_sync else "0",
                    "GOOGLE_DRIVE_FOLDER_ID": drive_folder,
                    "GOOGLE_DRIVE_DB_NAME": drive_db,
                    "GOOGLE_DRIVE_SERVICE_ACCOUNT_JSON": service_json,
                }
                for k, v in updates.items():
                    set_secret(k, v.strip())
                st.success("Secrets guardados.")

    with tab3:
        st.markdown("### Sincronizacion con Google Drive")

        if drive_enabled:
            col1, col2 = st.columns(2)
            with col1:
                if st.button("Sincronizar Ahora", use_container_width=True):
                    sync_drive_db(drive_enabled, drive_config, local_db_path, drive_status_placeholder, force=True)
                    st.success("Sincronizacion completada.")

            with col2:
                if st.button("Validar Conexion", use_container_width=True):
                    service, error, _ = get_drive_service_and_folder(drive_config)
                    if error:
                        st.error(error)
                    else:
                        ok, msg = validate_drive_connection(service, drive_config)
                        st.success(msg) if ok else st.warning(msg)
        else:
            st.info("Activa Google Drive en el sidebar para habilitar la sincronizacion.")

        st.markdown("<div class='divider'></div>", unsafe_allow_html=True)

        st.markdown("### Reiniciar Datos")
        confirm_reset = st.checkbox("Entiendo que se borraran todos los datos locales y en Drive.")
        if st.button("Borrar Todo", disabled=not confirm_reset, type="primary"):
            reset_local_data(local_db_path)
            if drive_enabled:
                service, error, folder_id = get_drive_service_and_folder(drive_config)
                if not error:
                    delete_file_in_folder(service, folder_id, drive_config.db_name, shared_drive_id=drive_config.shared_drive_id)
            st.success("Datos reiniciados.")


# ============================================================================
# MAIN APP
# ============================================================================

# Configuracion de pagina
st.set_page_config(
    page_title="Control Financiero",
    page_icon="$",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Inyectar CSS
st.markdown(THEME_CSS, unsafe_allow_html=True)

# Estado de sesion
if "authenticated" not in st.session_state:
    st.session_state["authenticated"] = False
if "processed_hashes" not in st.session_state:
    st.session_state["processed_hashes"] = set()

# Login
if not st.session_state["authenticated"]:
    render_login_page()
    st.stop()

# Sidebar
with st.sidebar:
    st.markdown("### Menu")
    menu = st.radio(
        "Navegacion",
        ["Inicio", "Patrimonio", "Carga", "Transacciones", "Configuracion"],
        label_visibility="collapsed",
    )

    st.markdown("---")
    st.markdown("### Configuracion IA")

    use_ai = st.toggle("Categorizar con IA", value=True)
    ai_provider = st.selectbox("Proveedor", ["OpenAI", "Gemini"])
    api_key = st.text_input("API Key", value=get_runtime_secret("OPENAI_API_KEY"), type="password")
    model = st.text_input("Modelo", value=get_runtime_secret("OPENAI_MODEL", "gpt-4o-mini"))

    st.markdown("---")
    st.markdown("### OCR")

    use_ai_ocr = st.toggle("OCR con IA", value=True)
    ocr_mode = st.selectbox("Modo", ["auto", "force"])
    gemini_api_key = st.text_input("Gemini API Key", value=get_runtime_secret("GEMINI_API_KEY"), type="password")
    gemini_model = st.text_input("Modelo Gemini", value=get_runtime_secret("GEMINI_MODEL", "gemini-1.5-flash"))

    st.markdown("---")
    st.markdown("### Validacion")

    use_ai_validation = st.toggle("Validar con IA", value=True)
    use_ai_extraction = st.toggle("Extraer con IA", value=True)

    st.markdown("---")
    st.markdown("### Google Drive")

    drive_enabled = st.toggle("Sincronizar", value=get_runtime_secret("GOOGLE_DRIVE_SYNC") == "1")
    drive_config = build_drive_config()
    drive_status_placeholder = st.empty()

# Configurar paths
local_db_path = get_local_db_path(drive_enabled, drive_config.db_name)
guardar_historico = True

# Inicializar Drive si es necesario
if drive_enabled and "drive_db_ready" not in st.session_state:
    with st.spinner("Conectando con Drive..."):
        service, error, folder_id = get_drive_service_and_folder(drive_config)
        if error:
            drive_status_placeholder.warning(error)
        else:
            st.session_state["drive_folder_id"] = folder_id
            st.session_state["drive_ready"] = True
            file_id = find_file_in_folder(service, folder_id, drive_config.db_name, shared_drive_id=drive_config.shared_drive_id)
            if file_id:
                download_file(service, file_id, local_db_path)
            st.session_state["drive_db_ready"] = True

# Sincronizar periodicamente
sync_drive_db(drive_enabled, drive_config, local_db_path, drive_status_placeholder)

# Renderizar pagina segun menu
if menu == "Inicio":
    render_hero()

    st.markdown("<div class='divider'></div>", unsafe_allow_html=True)

    # Quick stats si hay datos
    transactions_db = load_transactions_db(local_db_path)
    if not transactions_db.empty:
        render_financial_summary(transactions_db)

        st.markdown("<div class='divider'></div>", unsafe_allow_html=True)

        # Ultimas transacciones
        render_section_header("Ultimas Transacciones", "#")
        render_transactions_table(transactions_db.tail(10))
    else:
        col1, col2, col3 = st.columns(3)
        with col1:
            st.markdown("""
            <div class="summary-card">
                <div class="summary-card-header">
                    <div class="summary-card-title">1. Sube tus documentos</div>
                </div>
                <p style="color: #94a3b8;">PDF, CSV o Excel con estados de cuenta bancarios.</p>
            </div>
            """, unsafe_allow_html=True)
        with col2:
            st.markdown("""
            <div class="summary-card">
                <div class="summary-card-header">
                    <div class="summary-card-title">2. Procesamiento IA</div>
                </div>
                <p style="color: #94a3b8;">Extraccion y categorizacion automatica con IA.</p>
            </div>
            """, unsafe_allow_html=True)
        with col3:
            st.markdown("""
            <div class="summary-card">
                <div class="summary-card-header">
                    <div class="summary-card-title">3. Analiza tus finanzas</div>
                </div>
                <p style="color: #94a3b8;">Dashboard interactivo con graficos y reportes.</p>
            </div>
            """, unsafe_allow_html=True)

elif menu == "Patrimonio":
    render_wealth_page(local_db_path)

elif menu == "Carga":
    render_upload_page(
        local_db_path, drive_config, drive_enabled,
        use_ai, ai_provider, model, api_key,
        gemini_api_key, gemini_model, use_ai_ocr,
        ocr_mode, use_ai_validation, use_ai_extraction,
        drive_status_placeholder, guardar_historico
    )

elif menu == "Transacciones":
    render_transactions_page(local_db_path)

elif menu == "Configuracion":
    render_config_page(local_db_path, drive_config, drive_enabled, drive_status_placeholder)
