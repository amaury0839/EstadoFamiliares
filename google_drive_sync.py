import io
import json
import os
import re
from dataclasses import dataclass
from typing import Optional, Tuple, Dict, Any

from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload


DRIVE_SCOPES = ["https://www.googleapis.com/auth/drive"]


@dataclass(frozen=True)
class DriveConfig:
    folder_id: Optional[str]
    folder_name: str
    db_name: str
    shared_drive_id: Optional[str] = None
    delegate_subject: Optional[str] = None


def load_service_account_info() -> Tuple[Optional[dict], Optional[str]]:
    json_blob = os.getenv("GOOGLE_DRIVE_SERVICE_ACCOUNT_JSON", "").strip()
    file_path = os.getenv("GOOGLE_DRIVE_SERVICE_ACCOUNT_FILE", "").strip()
    if json_blob:
        try:
            return json.loads(json_blob), None
        except json.JSONDecodeError as exc:
            sanitized = _sanitize_service_account_json(json_blob)
            if sanitized != json_blob:
                try:
                    return json.loads(sanitized), None
                except json.JSONDecodeError:
                    pass
            return None, f"JSON inválido en GOOGLE_DRIVE_SERVICE_ACCOUNT_JSON: {exc}"
    if file_path:
        if not os.path.exists(file_path):
            return None, "GOOGLE_DRIVE_SERVICE_ACCOUNT_FILE no existe."
        try:
            with open(file_path, "r", encoding="utf-8") as handle:
                return json.load(handle), None
        except (OSError, json.JSONDecodeError) as exc:
            return None, f"No se pudo leer la credencial de servicio: {exc}"
    return None, "Faltan credenciales de Google Drive."


def _sanitize_service_account_json(raw: str) -> str:
    match = re.search(r'("private_key"\s*:\s*")(.+?)(")', raw, flags=re.DOTALL)
    if not match:
        return raw
    key_body = match.group(2)
    if "\n" not in key_body and "\r" not in key_body:
        return raw
    normalized_key = key_body.replace("\r\n", "\n").replace("\n", "\\n")
    return f"{raw[:match.start(2)]}{normalized_key}{raw[match.end(2):]}"


def get_drive_service(delegate_subject: Optional[str] = None) -> Tuple[Optional[object], Optional[str]]:
    info, error = load_service_account_info()
    if error:
        return None, error
    credentials = Credentials.from_service_account_info(info, scopes=DRIVE_SCOPES)
    delegate_subject = (delegate_subject or os.getenv("GOOGLE_DRIVE_DELEGATE_SUBJECT", "")).strip()
    if delegate_subject:
        credentials = credentials.with_subject(delegate_subject)
    service = build("drive", "v3", credentials=credentials, cache_discovery=False)
    return service, None


def resolve_folder_id(service: object, config: DriveConfig) -> Tuple[Optional[str], Optional[str]]:
    if not config.folder_id and not config.shared_drive_id and not config.delegate_subject:
        return (
            None,
            "La cuenta de servicio no tiene cuota en Mi unidad. "
            "Configura GOOGLE_DRIVE_SHARED_DRIVE_ID o GOOGLE_DRIVE_DELEGATE_SUBJECT "
            "para continuar.",
        )
    resolved_folder_id, shared_drive_id, error = _resolve_drive_context(
        service,
        config.folder_id,
        config.shared_drive_id,
    )
    if error:
        return None, error
    if resolved_folder_id:
        return resolved_folder_id, None
    if config.folder_id:
        return config.folder_id, None
    if config.shared_drive_id:
        inferred_drive_id = _infer_shared_drive_id(service, config.shared_drive_id)
        if inferred_drive_id:
            return config.shared_drive_id, None
    shared_drive_id = _normalize_shared_drive_id(service, config.shared_drive_id, None)
    query = (
        "mimeType='application/vnd.google-apps.folder' "
        f"and name='{config.folder_name}' and trashed=false"
    )
    list_kwargs = {
        "q": query,
        "fields": "files(id, name)",
        "pageSize": 1,
        "supportsAllDrives": True,
        "includeItemsFromAllDrives": True,
    }
    if shared_drive_id:
        list_kwargs.update(
            {
                "corpora": "drive",
                "driveId": shared_drive_id,
            }
        )
    response = service.files().list(**list_kwargs).execute()
    files = response.get("files", [])
    if files:
        return files[0]["id"], None
    metadata = {"name": config.folder_name, "mimeType": "application/vnd.google-apps.folder"}
    if config.shared_drive_id:
        metadata["parents"] = [config.shared_drive_id]
    elif shared_drive_id:
        metadata["parents"] = [shared_drive_id]
    create_kwargs = {
        "body": metadata,
        "fields": "id",
        "supportsAllDrives": True,
    }
    if shared_drive_id:
        create_kwargs["driveId"] = shared_drive_id
    created = service.files().create(**create_kwargs).execute()
    return created.get("id"), None


def _infer_shared_drive_id(service: object, folder_id: str) -> Optional[str]:
    try:
        response = (
            service.files()
            .get(fileId=folder_id, fields="driveId", supportsAllDrives=True)
            .execute()
        )
    except HttpError:
        return None
    drive_id = response.get("driveId")
    if isinstance(drive_id, str) and drive_id.strip():
        return drive_id
    return None


def _normalize_shared_drive_id(
    service: object,
    shared_drive_id: Optional[str],
    folder_id: Optional[str],
) -> Optional[str]:
    if shared_drive_id:
        inferred = _infer_shared_drive_id(service, shared_drive_id)
        if inferred:
            return inferred
        return shared_drive_id
    if folder_id:
        return _infer_shared_drive_id(service, folder_id)
    return None


def _resolve_drive_context(
    service: object,
    folder_id: Optional[str],
    shared_drive_id: Optional[str],
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    inferred_from_folder = _infer_shared_drive_id(service, folder_id) if folder_id else None

    shared_drive_as_drive_id = None
    shared_drive_as_folder_id = None
    if shared_drive_id:
        inferred_from_shared = _infer_shared_drive_id(service, shared_drive_id)
        if inferred_from_shared:
            shared_drive_as_folder_id = shared_drive_id
            shared_drive_as_drive_id = inferred_from_shared
        else:
            shared_drive_as_drive_id = shared_drive_id

    if folder_id:
        if shared_drive_as_drive_id and inferred_from_folder:
            if shared_drive_as_drive_id != inferred_from_folder:
                return (
                    None,
                    None,
                    "GOOGLE_DRIVE_FOLDER_ID no pertenece a la unidad compartida indicada.",
                )
        if shared_drive_as_drive_id and not inferred_from_folder:
            return folder_id, None, None
        return folder_id, inferred_from_folder or shared_drive_as_drive_id, None

    if shared_drive_as_folder_id:
        return shared_drive_as_folder_id, shared_drive_as_drive_id, None

    return None, shared_drive_as_drive_id, None


def find_file_in_folder(
    service: object, folder_id: str, filename: str, shared_drive_id: Optional[str] = None
) -> Optional[str]:
    _, resolved_drive_id, error = _resolve_drive_context(service, folder_id, shared_drive_id)
    if error:
        return None
    resolved_drive_id = _normalize_shared_drive_id(service, shared_drive_id, folder_id)
    query = f"'{folder_id}' in parents and name='{filename}' and trashed=false"
    list_kwargs = {
        "q": query,
        "fields": "files(id, name)",
        "pageSize": 1,
        "supportsAllDrives": True,
        "includeItemsFromAllDrives": True,
    }
    if resolved_drive_id:
        list_kwargs.update(
            {
                "corpora": "drive",
                "driveId": resolved_drive_id,
            }
        )
    response = service.files().list(**list_kwargs).execute()
    files = response.get("files", [])
    if not files:
        return None
    return files[0]["id"]


def download_file(service: object, file_id: str, target_path: str) -> Tuple[bool, Optional[str]]:
    request = service.files().get_media(fileId=file_id, supportsAllDrives=True)
    with io.FileIO(target_path, "wb") as handle:
        downloader = MediaIoBaseDownload(handle, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()
    return True, None


def _format_quota_error(exc: Optional[Exception] = None) -> str:
    message = (
        "Error al subir a Google Drive: la cuenta de servicio no tiene cuota en Mi unidad. "
        "Usa una unidad compartida (shared drive) o delegación OAuth. "
        "Configura GOOGLE_DRIVE_SHARED_DRIVE_ID si trabajas con una unidad compartida "
        "o GOOGLE_DRIVE_DELEGATE_SUBJECT si usarás delegación."
    )
    if exc:
        return f"{message} Detalle: {exc}"
    return message


def upload_file(
    service: object,
    folder_id: str,
    filename: str,
    local_path: str,
    mime_type: str = "application/x-sqlite3",
    shared_drive_id: Optional[str] = None,
    delegate_subject: Optional[str] = None,
) -> Tuple[bool, Optional[str]]:
    if not delegate_subject and not shared_drive_id:
        inferred_drive = _infer_shared_drive_id(service, folder_id)
        if not inferred_drive:
            return False, _format_quota_error()
    _, resolved_drive_id, error = _resolve_drive_context(service, folder_id, shared_drive_id)
    if error:
        return False, error
    resolved_drive_id = _normalize_shared_drive_id(service, shared_drive_id, folder_id)
    try:
        file_id = find_file_in_folder(service, folder_id, filename, resolved_drive_id)
    except HttpError as exc:
        return False, f"Error al buscar el archivo en Google Drive: {exc}"
    media = MediaFileUpload(local_path, mimetype=mime_type, resumable=False)
    try:
        if file_id:
            service.files().update(
                fileId=file_id,
                media_body=media,
                supportsAllDrives=True,
            ).execute()
            return True, None
        metadata = {"name": filename, "parents": [folder_id]}
        create_kwargs = {
            "body": metadata,
            "media_body": media,
            "fields": "id",
            "supportsAllDrives": True,
        }
        service.files().create(**create_kwargs).execute()
        return True, None
    except HttpError as exc:
        if exc.status_code == 403:
            try:
                payload = json.loads(exc.content.decode("utf-8"))
                errors = payload.get("error", {}).get("errors", [])
            except (json.JSONDecodeError, AttributeError):
                errors = []
            if any(error.get("reason") == "storageQuotaExceeded" for error in errors):
                return False, _format_quota_error(exc)
        return False, f"Error al subir a Google Drive: {exc}"


def get_drive_file_info(
    service: object,
    folder_id: str,
    filename: str,
    shared_drive_id: Optional[str] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    _, resolved_drive_id, error = _resolve_drive_context(service, folder_id, shared_drive_id)
    if error:
        return None, error
    resolved_drive_id = _normalize_shared_drive_id(service, shared_drive_id, folder_id)
    try:
        file_id = find_file_in_folder(service, folder_id, filename, resolved_drive_id)
    except HttpError as exc:
        return None, f"Error al buscar el archivo en Google Drive: {exc}"
    if not file_id:
        return None, None
    try:
        metadata = (
            service.files()
            .get(
                fileId=file_id,
                fields="id,name,modifiedTime,size,md5Checksum",
                supportsAllDrives=True,
            )
            .execute()
        )
    except HttpError as exc:
        return None, f"Error al obtener metadata de Google Drive: {exc}"
    if not isinstance(metadata, dict):
        return None, "Respuesta inesperada al obtener metadata de Google Drive."
    return metadata, None


def delete_file_in_folder(
    service: object,
    folder_id: str,
    filename: str,
    shared_drive_id: Optional[str] = None,
) -> Tuple[bool, Optional[str]]:
    _, resolved_drive_id, error = _resolve_drive_context(service, folder_id, shared_drive_id)
    if error:
        return False, error
    resolved_drive_id = _normalize_shared_drive_id(service, shared_drive_id, folder_id)
    try:
        file_id = find_file_in_folder(service, folder_id, filename, resolved_drive_id)
    except HttpError as exc:
        return False, f"Error al buscar el archivo en Google Drive: {exc}"
    if not file_id:
        return True, "No hay archivo para eliminar en Drive."
    try:
        service.files().delete(fileId=file_id, supportsAllDrives=True).execute()
    except HttpError as exc:
        if _is_drive_not_found(exc):
            return True, "No hay archivo para eliminar en Drive."
        return False, f"No se pudo eliminar la BD en Google Drive: {exc}"
    return True, "BD eliminada en Google Drive."


def _is_drive_not_found(exc: HttpError) -> bool:
    status = getattr(getattr(exc, "resp", None), "status", None)
    if status == 404:
        return True
    try:
        payload = json.loads(exc.content.decode("utf-8"))
    except (AttributeError, ValueError, TypeError):
        return False
    errors = payload.get("error", {}).get("errors", [])
    return any(error.get("reason") == "notFound" for error in errors)


def validate_drive_connection(service: object, config: DriveConfig) -> Tuple[bool, str]:
    drive_name = ""
    if config.shared_drive_id:
        drive_id = _normalize_shared_drive_id(service, config.shared_drive_id, config.folder_id)
        if drive_id:
            try:
                drive_info = service.drives().get(driveId=drive_id, fields="id,name").execute()
                drive_name = str(drive_info.get("name") or "")
            except HttpError as exc:
                return False, f"Error al acceder a la unidad compartida: {exc}"

    folder_id, error = resolve_folder_id(service, config)
    if error:
        return False, error
    message = "Conexión exitosa"
    if drive_name:
        message += f" a la unidad compartida '{drive_name}'."
    if folder_id:
        message += f" Carpeta ID: {folder_id}."
    return True, message
