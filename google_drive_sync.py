import io
import json
import os
import re
from dataclasses import dataclass
from typing import Optional, Tuple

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


def get_drive_service() -> Tuple[Optional[object], Optional[str]]:
    info, error = load_service_account_info()
    if error:
        return None, error
    credentials = Credentials.from_service_account_info(info, scopes=DRIVE_SCOPES)
    service = build("drive", "v3", credentials=credentials, cache_discovery=False)
    return service, None


def resolve_folder_id(service: object, config: DriveConfig) -> Tuple[Optional[str], Optional[str]]:
    if config.folder_id:
        return config.folder_id, None
    query = (
        "mimeType='application/vnd.google-apps.folder' "
        f"and name='{config.folder_name}' and trashed=false"
    )
    response = service.files().list(q=query, fields="files(id, name)", pageSize=1).execute()
    files = response.get("files", [])
    if files:
        return files[0]["id"], None
    metadata = {"name": config.folder_name, "mimeType": "application/vnd.google-apps.folder"}
    created = service.files().create(body=metadata, fields="id").execute()
    return created.get("id"), None


def find_file_in_folder(service: object, folder_id: str, filename: str) -> Optional[str]:
    query = (
        f"'{folder_id}' in parents and name='{filename}' and trashed=false"
    )
    response = service.files().list(q=query, fields="files(id, name)", pageSize=1).execute()
    files = response.get("files", [])
    if not files:
        return None
    return files[0]["id"]


def download_file(service: object, file_id: str, target_path: str) -> Tuple[bool, Optional[str]]:
    request = service.files().get_media(fileId=file_id)
    with io.FileIO(target_path, "wb") as handle:
        downloader = MediaIoBaseDownload(handle, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()
    return True, None


def upload_file(
    service: object,
    folder_id: str,
    filename: str,
    local_path: str,
    mime_type: str = "application/x-sqlite3",
) -> Tuple[bool, Optional[str]]:
    file_id = find_file_in_folder(service, folder_id, filename)
    media = MediaFileUpload(local_path, mimetype=mime_type, resumable=False)
    try:
        if file_id:
            service.files().update(fileId=file_id, media_body=media).execute()
            return True, None
        metadata = {"name": filename, "parents": [folder_id]}
        service.files().create(body=metadata, media_body=media, fields="id").execute()
        return True, None
    except HttpError as exc:
        return False, f"Error al subir a Google Drive: {exc}"
