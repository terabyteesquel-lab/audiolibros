"""Nombres y movimientos de archivos. Lo usan la PC y la nube."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path

RESERVED = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)(\..*)?$", re.I)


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


def safe_name(name: str, limit: int = 80) -> str:
    """Nombre válido en Windows. Los acentos y las eñes se quedan."""
    name = re.sub(r'\s*[:/\\|]\s*', " - ", name)
    name = re.sub(r'[<>"?*\x00-\x1f]', "", name)
    name = re.sub(r"\s+", " ", name)[:limit].strip(" .-")
    if not name or RESERVED.match(name):
        name = f"Libro {name}".strip()
    return name
