# App de control financiero de la Familia Angeles Delgado

Herramienta para consolidar el control financiero familiar a partir de documentos PDF/CSV/XLSX.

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

## Despliegue en Streamlit Community Cloud

1. Sube este repositorio a GitHub.
2. Entra a https://share.streamlit.io/ y crea una nueva app.
3. Selecciona el repositorio y usa `app_ui.py` como *Main file path*.
4. En la sección **Advanced settings**, agrega los secretos si usarás IA:

```
OPENAI_API_KEY="tu_api_key"
```

5. Pulsa **Deploy**. Streamlit instalará `requirements.txt` automáticamente y expondrá la UI.

> Tip: si prefieres la interfaz simple, puedes usar `ui_app.py` como archivo principal.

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
