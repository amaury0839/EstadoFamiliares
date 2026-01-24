import os
import tempfile
from typing import Dict, List

import pandas as pd
import streamlit as st

from estado_financiero import (
    build_outputs,
    file_hash,
    generate_summary,
    load_history,
    process_folder,
    save_history,
)


DEFAULT_USERNAME = "aangeles"
DEFAULT_PASSWORD = "123angeles"


def render_login() -> None:
    st.sidebar.header("Acceso")
    st.sidebar.caption("Usa el usuario por defecto para ingresar.")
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


def hash_uploaded_files(uploaded_files: List) -> Dict[str, List[str]]:
    hashes: Dict[str, List[str]] = {}
    for uploaded in uploaded_files:
        data = uploaded.getbuffer().tobytes()
        temp_path = os.path.join(tempfile.gettempdir(), uploaded.name)
        with open(temp_path, "wb") as handle:
            handle.write(data)
        digest = file_hash(temp_path)
        hashes.setdefault(digest, []).append(uploaded.name)
    return hashes


st.set_page_config(
    page_title="App de control financiero - Finanzas Angeles Delgado",
    layout="wide",
)

if "authenticated" not in st.session_state:
    st.session_state["authenticated"] = False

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
    st.header("Configuración IA")
    use_ai = st.toggle("Usar IA para categorizar", value=False)
    ai_provider = st.selectbox("Proveedor IA", options=["OpenAI", "Gemini"], index=0)
    default_key = os.getenv("OPENAI_API_KEY", "")
    api_key = st.text_input("OPENAI_API_KEY", value=default_key, type="password")
    model = st.text_input("Modelo OpenAI", value="gpt-4o-mini")
    st.divider()
    st.subheader("OCR con Gemini")
    gemini_default = os.getenv("GEMINI_API_KEY", "")
    gemini_api_key = st.text_input("GEMINI_API_KEY", value=gemini_default, type="password")
    gemini_model = st.text_input("Modelo Gemini", value="gemini-1.5-flash")
    st.divider()
    st.subheader("Histórico")
    guardar_historico = st.toggle("Guardar en histórico", value=True)
    mostrar_historico = st.toggle("Mostrar histórico", value=True)
    mostrar_progreso_pdf = st.toggle("Mostrar lectura de PDF", value=True)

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
                logs_preview.append(f"⚠️ Error en {payload.get('filename')}: {payload.get('error')}")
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
                openai_api_key=api_key if use_ai else None,
                gemini_api_key=gemini_api_key or None,
                gemini_model=gemini_model,
                progress_callback=progress_callback if mostrar_progreso_pdf else None,
            )
            progress_bar.progress(1.0)
            status.update(label="Procesamiento completado.", state="complete", expanded=False)
            outputs = build_outputs(transactions, metas)
            summary = generate_summary(transactions)

            st.subheader("Resumen ejecutivo")
            st.text(summary)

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
                cleaned_transactions["mes"] = cleaned_transactions["fecha"].astype(str).str.slice(0, 7)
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
                    mes_df = cleaned_transactions[cleaned_transactions["mes"] == mes_seleccionado]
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
else:
    st.info("Carga al menos un archivo para comenzar.")

if mostrar_historico:
    st.divider()
    st.header("Consulta del histórico")
    historico_df = load_history()
    if historico_df.empty:
        st.info("No hay histórico disponible aún.")
    else:
        historico_df["fecha"] = pd.to_datetime(historico_df["fecha"], errors="coerce")
        min_date = historico_df["fecha"].min()
        max_date = historico_df["fecha"].max()
        if pd.isna(min_date) or pd.isna(max_date):
            st.warning("No se pudo interpretar la fecha en el histórico.")
            filtered = historico_df
        else:
            col_a, col_b = st.columns([2, 1])
            with col_a:
                rango = st.date_input(
                    "Rango de fechas",
                    value=(min_date.date(), max_date.date()),
                    min_value=min_date.date(),
                    max_value=max_date.date(),
                )
            with col_b:
                texto = st.text_input("Buscar descripción", value="")
            categoria = st.selectbox(
                "Filtrar por categoría",
                options=["Todas"] + sorted(historico_df["categoria"].dropna().unique().tolist()),
                index=0,
            )
            with st.expander("Filtros avanzados", expanded=False):
                cuentas = sorted(historico_df["cuenta"].dropna().unique().tolist())
                monedas = sorted(historico_df["moneda"].dropna().unique().tolist())
                tipos = sorted(historico_df["tipo"].dropna().unique().tolist())
                cuentas_sel = st.multiselect("Cuenta / producto", options=cuentas)
                monedas_sel = st.multiselect("Moneda", options=monedas)
                tipos_sel = st.multiselect("Tipo", options=tipos)
                excluir_duplicados = st.checkbox("Excluir duplicados", value=False)
                if "monto" in historico_df.columns and not historico_df["monto"].dropna().empty:
                    monto_min = float(historico_df["monto"].min())
                    monto_max = float(historico_df["monto"].max())
                    rango_monto = st.slider(
                        "Rango de monto",
                        min_value=monto_min,
                        max_value=monto_max,
                        value=(monto_min, monto_max),
                    )
                else:
                    rango_monto = None
            filtered = historico_df[
                (historico_df["fecha"] >= pd.to_datetime(rango[0]))
                & (historico_df["fecha"] <= pd.to_datetime(rango[1]))
            ]
            if texto:
                filtered = filtered[
                    filtered["descripcion"].str.contains(texto, case=False, na=False)
                ]
            if categoria != "Todas":
                filtered = filtered[filtered["categoria"] == categoria]
            if cuentas_sel:
                filtered = filtered[filtered["cuenta"].isin(cuentas_sel)]
            if monedas_sel:
                filtered = filtered[filtered["moneda"].isin(monedas_sel)]
            if tipos_sel:
                filtered = filtered[filtered["tipo"].isin(tipos_sel)]
            if rango_monto:
                filtered = filtered[
                    (filtered["monto"] >= rango_monto[0])
                    & (filtered["monto"] <= rango_monto[1])
                ]
            if excluir_duplicados and "es_duplicado" in filtered.columns:
                filtered = filtered[~filtered["es_duplicado"]]
        st.caption(
            f"Transacciones encontradas: {filtered.shape[0]} | "
            f"Neto: {filtered['monto'].sum():,.2f}"
        )
        st.dataframe(filtered, use_container_width=True)
