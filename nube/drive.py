"""Entrada con Google y archivos en Drive.

El permiso que se pide (`drive.file`) deja ver y tocar sólo los archivos que
creó esta app; el resto del Drive queda fuera de su alcance.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import time
import uuid
from pathlib import Path
from typing import Protocol
from urllib.parse import urlencode

import httpx

SCOPE = "https://www.googleapis.com/auth/drive.file"
FOLDER = "application/vnd.google-apps.folder"
FILES = "https://www.googleapis.com/drive/v3/files"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
TOKEN = "https://oauth2.googleapis.com/token"


class PermissionLost(Exception):
    """Google ya no acepta el permiso guardado: hay que volver a entrar."""


class DriveError(Exception):
    pass


# ----------------------------------------------------------------- entrada --

def login_url(redirect: str, state: str) -> str:
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
        "client_id": os.environ["GOOGLE_CLIENT_ID"], "redirect_uri": redirect, "response_type": "code",
        "scope": f"openid email {SCOPE}", "access_type": "offline", "prompt": "consent", "state": state})


def finish_login(code: str, redirect: str) -> dict:
    """Cambia el código de Google por los datos de quien entró y su permiso de Drive."""
    answer = httpx.post(TOKEN, timeout=20, data={
        "client_id": os.environ["GOOGLE_CLIENT_ID"], "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
        "code": code, "grant_type": "authorization_code", "redirect_uri": redirect})
    if answer.status_code != 200:
        raise PermissionLost("Google no confirmó la entrada. Probá de nuevo.")
    data = answer.json()
    # El id_token llega directo de Google por conexión segura: no hace falta verificar la firma.
    part = data["id_token"].split(".")[1]
    person = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    return {"uid": person["sub"], "email": person["email"].lower() if person.get("email_verified") else "",
            "refresh": data.get("refresh_token"), "drive": SCOPE in data.get("scope", "").split()}


_tokens: dict[str, tuple[str, float]] = {}


def access_token(refresh: str) -> str:
    """Permiso de una hora. Se recuerda mientras el servidor siga despierto."""
    token, until = _tokens.get(refresh, ("", 0))
    if until - 600 > time.time():
        return token
    answer = httpx.post(TOKEN, timeout=20, data={
        "client_id": os.environ["GOOGLE_CLIENT_ID"], "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
        "refresh_token": refresh, "grant_type": "refresh_token"})
    if answer.status_code in (400, 401):
        raise PermissionLost("Google pide que vuelvas a entrar con tu cuenta.")
    if answer.status_code != 200:
        raise DriveError("Google no contestó bien. Probá de nuevo en un rato.")
    data = answer.json()
    _tokens[refresh] = (data["access_token"], time.time() + data["expires_in"])
    return data["access_token"]


# ------------------------------------------------------------------- Drive --

class Drive(Protocol):
    def folder(self, name: str, parent: str | None = None) -> str: ...
    def start_upload(self, name: str, parent: str, mime: str, size: int, origin: str) -> str: ...
    def upload(self, source: Path, name: str, parent: str, mime: str = "audio/mpeg") -> str: ...
    def download(self, file_id: str, dest: Path) -> None: ...
    def move(self, file_id: str, name: str, old: str, new: str) -> None: ...
    def exists(self, file_id: str) -> bool: ...
    def trash(self, file_id: str) -> None: ...
    def delete(self, file_id: str) -> None: ...
    def token(self) -> str: ...


class GoogleDrive:
    def __init__(self, refresh: str):
        self.refresh = refresh
        self.http = httpx.Client(timeout=httpx.Timeout(60, connect=15))

    def token(self) -> str:
        return access_token(self.refresh)

    def _call(self, method: str, url: str, **options) -> httpx.Response:
        headers = options.pop("headers", {})
        for wait in (1, 3, 8, None):
            try:
                answer = self.http.request(method, url, headers=headers | {"Authorization": f"Bearer {self.token()}"},
                                           **options)
            except httpx.TransportError as exc:
                if wait is None:
                    raise DriveError("No se pudo hablar con Google Drive.") from exc
            else:
                if answer.status_code < 400:
                    return answer
                busy = answer.status_code in (429, 500, 502, 503, 504) or (
                    answer.status_code == 403 and "ateLimitExceeded" in answer.text)
                if "storageQuotaExceeded" in answer.text:
                    raise DriveError("Tu Google Drive está lleno. Hacé lugar y tocá Reanudar.")
                if not busy or wait is None:
                    raise DriveError(f"Google Drive contestó con un error ({answer.status_code}).")
            time.sleep(wait)
        raise AssertionError

    def folder(self, name: str, parent: str | None = None) -> str:
        meta = {"name": name, "mimeType": FOLDER} | ({"parents": [parent]} if parent else {})
        return self._call("POST", FILES, params={"fields": "id"}, json=meta).json()["id"]

    def start_upload(self, name: str, parent: str, mime: str, size: int, origin: str) -> str:
        """Dirección para que el navegador suba el archivo derecho a Drive, sin pasar por el servidor."""
        answer = self._call("POST", UPLOAD, params={"uploadType": "resumable", "fields": "id"},
                            json={"name": name, "parents": [parent]},
                            headers={"Origin": origin, "X-Upload-Content-Type": mime,
                                     "X-Upload-Content-Length": str(size)})
        return answer.headers["Location"]

    def upload(self, source: Path, name: str, parent: str, mime: str = "audio/mpeg") -> str:
        data = source.read_bytes()
        session = self._call("POST", UPLOAD, params={"uploadType": "resumable", "fields": "id"},
                             json={"name": name, "parents": [parent]},
                             headers={"X-Upload-Content-Type": mime, "X-Upload-Content-Length": str(len(data))})
        return self._call("PUT", session.headers["Location"], content=data, headers={"Content-Type": mime},
                          timeout=120).json()["id"]

    def download(self, file_id: str, dest: Path) -> None:
        dest.write_bytes(self._call("GET", f"{FILES}/{file_id}", params={"alt": "media"}, timeout=120).content)

    def move(self, file_id: str, name: str, old: str, new: str) -> None:
        self._call("PATCH", f"{FILES}/{file_id}", params={"addParents": new, "removeParents": old, "fields": "id"},
                   json={"name": name})

    def exists(self, file_id: str) -> bool:
        try:
            return not self._call("GET", f"{FILES}/{file_id}", params={"fields": "trashed"}).json()["trashed"]
        except DriveError as exc:
            if "(404)" in str(exc):
                return False
            raise

    def trash(self, file_id: str) -> None:
        self._gone(lambda: self._call("PATCH", f"{FILES}/{file_id}", json={"trashed": True}))

    def delete(self, file_id: str) -> None:
        self._gone(lambda: self._call("DELETE", f"{FILES}/{file_id}"))

    @staticmethod
    def _gone(action) -> None:
        try:
            action()
        except DriveError as exc:
            if "(404)" not in str(exc):  # si ya no estaba, está bien
                raise


class DiskDrive:
    """Un Drive de mentira en una carpeta: para las pruebas y para usar la app en la PC."""

    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.names: dict[str, tuple[str, str | None]] = {}

    def token(self) -> str:
        return "local"

    def folder(self, name: str, parent: str | None = None) -> str:
        file_id = "d" + uuid.uuid4().hex[:10]
        self.names[file_id] = (name, parent)
        return file_id

    def start_upload(self, name: str, parent: str, mime: str, size: int, origin: str) -> str:
        file_id = uuid.uuid4().hex[:10]
        self.names[file_id] = (name, parent)
        return f"/api/local/{file_id}"

    def upload(self, source: Path, name: str, parent: str, mime: str = "audio/mpeg") -> str:
        file_id = uuid.uuid4().hex[:10]
        shutil.copyfile(source, self.root / file_id)
        self.names[file_id] = (name, parent)
        return file_id

    def download(self, file_id: str, dest: Path) -> None:
        if not (self.root / file_id).exists():
            raise DriveError("Google Drive contestó con un error (404).")
        shutil.copyfile(self.root / file_id, dest)

    def move(self, file_id: str, name: str, old: str, new: str) -> None:
        self.names[file_id] = (name, new)

    def exists(self, file_id: str) -> bool:
        return file_id in self.names

    def trash(self, file_id: str) -> None:
        self.delete(file_id)

    def delete(self, file_id: str) -> None:
        for child in [k for k, (_, parent) in self.names.items() if parent == file_id]:
            self.delete(child)  # como en Drive: una carpeta se va con lo que tiene adentro
        self.names.pop(file_id, None)
        (self.root / file_id).unlink(missing_ok=True)
