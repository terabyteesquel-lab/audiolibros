"""Prueba la versión en la nube en la PC, sin cuentas: http://localhost:8770

Los datos viven en memoria y se pierden al cerrar. La voz es la de verdad.
"""

import os
import tempfile

os.environ["NUBE_LOCAL"] = tempfile.mkdtemp(prefix="audiolibros-nube-")

import uvicorn

if __name__ == "__main__":
    uvicorn.run("nube.api:app", host="127.0.0.1", port=8770, log_level="warning")
