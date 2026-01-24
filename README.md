# EstadoFamiliares

Herramienta para consolidar estados financieros personales a partir de documentos PDF/CSV/XLSX.

## Uso (CLI)

```bash
python estado_financiero.py <carpeta_documentos> --output EstadoFinanciero.xlsx
```

El script genera un Excel con las hojas solicitadas y un resumen ejecutivo en texto.

## UI (Streamlit)

1. Instala dependencias:

```bash
pip install streamlit
```

2. Ejecuta la interfaz:

```bash
streamlit run ui_app.py
```

3. Carga tus documentos y descarga el Excel generado desde el navegador.
