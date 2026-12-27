"""Publica la versión en la nube en Vercel. Uso: python -m nube.publicar [--solo-armar]

Arma una carpeta limpia con lo justo (los módulos que comparte con la versión de
la PC, el servidor y la pantalla) y la sube. El número sale de version.json.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HERE = ROOT / "nube"
OUT = ROOT / ".runtime" / "nube-publicar"
SHARED = ("__init__", "archivos", "audio", "chapters", "pdf_text", "voice")
SERVER = ("__init__", "api", "convertir", "datos", "drive", "libros")
LIBRARIES = ("edge-tts", "fastapi", "pymupdf", "imageio-ffmpeg", "mutagen", "httpx", "cryptography",
             "google-cloud-firestore", "google-auth")
PROJECT, TEAM = "audiolibros-terabyte", "terabyte-esquel"


def build() -> str:
    version = json.loads((HERE / "version.json").read_text(encoding="utf-8"))["version"]
    link = OUT / ".vercel"
    for item in OUT.iterdir() if OUT.exists() else ():
        if item != link:  # recuerda a qué proyecto de Vercel corresponde
            shutil.rmtree(item) if item.is_dir() else item.unlink()
    for folder in ("app", "nube", "api"):
        (OUT / folder).mkdir(parents=True)
    for name in SHARED:
        shutil.copy(ROOT / "app" / f"{name}.py", OUT / "app")
    for name in SERVER:
        shutil.copy(HERE / f"{name}.py", OUT / "nube")
    shutil.copy(HERE / "version.json", OUT / "nube")
    shutil.copy(HERE / "vercel.json", OUT)
    shutil.copytree(HERE / "web", OUT / "public")
    for name in ("app.js", "sw.js"):
        path = OUT / "public" / name
        path.write_text(path.read_text(encoding="utf-8").replace('__VERSION__', version), encoding="utf-8")
    locked = {p["name"]: p["version"] for p in tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))["package"]}
    (OUT / "requirements.txt").write_text("".join(f"{n}=={locked[n]}\n" for n in LIBRARIES), encoding="utf-8")
    (OUT / ".python-version").write_text("3.12\n", encoding="utf-8")
    (OUT / "api" / "index.py").write_text(
        "import sys\nfrom pathlib import Path\n\nsys.path.insert(0, str(Path(__file__).resolve().parent.parent))\n\n"
        "from nube.api import app  # noqa: E402,F401\n", encoding="utf-8")
    return version


def vercel(*args: str) -> str:
    # La variable VERCEL_TOKEN de esta PC está vencida: se usa la sesión abierta con `vercel login`.
    env = {k: v for k, v in os.environ.items() if k != "VERCEL_TOKEN"}
    done = subprocess.run(["vercel.cmd" if os.name == "nt" else "vercel", *args], cwd=OUT, env=env, text=True,
                          encoding="utf-8", errors="replace", capture_output=True)
    if done.returncode:
        sys.exit(done.stdout[-3000:] + done.stderr[-3000:])
    return done.stdout + done.stderr


if __name__ == "__main__":
    number = build()
    print(f"Armada la versión {number} en {OUT}")
    if "--solo-armar" not in sys.argv:
        if not (OUT / ".vercel").exists():
            vercel("link", "--yes", "--scope", TEAM, "--project", PROJECT)
        # `vercel link` puede traer claves a un archivo: acá no hacen falta.
        (OUT / ".env.local").unlink(missing_ok=True)
        print("\n".join(re.findall(r"https://\S+", vercel("deploy", "--prod", "--yes"))[:3]))
