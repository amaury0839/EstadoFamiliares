# App de control financiero de Finanzas Angeles Delgado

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


## Blueprint del producto patrimonial

La vision ejecutiva, el modelo financiero, el alcance MVP y el roadmap de evolucion del wealth tracker quedaron documentados en `docs/product/wealth_tracker_blueprint.md`. Este documento sirve como referencia para alinear la base actual en Streamlit con una futura arquitectura desktop local-first para macOS.

## Modulo Patrimonial Local-First

La app principal (`app_ui.py`) ahora incluye una seccion **Patrimonio** para iniciar el wealth tracker personal:

- definir nombre del perfil y del fondo personal
- configurar moneda base y moneda de presentacion (`USD`, `DOP`, `EUR`)
- registrar cuentas manuales y pasivos
- cargar tasas de cambio historicas/manuales
- configurar carpeta de backup local y cloud (iCloud Drive, Google Drive, Dropbox u otra)
- crear snapshots manuales de la base SQLite
- seguir una guia rapida para migrar a otra Mac/PC

### Flujo sugerido

1. Ejecuta la UI con `streamlit run app_ui.py`.
2. Entra al menu **Patrimonio**.
3. Configura la moneda base de presentacion.
4. Agrega cuentas/pasivos en USD, DOP o EUR.
5. Registra las tasas de cambio relevantes.
6. Configura la carpeta de backup local y la carpeta sincronizada en tu nube preferida.
7. Usa **Crear backup ahora** antes de cambiar de equipo.
