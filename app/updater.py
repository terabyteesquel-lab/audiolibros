"""Busca una versión nueva en GitHub y la deja lista.

Acá sólo se baja y se comprueba. El reemplazo lo hace `lanzador.py` con la app
cerrada, guardando la versión anterior por si la nueva no arranca.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.request
import zipfile

from . import config

API = os.environ.get("AUDIOLIBROS_API", "https://api.github.com")
ASSET = "audiolibros.zip"
STAGE = config.ROOT / ".runtime" / "actualizacion"
REQUIRED = ("app/main.py", "pyproject.toml", "uv.lock", "lanzador.py", "iniciar.bat")


class UpdateError(Exception):
    pass


def _get(url: str, timeout: int = 20) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "audiolibros-app"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def as_tuple(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", version)[:3])


def check() -> dict:
    repository = config.load_settings()["repository"]
    if not repository:
        raise UpdateError("Todavía no hay un repositorio de GitHub configurado, así que no hay de dónde bajar "
                          "versiones nuevas. Escribilo en Ajustes, con la forma usuario/nombre.")
    try:
        release = json.loads(_get(f"{API}/repos/{repository}/releases/latest"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise UpdateError(f"No se encontró ninguna versión publicada en “{repository}”. Revisá que el nombre "
                              "esté bien y que el repositorio sea público.") from exc
        raise UpdateError(f"GitHub contestó con un error ({exc.code}). Probá más tarde.") from exc
    except (OSError, ValueError) as exc:
        raise UpdateError("No se pudo consultar GitHub. Revisá la conexión a internet.") from exc
    latest = release["tag_name"].lstrip("vV")
    asset = next((a for a in release.get("assets", []) if a["name"] == ASSET), None)
    return {"current": config.VERSION, "latest": latest, "available": as_tuple(latest) > as_tuple(config.VERSION),
            "notes": release.get("body") or "", "url": asset and asset["browser_download_url"],
            "digest": (asset or {}).get("digest") or ""}


def prepare() -> str:
    """Baja la versión nueva y la deja lista para que el lanzador la instale."""
    if not os.environ.get("AUDIOLIBROS_LANZADOR"):
        raise UpdateError("Para actualizar, abrí la app con iniciar.bat.")
    if (config.ROOT / ".git").exists():
        status = subprocess.run(["git", "status", "--porcelain"], cwd=config.ROOT, capture_output=True, text=True,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if status.returncode or status.stdout.strip():
            raise UpdateError("Esta es la carpeta donde se programa la app y tiene cambios sin guardar: "
                              "actualizar los pisaría.")
    info = check()
    if not info["available"]:
        raise UpdateError(f"Ya tenés la última versión ({info['current']}).")
    if not info["url"]:
        raise UpdateError(f"La versión {info['latest']} no trae el archivo {ASSET}.")
    if not info["digest"].startswith("sha256:"):
        raise UpdateError("GitHub no informó la huella del archivo y no se puede comprobar. No se instaló nada.")
    try:
        data = _get(info["url"], timeout=120)
    except OSError as exc:
        raise UpdateError("Se cortó la descarga. No se cambió nada: probá de nuevo.") from exc
    if hashlib.sha256(data).hexdigest() != info["digest"].split(":", 1)[1].lower():
        raise UpdateError("El archivo bajado no coincide con el publicado. No se instaló nada.")
    shutil.rmtree(STAGE, ignore_errors=True)
    STAGE.mkdir(parents=True)
    package = STAGE / ASSET
    package.write_bytes(data)
    try:
        with zipfile.ZipFile(package) as z:
            z.extractall(STAGE / "nueva")
    except zipfile.BadZipFile as exc:
        raise UpdateError("El archivo de la versión nueva está dañado. No se instaló nada.") from exc
    if any(not (STAGE / "nueva" / name).exists() for name in REQUIRED):
        shutil.rmtree(STAGE, ignore_errors=True)
        raise UpdateError("La versión publicada está incompleta. No se instaló nada.")
    package.unlink()
    (STAGE / "lista").write_text(info["latest"], encoding="utf-8")
    return info["latest"]
