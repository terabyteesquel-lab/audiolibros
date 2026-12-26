"""Copia los libros terminados a Google Drive.

Usa el programa "Google Drive para computadoras", que muestra la nube como un
disco más: la app sólo copia archivos y Drive los sube. Así no hacen falta
claves ni permisos de Google, y sirve igual para cualquier cuenta.
"""

from __future__ import annotations

import ctypes
import os
import shutil
import string
from pathlib import Path

from . import config
from .library import Book, safe_name

ROOT_NAMES = ("Mi unidad", "My Drive")
FOLDER = "Audiolibros"


def _label(drive: str) -> str:
    name = ctypes.create_unicode_buffer(261)
    ctypes.windll.kernel32.GetVolumeInformationW(drive, name, 261, None, None, None, None, 0)
    return name.value.split(" - ")[0] or drive


def accounts() -> list[dict]:
    """Cuentas de Google Drive conectadas en esta PC."""
    found = []
    for letter in string.ascii_uppercase[2:]:
        drive = f"{letter}:\\"
        for name in ROOT_NAMES:
            if os.path.isdir(drive + name):
                found.append({"path": drive + name, "name": _label(drive)})
                break
    return found


def target() -> Path | None:
    chosen = config.load_settings()["cloud"]
    return Path(chosen) / FOLDER if chosen else None


def save(book: Book) -> None:
    """Deja la carpeta de la nube igual al libro. Sólo copia lo que cambió, y
    sólo borra archivos que esta app haya puesto ahí."""
    base = target()
    if base is None:
        raise OSError("Elegí primero la cuenta de Google Drive en Ajustes.")
    if not base.parent.is_dir():
        raise OSError("Google Drive no está abierto en esta PC. Abrilo y probá de nuevo.")
    with book.lock:
        previous = book.data.get("cloud") or {}
        files = [book.folder / c["file"] for c in book.included if book.audio_path(c)]
        if book.cover.exists():
            files.append(book.cover)
        folder = Path(previous["folder"]) if previous.get("folder") else None
        if folder is None or folder.parent != base or folder.name != _name(book, folder):
            old, folder = folder, _free(base, safe_name(book.data["title"]))
        else:
            old = None
        folder.mkdir(parents=True, exist_ok=True)
        stamps = {} if old else dict(previous.get("files", {}))
        current = {}
        for file in files:
            stat = file.stat()
            stamp = [stat.st_size, stat.st_mtime_ns]
            copy = folder / file.name
            if stamps.get(file.name) != stamp or not copy.exists() or copy.stat().st_size != stat.st_size:
                shutil.copyfile(file, copy)
            current[file.name] = stamp
        for name in set(previous.get("files", {})) - (set() if old else set(current)):
            config.discard((old or folder) / name)
        if old:
            try:
                old.rmdir()  # sólo si quedó vacía
            except OSError:
                pass
        book.data["cloud"] = {"folder": str(folder), "files": current}
        book.save()


def _name(book: Book, folder: Path) -> str:
    """Nombre que debería tener la carpeta, respetando el "(2)" que ya tuviera."""
    base = safe_name(book.data["title"])
    return folder.name if folder.name.startswith(f"{base} (") else base


def _free(base: Path, name: str) -> Path:
    folder, n = base / name, 2
    while folder.exists():
        folder, n = base / f"{name} ({n})", n + 1
    return folder


def save_if_enabled(book: Book) -> None:
    """Al terminar un libro. Si la nube falla, el libro igual quedó bien en la PC."""
    if target() is None:
        return
    try:
        save(book)
        book.data["cloud_error"] = ""
    except OSError as exc:
        book.data["cloud_error"] = f"El libro está en la PC, pero no se pudo copiar a Google Drive: {exc}"
    book.save()


def up_to_date(book: Book) -> bool:
    saved = (book.data.get("cloud") or {}).get("files", {})
    names = [c["file"] for c in book.included if book.audio_path(c)]
    return bool(names) and all(
        saved.get(n) == [(s := (book.folder / n).stat()).st_size, s.st_mtime_ns] for n in names)
