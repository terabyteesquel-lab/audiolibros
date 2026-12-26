"""Rutas, ajustes y número de versión."""

from __future__ import annotations

import json
import os
import re
import time
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION: str = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]

DEFAULTS = {"voice": "es-AR-ElenaNeural", "rate": 0, "repository": "terabyteesquel-lab/audiolibros", "cloud": ""}


def documents_folder() -> Path:
    """Carpeta Documentos real (puede estar en otro disco)."""
    try:
        import winreg
        key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
            return Path(os.path.expandvars(winreg.QueryValueEx(handle, "Personal")[0]))
    except (ImportError, OSError):
        return Path.home() / "Documents"


def data_dir() -> Path:
    """Los libros viven FUERA de la carpeta de la app: así, actualizar o
    reinstalar nunca los toca."""
    custom = os.environ.get("AUDIOLIBROS_DATOS")
    path = Path(custom) if custom else documents_folder() / "Audiolibros"
    path.mkdir(parents=True, exist_ok=True)
    return path


def replace_file(source: Path, target: Path) -> None:
    """Mueve un archivo. En Windows el antivirus lo puede tener agarrado un
    instante recién escrito: se espera un poco antes de darlo por perdido."""
    for wait in (0.05, 0.1, 0.2, 0.5, 1, 2):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            time.sleep(wait)
    os.replace(source, target)


def discard(path: Path) -> None:
    """Borra un temporal. Si está ocupado lo deja: se limpia en la próxima vuelta."""
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def write_json(path: Path, data: object) -> None:
    """Escribe entero o nada: un corte de luz no deja el archivo a medias."""
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    replace_file(tmp, path)


def load_settings() -> dict:
    try:
        saved = json.loads((data_dir() / "ajustes.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    return {k: saved.get(k, v) for k, v in DEFAULTS.items()}


def save_settings(changes: dict) -> dict:
    settings = load_settings() | {k: v for k, v in changes.items() if k in DEFAULTS and v is not None}
    settings["repository"] = clean_repository(settings["repository"])
    write_json(data_dir() / "ajustes.json", settings)
    return settings


def clean_repository(value: str) -> str:
    """Acepta "dueño/repo" o la dirección completa de GitHub."""
    value = re.sub(r"^(https?://)?(www\.)?github\.com/", "", value.strip()).strip("/")
    value = re.sub(r"\.git$", "", "/".join(value.split("/")[:2]))
    if value and not re.fullmatch(r"[\w.-]+/[\w.-]+", value):
        raise ValueError("El repositorio tiene que tener la forma usuario/nombre.")
    return value
