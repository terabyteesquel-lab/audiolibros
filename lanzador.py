"""Abre la app, y la reemplaza por la versión nueva cuando se toca Actualizar.

Usa sólo lo que trae Python: tiene que andar aunque falle una librería.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RUNTIME = ROOT / ".runtime"
STAGE = RUNTIME / "actualizacion"
BACKUP = RUNTIME / "anterior"
PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"
UPDATE_EXIT = 42
UNTOUCHED = {".runtime", ".venv", ".git", "datos", "pdf-de-prueba"}


def running(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/estado", timeout=3) as r:
            return json.load(r).get("app") == "audiolibros"
    except (OSError, ValueError):
        return False


def free(port: int) -> bool:
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def choose_port() -> tuple[int, bool]:
    """Devuelve el puerto y si la app ya estaba abierta ahí."""
    first = int(os.environ.get("AUDIOLIBROS_PUERTO", "8765"))
    for port in (first, *range(8790, 8800)):
        if free(port):
            return port, False
        if running(port):
            return port, True
    sys.exit("No hay un puerto libre para abrir la app. Reiniciá la PC y probá de nuevo.")


def sync() -> bool:
    env = os.environ | {"UV_PYTHON_INSTALL_DIR": str(RUNTIME / "python"), "UV_CACHE_DIR": str(RUNTIME / "cache"),
                        "UV_PYTHON_PREFERENCE": "only-managed"}
    return subprocess.run([str(RUNTIME / "uv.exe"), "sync", "--frozen", "--no-dev", "--quiet"], cwd=ROOT, env=env).returncode == 0


def replace(source: Path, target: Path) -> None:
    if target.is_dir():
        shutil.rmtree(target)
    elif target.exists():
        # iniciar.bat se está ejecutando: si no cambió, ni se toca.
        if source.is_file() and target.read_bytes() == source.read_bytes():
            return
        target.unlink()
    (shutil.copytree if source.is_dir() else shutil.copy2)(source, target)


def restore() -> None:
    print("  La versión nueva no funcionó: vuelvo a la anterior…")
    for item in BACKUP.iterdir():
        replace(item, ROOT / item.name)
    sync()


def install_update() -> bool:
    """Instala lo que dejó bajado la app. Devuelve si quedó una versión nueva."""
    if not (STAGE / "lista").exists():
        shutil.rmtree(STAGE, ignore_errors=True)
        return False
    print("  Instalando la versión nueva…")
    shutil.rmtree(BACKUP, ignore_errors=True)
    BACKUP.mkdir(parents=True)
    items = [i for i in (STAGE / "nueva").iterdir() if i.name not in UNTOUCHED]
    try:
        for item in items:
            current = ROOT / item.name
            if current.exists():
                (shutil.copytree if current.is_dir() else shutil.copy2)(current, BACKUP / item.name)
        for item in items:
            replace(item, ROOT / item.name)
        done = sync()
    except OSError as exc:
        print(f"  {exc}")
        done = False
    shutil.rmtree(STAGE, ignore_errors=True)
    if not done:
        restore()
    return done


def main() -> None:
    port, already = choose_port()
    url = f"http://127.0.0.1:{port}"
    show = not os.environ.get("AUDIOLIBROS_SIN_NAVEGADOR")
    if already:
        print("La app ya estaba abierta.")
        if show:
            webbrowser.open(url)
        return
    updated = install_update()  # por si la PC se apagó justo antes de instalar
    while True:
        print("  Abriendo Audiolibros… (tarda unos 15 segundos)", flush=True)
        env = os.environ | {"AUDIOLIBROS_PUERTO": str(port), "AUDIOLIBROS_LANZADOR": "1", "PYTHONUTF8": "1"}
        process = subprocess.Popen([str(PYTHON), "-m", "app.main"], cwd=ROOT, env=env)
        limit = time.time() + 90
        while process.poll() is None and not running(port) and time.time() < limit:
            time.sleep(0.4)
        if not running(port):
            process.kill()
            process.wait()
            if updated:
                restore()
                updated = False
                continue
            sys.exit("La app no pudo arrancar. Ejecutá instalar.bat y probá de nuevo.")
        print(f"\n  Listo. La app está en {url}\n  No cierres esta ventana mientras la uses.\n")
        if show:
            webbrowser.open(url)
            show = False  # después de actualizar, la página abierta se recarga sola
        try:
            code = process.wait()
        except KeyboardInterrupt:
            process.wait()
            return
        if code != UPDATE_EXIT:
            return
        updated = install_update()


if __name__ == "__main__":
    main()
