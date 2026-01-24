import os
import tempfile
from pathlib import Path

import streamlit as st

from estado_financiero import process_folder


ALLOWED_EXTENSIONS = {".pdf", ".csv", ".xls", ".xlsx"}
DEFAULT_USERNAME = "aangeles"
DEFAULT_PASSWORD = "123angeles"


def render_login() -> None:
    st.sidebar.header("Acceso")
    st.sidebar.caption("Usa las credenciales por defecto para ingresar.")
    with st.sidebar.form("login_form"):
        username = st.text_input("Usuario")
        password = st.text_input("Clave", type="password")
        submitted = st.form_submit_button("Ingresar")
        if submitted:
            if username == DEFAULT_USERNAME and password == DEFAULT_PASSWORD:
                st.session_state["authenticated"] = True
                st.sidebar.success("Acceso concedido.")
            else:
                st.session_state["authenticated"] = False
                st.sidebar.error("Usuario o clave incorrectos.")


st.set_page_config(
    page_title="App de control financiero - Familia Angeles Delgado",
    page_icon="📊",
    layout="centered",
)

if "authenticated" not in st.session_state:
    st.session_state["authenticated"] = False

if not st.session_state["authenticated"]:
    render_login()
    st.title("App de control financiero de la Familia Angeles Delgado")
    st.info("Inicia sesión para cargar tus documentos y generar el estado financiero.")
    st.stop()

st.title("App de control financiero de la Familia Angeles Delgado")
st.markdown(
    """
    <div style="padding: 1rem; border-radius: 12px; background: #f5f7ff; border: 1px solid #e3e8ff;">
        <strong>Sube tus documentos y obtén un Excel consolidado en minutos.</strong><br/>
        Organiza tus ingresos, gastos y flujo de caja en un solo lugar.
    </div>
    """,
    unsafe_allow_html=True,
)

with st.sidebar:
    st.header("OCR con Gemini")
    gemini_default = os.getenv("GEMINI_API_KEY", "")
    gemini_api_key = st.text_input("GEMINI_API_KEY", value=gemini_default, type="password")
    gemini_model = st.text_input("Modelo Gemini", value="gemini-1.5-flash")

st.markdown("### ¿Cómo funciona?")
col1, col2, col3 = st.columns(3)
col1.metric("1. Carga", "PDF / CSV / XLSX")
col2.metric("2. Procesa", "Automático")
col3.metric("3. Descarga", "Excel + Resumen")

uploaded_files = st.file_uploader(
    "Documentos PDF/CSV/XLSX",
    type=["pdf", "csv", "xls", "xlsx"],
    accept_multiple_files=True,
)

output_name = st.text_input("Nombre del archivo de salida", value="EstadoFinanciero.xlsx")

if uploaded_files:
    st.subheader("Archivos cargados")
    st.caption("Revisa los archivos antes de procesar.")
    for file in uploaded_files:
        st.write(f"✅ {file.name}")

if st.button("Generar estado financiero", type="primary"):
    if not uploaded_files:
        st.warning("Sube al menos un documento para continuar.")
    else:
        sanitized_name = output_name.strip() or "EstadoFinanciero.xlsx"
        if not sanitized_name.lower().endswith(".xlsx"):
            sanitized_name = f"{sanitized_name}.xlsx"
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            seen_names = set()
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
                dest = tmp_path / candidate
                dest.write_bytes(file.getbuffer())

            output_path = tmp_path / sanitized_name
            with st.spinner("Procesando documentos..."):
                try:
                    process_folder(
                        str(tmp_path),
                        str(output_path),
                        gemini_api_key=gemini_api_key or None,
                        gemini_model=gemini_model,
                    )
                except Exception as exc:
                    st.error(f"No se pudo generar el archivo: {exc}")
                else:
                    excel_bytes = output_path.read_bytes()
                    summary_path = output_path.with_name(f"{output_path.stem}_Resumen.txt")
                    summary_text = summary_path.read_text(encoding="utf-8")

                    st.success("Estado financiero generado.")
                    st.download_button(
                        "Descargar Excel",
                        data=excel_bytes,
                        file_name=output_path.name,
                        mime=(
                            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                        ),
                    )
                    st.download_button(
                        "Descargar resumen",
                        data=summary_text,
                        file_name=summary_path.name,
                        mime="text/plain",
                    )
                    st.text_area("Resumen ejecutivo", value=summary_text, height=220)

st.caption("Consejo: incluye PDFs y tablas exportadas del banco para mayor precisión.")
