import os
import tempfile
from typing import Dict, List

import pandas as pd
import streamlit as st

from estado_financiero import build_outputs, file_hash, generate_summary, process_folder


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


st.set_page_config(page_title="Estado Financiero Familiar", layout="wide")
st.title("Estado Financiero Familiar")
st.write("Carga archivos PDF/CSV/XLSX para generar el consolidado y detectar duplicados.")

with st.sidebar:
    st.header("Configuración IA")
    use_ai = st.toggle("Usar IA (OpenAI) para categorizar", value=False)
    default_key = os.getenv("OPENAI_API_KEY", "")
    api_key = st.text_input("OPENAI_API_KEY", value=default_key, type="password")
    model = st.text_input("Modelo OpenAI", value="gpt-4o-mini")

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
                openai_model=model,
                openai_api_key=api_key if use_ai else None,
            )
            outputs = build_outputs(transactions, metas)
            summary = generate_summary(transactions)

            st.subheader("Resumen ejecutivo")
            st.text(summary)

            st.subheader("Transacciones")
            st.dataframe(outputs["Transacciones"], use_container_width=True)

            st.subheader("PnL mensual")
            st.dataframe(outputs["PnL_Mensual"], use_container_width=True)

            st.subheader("Cashflow mensual")
            st.dataframe(outputs["Cashflow_Mensual"], use_container_width=True)

            st.subheader("Documentos")
            documentos_df = pd.DataFrame([meta.__dict__ for meta in metas])
            st.dataframe(documentos_df, use_container_width=True)
            if duplicated_docs:
                st.subheader("Documentos duplicados (metadata)")
                st.dataframe(pd.DataFrame(duplicated_docs), use_container_width=True)

            if logs:
                st.subheader("Errores")
                st.dataframe(pd.DataFrame(logs), use_container_width=True)

            with open(output_path, "rb") as handle:
                st.download_button(
                    "Descargar Excel",
                    data=handle.read(),
                    file_name="EstadoFinanciero.xlsx",
                )
else:
    st.info("Carga al menos un archivo para comenzar.")
