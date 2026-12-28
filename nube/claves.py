"""Carga en Vercel las dos claves de Google, sin mostrarlas. Uso: python -m nube.claves

Las busca en Descargas, tal como las baja Google:
  client_secret_….json                    la entrada con Google
  audiolibros-terabyte-….json             la base de datos
"""

import json
import os
import subprocess
import sys
import winreg
from pathlib import Path

from .publicar import OUT

ADDRESS = "https://audiolibros-terabyte.vercel.app/api/vuelta"
DOWNLOADS = "{374DE290-123F-4565-9164-39C4925E467B}"


def downloads() -> Path:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                        r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as handle:
        return Path(os.path.expandvars(winreg.QueryValueEx(handle, DOWNLOADS)[0]))


def newest(accept) -> dict | None:
    for path in sorted(downloads().glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and accept(data):
            return data
    return None


def put(name: str, value: str) -> None:
    env = {k: v for k, v in os.environ.items() if k != "VERCEL_TOKEN"}
    run = lambda *args, **more: subprocess.run(["vercel.cmd", "env", *args], cwd=OUT, env=env,
                                               capture_output=True, **more)
    run("rm", name, "production", "--yes")
    done = run("add", name, "production", input=value.encode())
    if done.returncode:
        reason = (done.stdout + done.stderr).decode("utf-8", "replace").replace(value, "(clave)")
        sys.exit(f"No se pudo cargar {name} en Vercel.\n{reason[-800:]}")
    print(f"Cargada: {name}")


if __name__ == "__main__":
    client = newest(lambda d: d.get("web", {}).get("project_id") == "audiolibros-terabyte")
    service = newest(lambda d: d.get("type") == "service_account" and d.get("project_id") == "audiolibros-terabyte")
    if client and ADDRESS not in client["web"].get("redirect_uris", []):
        print(f"OJO: a la clave de entrada le falta la dirección {ADDRESS}")
    if client:
        put("GOOGLE_CLIENT_ID", client["web"]["client_id"])
        put("GOOGLE_CLIENT_SECRET", client["web"]["client_secret"])
    if service:
        put("FIREBASE_CLAVE", json.dumps(service))
    missing = [name for name, found in (("client_secret_….json", client), ("audiolibros-terabyte-….json", service)) if not found]
    if missing:
        sys.exit(f"En Descargas falta: {' y '.join(missing)}")
    print("Listo. Ahora hay que publicar de nuevo: python -m nube.publicar")
