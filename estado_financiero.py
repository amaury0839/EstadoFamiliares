"""App de control financiero de Finanzas Angeles Delgado.

Este archivo es el motor de procesamiento (CLI). Para usar la interfaz web,
configura la app con app_ui.py o ui_app.py como archivo principal.

Sugerencias rápidas:
  - Streamlit Cloud → Main file path: app_ui.py
  - CLI local → python estado_financiero.py <carpeta_documentos>
"""

import argparse
import base64
import datetime as dt
import hashlib
import importlib.util
import io
import json
import os
import re
import sys
import unicodedata
import urllib.error
import urllib.request
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Callable, Dict, List, Optional, Tuple

import pandas as pd
import pdfplumber

_pytesseract_spec = importlib.util.find_spec("pytesseract")
if _pytesseract_spec:
    import pytesseract
else:  # pragma: no cover - optional dependency
    pytesseract = None


BASE_CURRENCY = "USD"
HISTORY_DIR = os.path.join(os.path.dirname(__file__), "data")
HISTORY_TRANSACTIONS_FILE = "historico_transacciones.csv"
HISTORY_DOCUMENTS_FILE = "historico_documentos.csv"

INSTITUTION_RE = re.compile(
    r"(banco|bank|banamex|bbva|hsbc|scotiabank|citibanamex|santander|banorte|inbursa|"
    r"citi|american express|amex|banregio|hey banco|nu)",
    re.IGNORECASE,
)
LAST4_RE = re.compile(r"(\*\*\*\*|\b)(\d{4})\b")
CURRENCY_RE = re.compile(r"\b(USD|MXN|EUR|DOP)\b")
DATE_RANGE_RE = re.compile(
    r"(\d{1,2}/\d{1,2}/\d{4})\s*(-|al)\s*(\d{1,2}/\d{1,2}/\d{4})"
)
STATEMENT_DATE_RE = re.compile(
    r"(fecha de corte|statement date|estado de cuenta al|estado de cuenta a|balance mes anterior)"
    r"[:\s]*([\w\s/\-]+)",
    re.IGNORECASE,
)
DUE_DATE_RE = re.compile(r"(fecha de pago|payment due)[:\s]*([\d/\-]+)", re.IGNORECASE)
HOLDER_RE = re.compile(r"titular[:\s]*([A-Za-zÁÉÍÓÚÑ\s]+)", re.IGNORECASE)
LINE_TRANSACTION_RE = re.compile(
    r"(?P<date>\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?)\s+"
    r"(?P<desc>.+?)\s+"
    r"(?P<amount>[-+(\$€£]?\s?[\d,.]+(?:\.\d{2})?\)?-?)\s*"
    r"(?P<suffix>CR|DR|CREDITO|DEBITO|ABONO|CARGO)?$",
    re.IGNORECASE,
)

CATEGORY_CATALOG = [
    ("Ingresos", "Salario"),
    ("Ingresos", "Bonos"),
    ("Ingresos", "Intereses"),
    ("Ingresos", "Otros"),
    ("Vivienda", "Renta"),
    ("Vivienda", "Hipoteca"),
    ("Vivienda", "Servicios"),
    ("Alimentacion", "Supermercado"),
    ("Alimentacion", "Restaurantes"),
    ("Transporte", "Combustible"),
    ("Transporte", "Transporte publico"),
    ("Salud", "Seguro"),
    ("Salud", "Medicinas"),
    ("Educacion", "Cursos"),
    ("Finanzas", "Comisiones"),
    ("Finanzas", "Intereses"),
    ("Entretenimiento", "Suscripciones"),
    ("Entretenimiento", "Ocio"),
    ("Compras", "Ropa"),
    ("Compras", "Hogar"),
    ("Impuestos", "Impuestos"),
    ("Otros", "Miscelaneo"),
]

DEFAULT_MERCHANT_RULES = {
    "spotify": ("Entretenimiento", "Suscripciones", 0.9),
    "netflix": ("Entretenimiento", "Suscripciones", 0.9),
    "uber": ("Transporte", "Transporte publico", 0.85),
    "lyft": ("Transporte", "Transporte publico", 0.85),
    "walmart": ("Alimentacion", "Supermercado", 0.8),
    "costco": ("Alimentacion", "Supermercado", 0.8),
    "amazon": ("Compras", "Hogar", 0.7),
    "nomina": ("Ingresos", "Salario", 0.9),
    "salary": ("Ingresos", "Salario", 0.9),
    "payroll": ("Ingresos", "Salario", 0.9),
}

ProgressCallback = Optional[Callable[[Dict[str, object]], None]]


def notify_progress(callback: ProgressCallback, payload: Dict[str, object]) -> None:
    if callback:
        callback(payload)


@dataclass
class DocumentMeta:
    path: str
    institution: str
    product: str
    last4: Optional[str]
    currency: Optional[str]
    period: Optional[str]
    statement_date: Optional[str]
    due_date: Optional[str]
    holder: Optional[str]
    doc_type: str
    status: str
    hash: str


def file_hash(path: str) -> str:
    hasher = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def ensure_history_dir(history_dir: Optional[str] = None) -> str:
    target = history_dir or HISTORY_DIR
    os.makedirs(target, exist_ok=True)
    return target


def transaction_id(row: pd.Series) -> str:
    base = "|".join(
        [
            str(row.get("cuenta", "")),
            str(row.get("fecha", "")),
            str(row.get("descripcion", "")),
            str(row.get("monto", "")),
            str(row.get("documento", "")),
        ]
    )
    return hashlib.sha1(base.encode("utf-8")).hexdigest()


def prepare_history_transactions(transactions: pd.DataFrame) -> pd.DataFrame:
    if transactions.empty:
        return pd.DataFrame()
    history = transactions.copy()
    history["ingestion_ts"] = dt.datetime.utcnow().isoformat(timespec="seconds")
    history["id"] = history.apply(transaction_id, axis=1)
    return history


def save_history(
    transactions: pd.DataFrame,
    metas: List[DocumentMeta],
    history_dir: Optional[str] = None,
) -> Dict[str, int]:
    target_dir = ensure_history_dir(history_dir)
    transactions_path = os.path.join(target_dir, HISTORY_TRANSACTIONS_FILE)
    documents_path = os.path.join(target_dir, HISTORY_DOCUMENTS_FILE)

    history_transactions = prepare_history_transactions(transactions)
    if os.path.exists(transactions_path):
        existing = pd.read_csv(transactions_path)
        combined = pd.concat([existing, history_transactions], ignore_index=True)
    else:
        combined = history_transactions
    if not combined.empty and "id" in combined.columns:
        combined = combined.drop_duplicates(subset=["id"])
    combined.to_csv(transactions_path, index=False)

    documentos_df = pd.DataFrame(
        [
            {
                "archivo": meta.path,
                "institucion": meta.institution,
                "producto": meta.product,
                "ultimos4": meta.last4,
                "moneda": meta.currency,
                "periodo": meta.period,
                "fecha_corte": meta.statement_date,
                "fecha_pago": meta.due_date,
                "titular": meta.holder,
                "tipo": meta.doc_type,
                "status": meta.status,
                "hash": meta.hash,
            }
            for meta in metas
        ]
    )
    if os.path.exists(documents_path):
        existing_docs = pd.read_csv(documents_path)
        documentos_df = pd.concat([existing_docs, documentos_df], ignore_index=True)
    if not documentos_df.empty and "hash" in documentos_df.columns:
        documentos_df = documentos_df.drop_duplicates(subset=["hash"])
    documentos_df.to_csv(documents_path, index=False)

    return {
        "transacciones": int(combined.shape[0]) if not combined.empty else 0,
        "documentos": int(documentos_df.shape[0]) if not documentos_df.empty else 0,
    }


def load_history(history_dir: Optional[str] = None) -> pd.DataFrame:
    target_dir = ensure_history_dir(history_dir)
    transactions_path = os.path.join(target_dir, HISTORY_TRANSACTIONS_FILE)
    if not os.path.exists(transactions_path):
        return pd.DataFrame()
    return pd.read_csv(transactions_path)


def clear_history(history_dir: Optional[str] = None) -> Dict[str, int]:
    target_dir = ensure_history_dir(history_dir)
    transactions_path = os.path.join(target_dir, HISTORY_TRANSACTIONS_FILE)
    documents_path = os.path.join(target_dir, HISTORY_DOCUMENTS_FILE)
    removed = {"transacciones": 0, "documentos": 0}
    if os.path.exists(transactions_path):
        os.remove(transactions_path)
        removed["transacciones"] = 1
    if os.path.exists(documents_path):
        os.remove(documents_path)
        removed["documentos"] = 1
    return removed


def normalize_date(value: str) -> Optional[str]:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    value = str(value).strip()
    if not value:
        return None
    spanish_date = parse_spanish_date(value)
    if spanish_date:
        return spanish_date
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            return dt.datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            continue
    try:
        parsed = pd.to_datetime(value, errors="coerce")
    except Exception:
        parsed = pd.NaT
    if pd.isna(parsed):
        return None
    return parsed.date().isoformat()


def normalize_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    return normalized.lower().strip()


def parse_spanish_date(value: str) -> Optional[str]:
    if not value:
        return None
    match = re.search(
        r"(\d{1,2})\s+de\s+([A-Za-zÁÉÍÓÚÑñ]+)\s+(?:de|del)?\s*(\d{4})",
        value,
        re.IGNORECASE,
    )
    if not match:
        return None
    day = int(match.group(1))
    month_name = normalize_text(match.group(2))
    year = int(match.group(3))
    months = {
        "enero": 1,
        "febrero": 2,
        "marzo": 3,
        "abril": 4,
        "mayo": 5,
        "junio": 6,
        "julio": 7,
        "agosto": 8,
        "septiembre": 9,
        "setiembre": 9,
        "octubre": 10,
        "noviembre": 11,
        "diciembre": 12,
    }
    month = months.get(month_name)
    if not month:
        return None
    try:
        return dt.date(year, month, day).isoformat()
    except ValueError:
        return None


def normalize_amount(value: str) -> Optional[float]:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    raw = str(value).strip()
    negative = False
    if raw.endswith("-"):
        negative = True
        raw = raw[:-1]
    if raw.startswith("(") and raw.endswith(")"):
        negative = True
        raw = raw[1:-1]
    cleaned = re.sub(r"[^0-9,.-]", "", raw)
    if "," in cleaned and "." in cleaned:
        last_comma = cleaned.rfind(",")
        last_dot = cleaned.rfind(".")
        if last_comma > last_dot:
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    if cleaned.count(",") > 1 and "." not in cleaned:
        cleaned = cleaned.replace(",", "")
    if cleaned.count(",") == 1 and cleaned.count(".") == 0:
        cleaned = cleaned.replace(",", ".")
    try:
        amount = float(cleaned)
        return -abs(amount) if negative else amount
    except ValueError:
        return None


def extract_amount_from_description(description: str) -> Optional[float]:
    if not description:
        return None
    match = re.search(
        r"([-+]?\(?\$?\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{2})\)?-?)\s*$",
        description,
    )
    if not match:
        return None
    return normalize_amount(match.group(1))


def infer_year_from_meta(meta: "DocumentMeta") -> Optional[int]:
    if meta.statement_date:
        try:
            return dt.date.fromisoformat(meta.statement_date).year
        except ValueError:
            return None
    if meta.period:
        match = re.search(r"(\d{4})", meta.period)
        if match:
            return int(match.group(1))
    return None


def guess_doc_type(text: str, filename: str) -> str:
    lower = (text or "").lower() + " " + filename.lower()
    if "tarjeta" in lower or "credit card" in lower or "tc" in lower:
        return "tarjeta"
    if "prestamo" in lower or "loan" in lower:
        return "prestamo"
    if "inversion" in lower or "investment" in lower or "broker" in lower or "portafolio" in lower:
        return "inversion"
    if "cuenta" in lower or "account statement" in lower or "checking" in lower or "savings" in lower:
        return "cuenta"
    return "banco"


def gemini_ocr_text_from_pdf(path: str, api_key: str, model: str) -> str:
    if not api_key:
        return ""
    with open(path, "rb") as handle:
        encoded = base64.b64encode(handle.read()).decode("utf-8")
    payload = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {
                        "text": (
                            "Extrae el texto legible del PDF (facturas o estados de cuenta). "
                            "Devuelve solo el texto sin markdown ni etiquetas."
                        )
                    },
                    {
                        "inline_data": {
                            "mime_type": "application/pdf",
                            "data": encoded,
                        }
                    },
                ],
            }
        ]
    }
    return gemini_generate_content(api_key, model, payload)


def gemini_generate_content(api_key: str, model: str, payload: Dict[str, object]) -> str:
    if not api_key:
        return ""
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            body = response.read().decode("utf-8")
    except urllib.error.URLError:
        return ""
    try:
        content = json.loads(body)["candidates"][0]["content"]["parts"]
    except (KeyError, IndexError, TypeError, json.JSONDecodeError):
        return ""
    text_parts = [part.get("text", "") for part in content if isinstance(part, dict)]
    return "\n".join(part for part in text_parts if part).strip()


def gemini_ocr_text_from_image(image_bytes: bytes, api_key: str, model: str) -> str:
    if not api_key:
        return ""
    encoded = base64.b64encode(image_bytes).decode("utf-8")
    payload = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {
                        "text": (
                            "Extrae el texto legible de la imagen (estado de cuenta o factura). "
                            "Devuelve solo el texto sin markdown ni etiquetas."
                        )
                    },
                    {
                        "inline_data": {
                            "mime_type": "image/png",
                            "data": encoded,
                        }
                    },
                ],
            }
        ]
    }
    return gemini_generate_content(api_key, model, payload)


def ocr_text_from_page(page: pdfplumber.page.Page) -> str:
    if pytesseract is None:
        return ""
    try:
        image = page.to_image(resolution=300).original
        return pytesseract.image_to_string(image, lang="spa+eng")
    except Exception:
        return ""


def extract_page_text(page: pdfplumber.page.Page) -> str:
    try:
        text = page.extract_text(x_tolerance=2, y_tolerance=2) or ""
    except TypeError:
        text = page.extract_text() or ""
    if text.strip():
        return text
    return page.extract_text() or ""


def extract_text_from_pdf(
    path: str,
    gemini_api_key: Optional[str] = None,
    gemini_model: str = "gemini-1.5-flash",
    progress_callback: ProgressCallback = None,
    use_ai_ocr: bool = False,
    ocr_mode: str = "auto",
) -> str:
    texts = []
    with pdfplumber.open(path) as pdf:
        total_pages = len(pdf.pages)
        for page_index, page in enumerate(pdf.pages, start=1):
            text = extract_page_text(page)
            if len(text.strip()) < 40:
                text = text + "\n" + ocr_text_from_page(page)
            if use_ai_ocr and gemini_api_key:
                if ocr_mode == "force" or len(text.strip()) < 80:
                    try:
                        image = page.to_image(resolution=300).original
                        buffer = io.BytesIO()
                        image.save(buffer, format="PNG")
                        ai_text = gemini_ocr_text_from_image(
                            buffer.getvalue(),
                            gemini_api_key,
                            gemini_model,
                        )
                    except Exception:
                        ai_text = ""
                    if ai_text:
                        text = text + "\n" + ai_text
            texts.append(text)
            notify_progress(
                progress_callback,
                {
                    "event": "pdf_text_page",
                    "path": path,
                    "page": page_index,
                    "total_pages": total_pages,
                },
            )
            if len("\n".join(texts).strip()) >= 200:
                break
    combined = "\n".join(texts).strip()
    if len(combined) >= 40 and not (use_ai_ocr and ocr_mode == "force"):
        return combined
    notify_progress(
        progress_callback,
        {
            "event": "pdf_text_gemini",
            "path": path,
        },
    )
    gemini_text = gemini_ocr_text_from_pdf(path, gemini_api_key or "", gemini_model)
    return gemini_text or combined


def detect_metadata(text: str, filename: str, path: str) -> DocumentMeta:
    institution = None
    product = None
    last4 = None
    currency = None
    period = None
    statement_date = None
    due_date = None
    holder = None
    doc_type = guess_doc_type(text, filename)
    hash_value = file_hash(path)

    if text:
        institution_match = INSTITUTION_RE.search(text)
        if institution_match:
            institution = institution_match.group(0)
        last4_match = LAST4_RE.search(text)
        if last4_match:
            last4 = last4_match.group(2)
        currency_match = CURRENCY_RE.search(text)
        if currency_match:
            currency = currency_match.group(1)
        period_match = DATE_RANGE_RE.search(text)
        if period_match:
            period = f"{normalize_date(period_match.group(1))} a {normalize_date(period_match.group(3))}"
        statement_match = STATEMENT_DATE_RE.search(text)
        if statement_match:
            statement_date = normalize_date(statement_match.group(2))
        due_match = DUE_DATE_RE.search(text)
        if due_match:
            due_date = normalize_date(due_match.group(2))
        holder_match = HOLDER_RE.search(text)
        if holder_match:
            holder = holder_match.group(1).strip()

    if not institution:
        institution = "Desconocida"
    if not product:
        product = os.path.splitext(filename)[0]

    return DocumentMeta(
        path=path,
        institution=institution,
        product=product,
        last4=last4,
        currency=currency,
        period=period,
        statement_date=statement_date,
        due_date=due_date,
        holder=holder,
        doc_type=doc_type,
        status="Activo",
        hash=hash_value,
    )


def read_table_file(path: str) -> pd.DataFrame:
    ext = os.path.splitext(path)[1].lower()
    if ext == ".csv":
        return pd.read_csv(path)
    if ext in (".xls", ".xlsx"):
        return pd.read_excel(path)
    return pd.DataFrame()


def extract_transactions_from_df(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return pd.DataFrame()
    columns = {c.lower(): c for c in df.columns}
    date_col = next((columns[c] for c in columns if "fecha" in c or "date" in c), None)
    desc_col = next((columns[c] for c in columns if "descripcion" in c or "description" in c or "concept" in c), None)
    amount_col = next((columns[c] for c in columns if "monto" in c or "amount" in c or "importe" in c), None)
    debit_col = next((columns[c] for c in columns if "debito" in c or "cargo" in c), None)
    credit_col = next((columns[c] for c in columns if "credito" in c or "abono" in c), None)

    rows = []
    for _, row in df.iterrows():
        date_val = normalize_date(row.get(date_col)) if date_col else None
        description = str(row.get(desc_col) or "").strip()
        amount = None
        if amount_col:
            amount = normalize_amount(row.get(amount_col))
        elif debit_col or credit_col:
            debit = normalize_amount(row.get(debit_col)) if debit_col else None
            credit = normalize_amount(row.get(credit_col)) if credit_col else None
            if debit not in (None, 0):
                amount = -abs(debit)
            elif credit not in (None, 0):
                amount = abs(credit)
        if amount in (None, 0) and description:
            extracted_amount = extract_amount_from_description(description)
            if extracted_amount not in (None, 0):
                amount = extracted_amount
        if date_val and description and amount is not None:
            rows.append({
                "fecha": date_val,
                "descripcion": description,
                "monto": amount,
            })
    return pd.DataFrame(rows)


def parse_transactions_from_text(text: str, fallback_year: Optional[int] = None) -> pd.DataFrame:
    if not text:
        return pd.DataFrame()
    rows = []
    for raw_line in text.splitlines():
        line = " ".join(raw_line.split())
        match = LINE_TRANSACTION_RE.search(line)
        if not match:
            continue
        raw_date = match.group("date")
        if fallback_year and re.fullmatch(r"\d{1,2}[/-]\d{1,2}", raw_date):
            raw_date = f"{raw_date}/{fallback_year}"
        date_val = normalize_date(raw_date)
        if not date_val:
            continue
        description = match.group("desc").strip("- ")
        raw_amount = match.group("amount")
        amount = normalize_amount(raw_amount)
        suffix = (match.group("suffix") or "").strip().lower()
        if amount is not None and suffix:
            if suffix in {"dr", "debito", "cargo"}:
                amount = -abs(amount)
            elif suffix in {"cr", "credito", "abono"}:
                amount = abs(amount)
        if description and amount is not None:
            rows.append({
                "fecha": date_val,
                "descripcion": description,
                "monto": amount,
            })
    return pd.DataFrame(rows)


def extract_transactions_from_pdf(
    path: str,
    fallback_year: Optional[int] = None,
    progress_callback: ProgressCallback = None,
    use_ai_ocr: bool = False,
    gemini_api_key: Optional[str] = None,
    gemini_model: str = "gemini-1.5-flash",
    ocr_mode: str = "auto",
) -> pd.DataFrame:
    rows = []
    with pdfplumber.open(path) as pdf:
        total_pages = len(pdf.pages)
        for page_index, page in enumerate(pdf.pages, start=1):
            tables = page.extract_tables() or []
            page_rows = 0
            if not tables:
                text = extract_page_text(page)
                if len(text.strip()) < 40:
                    text = text + "\n" + ocr_text_from_page(page)
                if use_ai_ocr and gemini_api_key:
                    if ocr_mode == "force" or len(text.strip()) < 80:
                        try:
                            image = page.to_image(resolution=300).original
                            buffer = io.BytesIO()
                            image.save(buffer, format="PNG")
                            ai_text = gemini_ocr_text_from_image(
                                buffer.getvalue(),
                                gemini_api_key,
                                gemini_model,
                            )
                        except Exception:
                            ai_text = ""
                        if ai_text:
                            text = text + "\n" + ai_text
                parsed = parse_transactions_from_text(text, fallback_year=fallback_year)
                if not parsed.empty:
                    rows.append(parsed)
                    page_rows = int(parsed.shape[0])
                notify_progress(
                    progress_callback,
                    {
                        "event": "pdf_transactions_page",
                        "path": path,
                        "page": page_index,
                        "total_pages": total_pages,
                        "rows": page_rows,
                    },
                )
                continue
            extracted_any = False
            for table in tables:
                if not table or len(table) < 2:
                    continue
                header = [
                    (cell or "").strip() if isinstance(cell, str) else (cell or "")
                    for cell in table[0]
                ]
                df = pd.DataFrame(table[1:], columns=header)
                extracted = extract_transactions_from_df(df)
                if not extracted.empty:
                    rows.append(extracted)
                    extracted_any = True
                    page_rows += int(extracted.shape[0])
            if not extracted_any:
                text = extract_page_text(page)
                parsed = parse_transactions_from_text(text, fallback_year=fallback_year)
                if not parsed.empty:
                    rows.append(parsed)
                    page_rows = int(parsed.shape[0])
            notify_progress(
                progress_callback,
                {
                    "event": "pdf_transactions_page",
                    "path": path,
                    "page": page_index,
                    "total_pages": total_pages,
                    "rows": page_rows,
                },
            )
    if not rows:
        return pd.DataFrame()
    return pd.concat(rows, ignore_index=True)


def categorize_transaction(description: str, amount: float, rules: Dict[str, Tuple[str, str, float]]):
    lower = description.lower()
    for key, (cat, subcat, confidence) in rules.items():
        if key in lower:
            return cat, subcat, confidence, []
    if amount > 0:
        return "Ingresos", "Otros", 0.6, ["Ingresos/Salario", "Ingresos/Bonos", "Ingresos/Intereses"]
    return "Otros", "Miscelaneo", 0.5, ["Alimentacion/Restaurantes", "Compras/Hogar", "Transporte/Combustible"]


def extract_json_payload(text: str) -> Optional[object]:
    if not text:
        return None
    match = re.search(r"(\{.*\}|\[.*\])", text, re.DOTALL)
    candidate = match.group(1) if match else text
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        return None


def openai_chat_completion(
    api_key: str,
    model: str,
    messages: List[Dict[str, str]],
    temperature: float = 0.2,
    max_tokens: int = 300,
) -> str:
    if not api_key:
        return ""
    payload = {
        "model": model,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "messages": messages,
    }
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        "https://api.openai.com/v1/chat/completions",
        data=data,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            body = response.read().decode("utf-8")
    except urllib.error.URLError:
        return ""
    try:
        content = json.loads(body)["choices"][0]["message"]["content"]
    except (KeyError, json.JSONDecodeError, IndexError, TypeError):
        return ""
    return content or ""


def ai_extract_transactions_from_text(
    text: str,
    provider: str,
    openai_api_key: Optional[str],
    openai_model: str,
    gemini_api_key: Optional[str],
    gemini_model: str,
) -> List[Dict[str, object]]:
    if not text:
        return []
    snippet = text.strip()
    if len(snippet) > 12000:
        snippet = snippet[:12000]
    prompt = (
        "Extrae transacciones de estados de cuenta bancarios, tarjetas de credito o inversiones. "
        "Responde solo en JSON con un objeto: {\"transactions\": [ ... ]}. "
        "Cada transaccion debe incluir fecha (YYYY-MM-DD), descripcion, monto (numero, "
        "negativo para cargos/compras/retiros, positivo para abonos/depositos/ventas) y confianza "
        "(0-1). Para inversiones usa el impacto neto en efectivo: compras negativas, ventas "
        "positivas, dividendos o intereses positivos, comisiones negativas. Ignora saldos, "
        "resumenes, totales del periodo y cuadros de posiciones."
        "\n\nTexto:\n"
        f"{snippet}"
    )
    raw = ""
    if provider == "gemini":
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.1, "maxOutputTokens": 600},
        }
        raw = gemini_generate_content(gemini_api_key or "", gemini_model, payload)
    else:
        raw = openai_chat_completion(
            openai_api_key or "",
            openai_model,
            [
                {
                    "role": "system",
                    "content": "Eres un asistente que extrae transacciones financieras con precisión.",
                },
                {"role": "user", "content": prompt},
            ],
            temperature=0.1,
            max_tokens=600,
        )
    payload = extract_json_payload(raw)
    if isinstance(payload, dict):
        items = payload.get("transactions") or []
    elif isinstance(payload, list):
        items = payload
    else:
        items = []
    transactions = []
    for item in items:
        if not isinstance(item, dict):
            continue
        date_val = normalize_date(item.get("fecha"))
        description = str(item.get("descripcion") or "").strip()
        amount = normalize_amount(item.get("monto"))
        if date_val and description and amount is not None:
            transactions.append(
                {
                    "fecha": date_val,
                    "descripcion": description,
                    "monto": float(amount),
                    "confianza": float(item.get("confianza") or 0.6),
                }
            )
    return transactions


def ai_transactions_to_df(ai_transactions: List[Dict[str, object]]) -> pd.DataFrame:
    if not ai_transactions:
        return pd.DataFrame()
    rows = []
    for item in ai_transactions:
        date_val = normalize_date(item.get("fecha"))
        description = str(item.get("descripcion") or "").strip()
        amount = normalize_amount(item.get("monto"))
        if date_val and description and amount is not None:
            rows.append(
                {
                    "fecha": date_val,
                    "descripcion": description,
                    "monto": float(amount),
                    "confianza": float(item.get("confianza") or 0.6),
                }
            )
    return pd.DataFrame(rows)


def reconcile_ai_validation(
    extracted: pd.DataFrame,
    ai_transactions: List[Dict[str, object]],
    max_missing_logs: int = 5,
) -> Tuple[pd.DataFrame, List[Dict[str, str]]]:
    if extracted.empty:
        return extracted, []
    extracted = extracted.copy()
    extracted["validacion_ia"] = "sin_validar"
    if not ai_transactions:
        return extracted, []
    def normalize_key(date_val: str, desc: str, amount: float) -> Tuple[str, str, float]:
        clean_desc = " ".join(str(desc).lower().split())
        return date_val, clean_desc, round(float(amount), 2)

    ai_keys = {
        normalize_key(tx["fecha"], tx["descripcion"], tx["monto"])
        for tx in ai_transactions
        if tx.get("fecha") and tx.get("descripcion") and tx.get("monto") is not None
    }
    extracted_keys = []
    for idx, row in extracted.iterrows():
        key = normalize_key(row.get("fecha"), row.get("descripcion"), row.get("monto"))
        extracted_keys.append(key)
        if key in ai_keys:
            extracted.at[idx, "validacion_ia"] = "confirmado"
        else:
            extracted.at[idx, "validacion_ia"] = "no_confirmado"

    missing_logs = []
    missing = [key for key in ai_keys if key not in set(extracted_keys)]
    for date_val, desc, amount in missing[:max_missing_logs]:
        missing_logs.append(
            {
                "archivo": "",
                "error": f"IA detectó transacción no extraída: {date_val} | {desc} | {amount}",
            }
        )
    return extracted, missing_logs


def fill_zero_amounts_with_ai(
    extracted: pd.DataFrame,
    ai_transactions: List[Dict[str, object]],
    max_fill_logs: int = 5,
) -> Tuple[pd.DataFrame, List[Dict[str, str]]]:
    if extracted.empty or not ai_transactions:
        return extracted, []
    if "monto" not in extracted.columns:
        return extracted, []
    extracted = extracted.copy()
    zero_mask = extracted["monto"].fillna(0).astype(float) == 0
    if not zero_mask.any():
        return extracted, []

    def normalize_key(date_val: str, desc: str) -> Tuple[str, str]:
        clean_desc = " ".join(str(desc).lower().split())
        return date_val, clean_desc

    ai_amounts: Dict[Tuple[str, str], float] = {}
    for tx in ai_transactions:
        date_val = tx.get("fecha")
        desc = tx.get("descripcion")
        amount = tx.get("monto")
        if not date_val or not desc or amount is None:
            continue
        ai_amounts[normalize_key(date_val, desc)] = float(amount)

    fill_logs = []
    for idx, row in extracted[zero_mask].iterrows():
        key = normalize_key(row.get("fecha"), row.get("descripcion"))
        ai_amount = ai_amounts.get(key)
        if ai_amount is None or ai_amount == 0:
            continue
        extracted.at[idx, "monto"] = ai_amount
        if len(fill_logs) < max_fill_logs:
            fill_logs.append(
                {
                    "archivo": "",
                    "error": (
                        "Monto en 0 corregido con IA: "
                        f"{row.get('fecha')} | {row.get('descripcion')} | {ai_amount}"
                    ),
                }
            )
    return extracted, fill_logs


def refine_descriptions_with_ai(
    extracted: pd.DataFrame,
    ai_transactions: List[Dict[str, object]],
    max_updates: int = 200,
    source_path: str = "",
) -> Tuple[pd.DataFrame, List[Dict[str, str]]]:
    if extracted.empty or not ai_transactions:
        return extracted, []
    if "descripcion" not in extracted.columns or "fecha" not in extracted.columns:
        return extracted, []

    extracted = extracted.copy()

    def normalize_key(date_val: str, amount: float) -> Tuple[str, float]:
        normalized_date = normalize_date(date_val) or str(date_val)
        return normalized_date, round(float(amount), 2)

    ai_map: Dict[Tuple[str, float], Tuple[str, float]] = {}
    for tx in ai_transactions:
        date_val = tx.get("fecha")
        desc = str(tx.get("descripcion") or "").strip()
        amount = tx.get("monto")
        confidence = float(tx.get("confianza") or 0.6)
        if not date_val or not desc or amount is None:
            continue
        key = normalize_key(date_val, float(amount))
        if key not in ai_map or confidence > ai_map[key][1]:
            ai_map[key] = (desc, confidence)

    if not ai_map:
        return extracted, []

    if "descripcion_original" not in extracted.columns:
        extracted["descripcion_original"] = ""

    logs = []
    updates = 0
    for idx, row in extracted.iterrows():
        try:
            key = normalize_key(row.get("fecha"), row.get("monto"))
        except (TypeError, ValueError):
            continue
        ai_match = ai_map.get(key)
        if not ai_match:
            continue
        ai_desc, ai_conf = ai_match
        current_desc = str(row.get("descripcion") or "").strip()
        if not current_desc:
            continue
        if ai_desc.strip() == current_desc:
            continue
        extracted.at[idx, "descripcion_original"] = current_desc
        extracted.at[idx, "descripcion"] = ai_desc.strip()
        updates += 1
        if len(logs) < 5:
            logs.append(
                {
                    "archivo": source_path,
                    "error": (
                        "Descripción ajustada por IA: "
                        f"{row.get('fecha')} | {current_desc} -> {ai_desc} "
                        f"(confianza {ai_conf:.2f})"
                    ),
                }
            )
        if updates >= max_updates:
            break

    return extracted, logs


def ai_categorize_transaction(
    description: str,
    amount: float,
    api_key: str,
    model: str,
) -> Optional[Tuple[str, str, float, List[str]]]:
    if not api_key:
        return None
    catalog_lines = [f"- {cat} / {subcat}" for cat, subcat in CATEGORY_CATALOG]
    payload = {
        "model": model,
        "temperature": 0.2,
        "max_tokens": 150,
        "messages": [
            {
                "role": "system",
                "content": (
                    "Eres un asistente financiero. Clasifica transacciones en categoria y subcategoria "
                    "usando solo las opciones proporcionadas. Responde en JSON con campos: "
                    "categoria, subcategoria, confianza (0-1), alternativas (lista de strings)."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Transaccion: '{description}' por monto {amount:.2f}.\n"
                    "Opciones disponibles:\n"
                    f"{chr(10).join(catalog_lines)}"
                ),
            },
        ],
    }
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        "https://api.openai.com/v1/chat/completions",
        data=data,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            body = response.read().decode("utf-8")
    except urllib.error.URLError:
        return None
    try:
        content = json.loads(body)["choices"][0]["message"]["content"]
        result = json.loads(content)
    except (KeyError, json.JSONDecodeError, IndexError, TypeError):
        return None
    category = result.get("categoria")
    subcategory = result.get("subcategoria")
    if not category or not subcategory:
        return None
    confidence = result.get("confianza")
    try:
        confidence = float(confidence) if confidence is not None else 0.6
    except (TypeError, ValueError):
        confidence = 0.6
    alternatives = result.get("alternativas") or []
    if not isinstance(alternatives, list):
        alternatives = []
    return category, subcategory, confidence, alternatives


def gemini_categorize_transaction(
    description: str,
    amount: float,
    api_key: str,
    model: str,
) -> Optional[Tuple[str, str, float, List[str]]]:
    if not api_key:
        return None
    catalog_lines = [f"- {cat} / {subcat}" for cat, subcat in CATEGORY_CATALOG]
    prompt = (
        "Clasifica la transacción en categoria y subcategoria usando solo las opciones listadas. "
        "Responde en JSON con campos: categoria, subcategoria, confianza (0-1), alternativas (lista)."
        "\n\n"
        f"Transaccion: '{description}' por monto {amount:.2f}.\n"
        "Opciones disponibles:\n"
        f"{chr(10).join(catalog_lines)}"
    )
    payload = {
        "contents": [
            {
                "role": "user",
                "parts": [{"text": prompt}],
            }
        ],
        "generationConfig": {
            "temperature": 0.2,
            "maxOutputTokens": 200,
        },
    }
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            body = response.read().decode("utf-8")
    except urllib.error.URLError:
        return None
    try:
        parts = json.loads(body)["candidates"][0]["content"]["parts"]
    except (KeyError, IndexError, TypeError, json.JSONDecodeError):
        return None
    text = " ".join(part.get("text", "") for part in parts if isinstance(part, dict))
    if not text:
        return None
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        text = match.group(0)
    try:
        result = json.loads(text)
    except json.JSONDecodeError:
        return None
    category = result.get("categoria")
    subcategory = result.get("subcategoria")
    if not category or not subcategory:
        return None
    confidence = result.get("confianza")
    try:
        confidence = float(confidence) if confidence is not None else 0.6
    except (TypeError, ValueError):
        confidence = 0.6
    alternatives = result.get("alternativas") or []
    if not isinstance(alternatives, list):
        alternatives = []
    return category, subcategory, confidence, alternatives


def detect_duplicate_documents(metas: List[DocumentMeta]) -> Tuple[List[DocumentMeta], List[Dict[str, str]]]:
    seen = {}
    duplicates = []
    for meta in metas:
        key = (meta.institution, meta.product, meta.period, meta.statement_date, meta.hash)
        if key in seen:
            meta.status = "Duplicado"
            duplicates.append({
                "documento": meta.path,
                "duplicado_de": seen[key],
            })
        else:
            seen[key] = meta.path
    return metas, duplicates


def similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, a.lower(), b.lower()).ratio()


def detect_duplicate_transactions(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["es_duplicado"] = False
    for idx, row in df.iterrows():
        if df.at[idx, "es_duplicado"]:
            continue
        candidates = df[(df["cuenta"] == row["cuenta"]) & (df.index > idx)]
        for cand_idx, cand in candidates.iterrows():
            date_a = pd.to_datetime(row["fecha"])
            date_b = pd.to_datetime(cand["fecha"])
            if abs((date_a - date_b).days) <= 1 and row["monto"] == cand["monto"]:
                if similarity(row["descripcion"], cand["descripcion"]) >= 0.85:
                    df.at[cand_idx, "es_duplicado"] = True
    return df


def detect_internal_transfers(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["es_transferencia_interna"] = False
    debits = df[df["monto"] < 0]
    credits = df[df["monto"] > 0]
    for idx, debit in debits.iterrows():
        debit_date = pd.to_datetime(debit["fecha"])
        possible = credits[(credits["moneda"] == debit["moneda"]) & (credits["cuenta"] != debit["cuenta"])]
        for credit_idx, credit in possible.iterrows():
            credit_date = pd.to_datetime(credit["fecha"])
            if abs((credit_date - debit_date).days) <= 2 and abs(credit["monto"] + debit["monto"]) <= 0.01:
                df.at[idx, "es_transferencia_interna"] = True
                df.at[credit_idx, "es_transferencia_interna"] = True
                df.at[idx, "contraparte"] = credit["cuenta"]
                df.at[credit_idx, "contraparte"] = debit["cuenta"]
                break
    return df


def build_outputs(transactions: pd.DataFrame, metas: List[DocumentMeta]) -> Dict[str, pd.DataFrame]:
    transactions = transactions.copy()
    if not transactions.empty:
        transactions.columns = [
            column.strip() if isinstance(column, str) else column
            for column in transactions.columns
        ]
    required_columns = {
        "fecha": "",
        "descripcion": "",
        "monto": 0.0,
        "moneda": "",
        "tipo": "",
        "categoria": None,
        "subcategoria": "",
        "confianza": 0.0,
        "alternativas": None,
        "validacion_ia": None,
        "titular": None,
        "cuenta": None,
        "documento": None,
        "es_duplicado": False,
        "es_transferencia_interna": False,
        "contraparte": None,
        "monto_base": None,
    }
    base_columns = {
        "fecha": "",
        "descripcion": "",
        "monto": 0.0,
        "moneda": "",
        "tipo": "",
        "categoria": "",
        "subcategoria": "",
        "confianza": 0.0,
        "alternativas": "",
        "validacion_ia": "",
        "titular": "",
        "cuenta": "",
        "documento": "",
        "es_duplicado": False,
        "es_transferencia_interna": False,
        "contraparte": "",
        "monto_base": 0.0,
    }
    if transactions.empty:
        transactions = pd.DataFrame(columns=list(required_columns.keys()))
    else:
        for column, default_value in required_columns.items():
            if column not in transactions.columns:
                transactions[column] = default_value

    if "monto_base" in transactions.columns and transactions["monto_base"].isna().all():
        if "monto" in transactions.columns:
            transactions["monto_base"] = transactions["monto"]

    if transactions.empty:
        transactions = pd.DataFrame(columns=base_columns.keys())

    for column, default in base_columns.items():
        if column not in transactions.columns:
            transactions[column] = default

    if "monto_base" in transactions.columns and "monto" in transactions.columns:
        monto_base = pd.to_numeric(transactions["monto_base"], errors="coerce")
        monto = pd.to_numeric(transactions["monto"], errors="coerce")
        transactions["monto_base"] = monto_base.fillna(monto).fillna(0.0)

    transactions["fecha"] = transactions["fecha"].astype(str)
    transactions["mes"] = transactions["fecha"].str.slice(0, 7)
    for column, default in {
        "mes": "",
        "titular": "",
        "categoria": "",
        "monto_base": 0.0,
    }.items():
        if column not in transactions.columns:
            transactions[column] = default
    pnl = transactions[~transactions["es_transferencia_interna"]]
    for column in ("mes", "titular", "categoria"):
        if column not in pnl.columns:
            pnl[column] = ""
    if "monto_base" not in pnl.columns:
        pnl["monto_base"] = 0.0
    pnl = pnl.groupby(["mes", "titular", "categoria"], dropna=False)["monto_base"].sum().reset_index()

    for column in ("mes", "titular"):
        if column not in transactions.columns:
            transactions[column] = ""
    if "monto_base" not in transactions.columns:
        transactions["monto_base"] = 0.0
    cashflow = transactions.groupby(["mes", "titular"], dropna=False)["monto_base"].sum().reset_index()

    balance_rows = []
    for meta in metas:
        balance_rows.append({
            "fecha": meta.statement_date,
            "titular": meta.holder,
            "activo_efectivo": None,
            "activo_inversiones": None,
            "pasivo_tarjetas": None,
            "pasivo_prestamos": None,
            "patrimonio": None,
            "fuente": meta.path,
            "estimado": True,
        })
    balance = pd.DataFrame(balance_rows)

    pendientes = transactions[transactions["confianza"] < 0.7].copy()

    return {
        "Transacciones": transactions,
        "PnL_Mensual": pnl,
        "Cashflow_Mensual": cashflow,
        "Balance_Mensual": balance,
        "PendientesRevision": pendientes,
    }


def generate_summary(transactions: pd.DataFrame) -> str:
    if transactions.empty:
        return "No se encontraron transacciones para generar el resumen ejecutivo."
    transactions = transactions.copy()
    transactions["fecha"] = pd.to_datetime(transactions["fecha"])
    last_month = transactions["fecha"].max().to_period("M")
    ytd = transactions["fecha"].dt.year == transactions["fecha"].max().year
    last_month_data = transactions[transactions["fecha"].dt.to_period("M") == last_month]
    ytd_data = transactions[ytd]
    top_last = (
        last_month_data[last_month_data["monto"] < 0]
        .groupby("categoria")["monto"]
        .sum()
        .abs()
        .sort_values(ascending=False)
        .head(10)
    )
    top_ytd = (
        ytd_data[ytd_data["monto"] < 0]
        .groupby("categoria")["monto"]
        .sum()
        .abs()
        .sort_values(ascending=False)
        .head(10)
    )
    summary = ["Resumen ejecutivo:"]
    summary.append("Top 10 categorías de gasto último mes:")
    for cat, amount in top_last.items():
        summary.append(f"- {cat}: {amount:.2f}")
    summary.append("Top 10 categorías de gasto YTD:")
    for cat, amount in top_ytd.items():
        summary.append(f"- {cat}: {amount:.2f}")
    summary.append("Alertas: revisar transacciones duplicadas y suscripciones recurrentes detectadas.")
    return "\n".join(summary)


def process_folder(
    input_dir: str,
    output_path: str,
    use_ai: bool = False,
    ai_provider: str = "openai",
    openai_model: str = "gpt-4o-mini",
    openai_api_key: Optional[str] = None,
    gemini_api_key: Optional[str] = None,
    gemini_model: str = "gemini-1.5-flash",
    progress_callback: ProgressCallback = None,
    use_ai_ocr: bool = False,
    ocr_mode: str = "auto",
    use_ai_validation: bool = False,
    use_ai_extraction: bool = False,
    use_ai_postprocess: bool = False,
) -> Tuple[pd.DataFrame, List[DocumentMeta], List[Dict[str, str]], List[Dict[str, str]]]:
    metas = []
    logs = []
    all_transactions = []
    supported_exts = (".pdf", ".csv", ".xls", ".xlsx")
    candidate_files = []
    for root, _, files in os.walk(input_dir):
        for filename in files:
            if filename.startswith("."):
                continue
            path = os.path.join(root, filename)
            ext = os.path.splitext(filename)[1].lower()
            if ext not in supported_exts:
                continue
            candidate_files.append((path, filename, ext))

    total_files = len(candidate_files)
    for index, (path, filename, ext) in enumerate(candidate_files, start=1):
        notify_progress(
            progress_callback,
            {
                "event": "file_start",
                "path": path,
                "filename": filename,
                "index": index,
                "total": total_files,
                "ext": ext,
            },
        )
        text = ""
        if ext == ".pdf":
            text = extract_text_from_pdf(
                path,
                gemini_api_key=gemini_api_key,
                gemini_model=gemini_model,
                progress_callback=progress_callback,
                use_ai_ocr=use_ai_ocr,
                ocr_mode=ocr_mode,
            )
        meta = detect_metadata(text, filename, path)
        metas.append(meta)
        try:
            if ext == ".pdf":
                fallback_year = infer_year_from_meta(meta)
                df = extract_transactions_from_pdf(
                    path,
                    fallback_year=fallback_year,
                    progress_callback=progress_callback,
                    use_ai_ocr=use_ai_ocr,
                    gemini_api_key=gemini_api_key,
                    gemini_model=gemini_model,
                    ocr_mode=ocr_mode,
                )
            else:
                df = extract_transactions_from_df(read_table_file(path))
            ai_transactions: List[Dict[str, object]] = []
            if text and (use_ai_extraction or use_ai_validation):
                ai_transactions = ai_extract_transactions_from_text(
                    text,
                    provider=ai_provider,
                    openai_api_key=openai_api_key,
                    openai_model=openai_model,
                    gemini_api_key=gemini_api_key,
                    gemini_model=gemini_model,
                )
            if use_ai_extraction and df.empty and ai_transactions:
                df = ai_transactions_to_df(ai_transactions)
            if use_ai_extraction and text and not df.empty and ai_transactions:
                df, fill_logs = fill_zero_amounts_with_ai(df, ai_transactions)
                for entry in fill_logs:
                    logs.append(
                        {
                            "archivo": path,
                            "error": entry.get("error", "Monto cero sin corrección IA."),
                        }
                    )
            if use_ai_validation and text and not df.empty:
                df, validation_logs = reconcile_ai_validation(df, ai_transactions)
                for entry in validation_logs:
                    logs.append(
                        {
                            "archivo": path,
                            "error": entry.get("error", "Validación IA incompleta."),
                        }
                    )
            if use_ai_postprocess and text and not df.empty and ai_transactions:
                df, refine_logs = refine_descriptions_with_ai(
                    df,
                    ai_transactions,
                    source_path=path,
                )
                for entry in refine_logs:
                    logs.append(
                        {
                            "archivo": path,
                            "error": entry.get("error", "Descripción ajustada con IA."),
                        }
                    )
            if not df.empty:
                if "validacion_ia" not in df.columns:
                    df["validacion_ia"] = "sin_validar"
                df["documento"] = path
                df["cuenta"] = meta.product
                df["moneda"] = meta.currency or BASE_CURRENCY
                df["titular"] = meta.holder or "Desconocido"
                all_transactions.append(df)
        except Exception as exc:
            logs.append({"archivo": path, "error": str(exc)})
            notify_progress(
                progress_callback,
                {
                    "event": "file_error",
                    "path": path,
                    "filename": filename,
                    "error": str(exc),
                },
            )
        notify_progress(
            progress_callback,
            {
                "event": "file_end",
                "path": path,
                "filename": filename,
                "index": index,
                "total": total_files,
            },
        )

    metas, duplicated_docs = detect_duplicate_documents(metas)
    transactions = pd.concat(all_transactions, ignore_index=True) if all_transactions else pd.DataFrame()

    if not transactions.empty:
        ai_cache: Dict[Tuple[str, float], Tuple[str, str, float, List[str]]] = {}

        def categorize_row(row: pd.Series):
            base = categorize_transaction(row["descripcion"], row["monto"], DEFAULT_MERCHANT_RULES)
            if not use_ai or base[2] >= 0.75:
                return base
            cache_key = (row["descripcion"], row["monto"])
            if cache_key in ai_cache:
                return ai_cache[cache_key]
            if ai_provider == "gemini":
                ai_result = gemini_categorize_transaction(
                    row["descripcion"],
                    row["monto"],
                    gemini_api_key or "",
                    gemini_model,
                )
            else:
                ai_result = ai_categorize_transaction(
                    row["descripcion"],
                    row["monto"],
                    openai_api_key or "",
                    openai_model,
                )
            if ai_result:
                ai_cache[cache_key] = ai_result
                return ai_result
            return base

        transactions["tipo"] = transactions["monto"].apply(lambda x: "credito" if x > 0 else "debito")
        categorized = transactions.apply(categorize_row, axis=1, result_type="expand")
        transactions[["categoria", "subcategoria", "confianza", "alternativas"]] = categorized
        transactions["monto_base"] = transactions["monto"]
        transactions = detect_duplicate_transactions(transactions)
        transactions = detect_internal_transfers(transactions)
    outputs = build_outputs(transactions, metas)

    params_df = pd.DataFrame({
        "personas": ["Titular A", "Titular B"],
        "moneda_base": [BASE_CURRENCY, None],
    })
    categorias_df = pd.DataFrame(CATEGORY_CATALOG, columns=["categoria", "subcategoria"])
    reglas_df = pd.DataFrame(
        [
            {"merchant": k, "categoria": v[0], "subcategoria": v[1], "confianza": v[2]}
            for k, v in DEFAULT_MERCHANT_RULES.items()
        ]
    )
    documentos_df = pd.DataFrame([
        {
            "archivo": meta.path,
            "institucion": meta.institution,
            "producto": meta.product,
            "ultimos4": meta.last4,
            "moneda": meta.currency,
            "periodo": meta.period,
            "fecha_corte": meta.statement_date,
            "fecha_pago": meta.due_date,
            "titular": meta.holder,
            "tipo": meta.doc_type,
            "status": meta.status,
            "hash": meta.hash,
        }
        for meta in metas
    ])

    with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
        params_df.to_excel(writer, sheet_name="Parametros", index=False)
        categorias_df.to_excel(writer, sheet_name="Categorias", index=False)
        reglas_df.to_excel(writer, sheet_name="ReglasCategorias", index=False)
        documentos_df.to_excel(writer, sheet_name="Documentos", index=False)
        outputs["Transacciones"].to_excel(writer, sheet_name="Transacciones", index=False)
        outputs["PnL_Mensual"].to_excel(writer, sheet_name="PnL_Mensual", index=False)
        outputs["Cashflow_Mensual"].to_excel(writer, sheet_name="Cashflow_Mensual", index=False)
        outputs["Balance_Mensual"].to_excel(writer, sheet_name="Balance_Mensual", index=False)
        outputs["PendientesRevision"].to_excel(writer, sheet_name="PendientesRevision", index=False)
        pd.DataFrame(duplicated_docs).to_excel(writer, sheet_name="DocumentosDuplicados", index=False)
        pd.DataFrame(logs).to_excel(writer, sheet_name="Logs", index=False)

    summary_path = os.path.splitext(output_path)[0] + "_Resumen.txt"
    with open(summary_path, "w", encoding="utf-8") as handle:
        handle.write(generate_summary(transactions))
    return transactions, metas, duplicated_docs, logs


def running_in_streamlit() -> bool:
    streamlit_env_keys = {
        "STREAMLIT_SERVER_PORT",
        "STREAMLIT_SERVER_ADDRESS",
        "STREAMLIT_SERVER_HEADLESS",
        "STREAMLIT_SERVER_RUN_ON_SAVE",
    }
    if any(key in os.environ for key in streamlit_env_keys):
        return True
    return any(module.startswith("streamlit") for module in sys.modules)


def render_streamlit_notice() -> None:
    import streamlit as st

    st.set_page_config(
        page_title="App de control financiero - Finanzas Angeles Delgado",
        layout="centered",
    )
    st.title("App de control financiero de Finanzas Angeles Delgado")
    st.warning(
        "Este archivo es el motor de procesamiento (CLI). Para usar la interfaz web, "
        "configura la app con `app_ui.py` o `ui_app.py` como archivo principal."
    )
    st.markdown(
        """
        **Sugerencias rápidas**

        - Streamlit Cloud → *Main file path*: `app_ui.py`
        - CLI local → `python estado_financiero.py <carpeta_documentos>`
        """
    )


def main() -> None:
    if running_in_streamlit() and len(sys.argv) == 1:
        render_streamlit_notice()
        return

    parser = argparse.ArgumentParser(
        description="Consolidar el control financiero familiar.",
    )
    parser.add_argument("input_dir", nargs="?", help="Carpeta con documentos PDF/CSV/XLSX")
    parser.add_argument(
        "--output",
        default="EstadoFinanciero.xlsx",
        help="Ruta del archivo Excel de salida",
    )
    parser.add_argument(
        "--use-ai",
        action="store_true",
        help="Usar IA (OpenAI o Gemini) para categorizar transacciones con baja confianza.",
    )
    parser.add_argument(
        "--ai-provider",
        choices=("openai", "gemini"),
        default="openai",
        help="Proveedor IA para categorizar transacciones (openai o gemini).",
    )
    parser.add_argument(
        "--openai-model",
        default="gpt-4o-mini",
        help="Modelo OpenAI para clasificación IA.",
    )
    parser.add_argument(
        "--gemini-model",
        default="gemini-1.5-flash",
        help="Modelo Gemini para OCR.",
    )
    parser.add_argument(
        "--gemini-api-key",
        default=os.getenv("GEMINI_API_KEY", ""),
        help="API key Gemini (o usa GEMINI_API_KEY).",
    )
    parser.add_argument(
        "--use-ai-ocr",
        action="store_true",
        help="Usar OCR con IA (Gemini) para reforzar la lectura de PDFs.",
    )
    parser.add_argument(
        "--ocr-mode",
        choices=("auto", "force"),
        default="auto",
        help="auto: solo OCR IA cuando falte texto. force: OCR IA en todas las páginas.",
    )
    parser.add_argument(
        "--use-ai-validation",
        action="store_true",
        help="Validar transacciones con IA a partir del texto OCR.",
    )
    parser.add_argument(
        "--use-ai-extraction",
        action="store_true",
        help="Usar IA para extraer transacciones cuando no se detecten tablas.",
    )
    parser.add_argument(
        "--use-ai-postprocess",
        action="store_true",
        help="Reprocesar descripciones con IA antes de guardar resultados.",
    )
    parser.add_argument(
        "--save-history",
        action="store_true",
        help="Guardar transacciones y documentos procesados en el histórico local.",
    )
    args = parser.parse_args()
    if not args.input_dir:
        parser.print_help()
        return
    transactions, metas, _, _ = process_folder(
        args.input_dir,
        args.output,
        use_ai=args.use_ai,
        ai_provider=args.ai_provider,
        openai_model=args.openai_model,
        openai_api_key=os.getenv("OPENAI_API_KEY"),
        gemini_api_key=args.gemini_api_key or None,
        gemini_model=args.gemini_model,
        use_ai_ocr=args.use_ai_ocr,
        ocr_mode=args.ocr_mode,
        use_ai_validation=args.use_ai_validation,
        use_ai_extraction=args.use_ai_extraction,
        use_ai_postprocess=args.use_ai_postprocess,
    )
    if args.save_history:
        save_history(transactions, metas)


if __name__ == "__main__":
    main()
