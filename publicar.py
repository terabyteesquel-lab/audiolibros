"""Publica en GitHub la versión que dice pyproject.toml. Uso: publicar.py notas.md [usuario/repo]

Arma el ZIP con lo que está commiteado (nunca con archivos sueltos) y lo sube.
"""

import subprocess
import sys
import tempfile
from pathlib import Path

from app.config import ROOT, VERSION, load_settings
from app.updater import ASSET


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()


def build(folder: Path) -> Path:
    package = folder / ASSET
    git("archive", "--format=zip", "-o", str(package), "HEAD")
    return package


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("Falta el archivo con las novedades: publicar.py notas.md")
    repository = sys.argv[2] if len(sys.argv) > 2 else load_settings()["repository"]
    if not repository:
        sys.exit("Falta el repositorio: publicar.py notas.md usuario/repo")
    if git("status", "--porcelain"):
        sys.exit("Hay cambios sin commitear: commitealos primero.")
    with tempfile.TemporaryDirectory() as temp:
        subprocess.run(["gh", "release", "create", f"v{VERSION}", str(build(Path(temp))), "--repo", repository,
                        "--title", f"Audiolibros {VERSION}", "--notes-file", sys.argv[1]], check=True)
    print(f"Publicada la versión {VERSION} en {repository}.")
