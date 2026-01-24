# EstadoFamiliares

Herramienta para consolidar estados financieros personales a partir de documentos PDF/CSV/XLSX.

## Uso (CLI)

```bash
python estado_financiero.py <carpeta_documentos> --output EstadoFinanciero.xlsx
```

El script genera un Excel con las hojas solicitadas y un resumen ejecutivo en texto.

## UI (Streamlit)

```bash
streamlit run app_ui.py
```

La UI permite cargar archivos, detectar duplicados y descargar el Excel consolidado.

### Categorización con IA (OpenAI)

Para usar IA, exporta la variable `OPENAI_API_KEY` y activa el toggle en la UI, o usa `--use-ai` en la CLI:

```bash
export OPENAI_API_KEY="tu_api_key"
python estado_financiero.py <carpeta_documentos> --use-ai --openai-model gpt-4o-mini
```
1. Instala dependencias:

```bash
pip install streamlit
```

2. Ejecuta la interfaz:

```bash
streamlit run ui_app.py
```

3. Carga tus documentos y descarga el Excel generado desde el navegador.
