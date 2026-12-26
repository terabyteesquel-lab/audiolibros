"""Pasa libros al celular por el wifi de casa.

Es un servidor aparte del de la app: sólo se prende cuando se pide, y sólo
entrega el libro elegido a quien tenga el código secreto que va en el QR. El
resto de la app no queda a la vista de la red.
"""

from __future__ import annotations

import html
import io
import secrets
import socket
import threading
import zipfile

import qrcode
import qrcode.image.svg
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse

from .library import WORK, Book, safe_name

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
_shared: dict[str, Book] = {}
_port: int | None = None
_lock = threading.Lock()


def home_address() -> str | None:
    """La dirección de esta PC en la red de casa (no manda nada a internet)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))
            address = s.getsockname()[0]
        except OSError:
            return None
    return None if address.startswith("127.") else address


def _start_server() -> int:
    global _port
    with _lock:
        if _port:
            return _port
        for port in range(8766, 8786):
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                s.bind(("0.0.0.0", port))
            except OSError:
                s.close()
                continue
            server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
            threading.Thread(target=server.run, kwargs={"sockets": [s]}, daemon=True).start()
            _port = port
            return port
        raise OSError("No hay un puerto libre para compartir.")


def share(book: Book) -> dict:
    address = home_address()
    if not address:
        raise OSError("Esta PC no está conectada a ninguna red. Conectala al wifi o al router y probá de nuevo.")
    port = _start_server()
    token = next((t for t, b in _shared.items() if b.id == book.id), None) or secrets.token_urlsafe(9)
    _shared[token] = book
    url = f"http://{address}:{port}/{token}"
    image = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, border=3)
    buffer = io.BytesIO()
    image.save(buffer)
    return {"url": url, "qr": buffer.getvalue().decode("utf-8")}


def unshare(book: Book) -> None:
    for token in [t for t, b in _shared.items() if b.id == book.id]:
        del _shared[token]


def ready(book: Book) -> list[tuple[dict, str]]:
    return [(c, c["file"]) for c in book.included if book.audio_path(c)]


def build_zip(book: Book) -> str:
    """Arma el ZIP sin comprimir (el MP3 ya está comprimido) y lo reusa si no cambió nada."""
    dest = book.folder / WORK / "celular.zip"
    files = [book.folder / name for _, name in ready(book)]
    if book.cover.exists():
        files.append(book.cover)
    with book.lock:
        folder = safe_name(book.data["title"])
        wanted = {f"{folder}/{f.name}": f.stat().st_size for f in files}
        if dest.exists() and dest.stat().st_mtime >= max(f.stat().st_mtime for f in files):
            try:
                with zipfile.ZipFile(dest) as z:
                    if {i.filename: i.file_size for i in z.infolist()} == wanted:
                        return str(dest)
            except zipfile.BadZipFile:
                pass
        tmp = dest.with_suffix(f".{secrets.token_hex(4)}.tmp")
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:
            for f in files:
                z.write(f, f"{folder}/{f.name}")
        try:
            tmp.replace(dest)
        except PermissionError:  # otro celular lo está bajando
            return str(tmp)
    return str(dest)


def _book(token: str) -> Book:
    if token not in _shared:
        raise HTTPException(404, "Este enlace ya no sirve. Generá otro desde la app.")
    return _shared[token]


@app.get("/{token}", response_class=HTMLResponse)
def page(token: str) -> str:
    book = _book(token)
    items = ready(book)
    size = sum((book.folder / name).stat().st_size for _, name in items) / 1_048_576
    rows = "".join(
        f'<li><a href="/{token}/mp3/{c["id"]}">{html.escape(name[:-4])}</a> '
        f'<small>{round(c.get("duration", 0) / 60)} min</small></li>' for c, name in items)
    title, author = html.escape(book.data["title"]), html.escape(book.data["author"])
    return f"""<!doctype html><html lang="es"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title>
<style>body{{font:17px/1.5 system-ui;margin:0 auto;padding:20px;max-width:520px;background:#cfcdd2;color:#2a292e}}
main{{background:#fff;border-radius:14px;padding:20px}}img{{width:130px;border-radius:8px}}h1{{font-size:22px;margin:.4em 0 0}}
.b{{display:block;background:#f60;color:#2a292e;font-weight:700;text-align:center;padding:16px;border-radius:10px;
text-decoration:none;margin:18px 0}}ul{{padding-left:18px}}a{{color:#b84e00}}small{{color:#55545c}}</style>
<main><img src="/{token}/portada" alt=""><h1>{title}</h1><p>{author}</p>
<a class="b" href="/{token}/zip">Descargar el libro completo ({size:.0f} MB)</a>
<p><b>Después de bajarlo:</b> abrí la app <b>Archivos</b> (Files) → Descargas, tocá el ZIP y elegí <b>Extraer</b>.
Ya podés escucharlo sin internet con cualquier reproductor.</p>
<p>O bajá los capítulos de a uno:</p><ul>{rows}</ul></main></html>"""


@app.get("/{token}/portada")
def cover(token: str) -> FileResponse:
    return FileResponse(_book(token).cover)


@app.get("/{token}/zip")
def download(token: str) -> FileResponse:
    book = _book(token)
    if not ready(book):
        raise HTTPException(404, "Este libro todavía no tiene audio.")
    return FileResponse(build_zip(book), media_type="application/zip", filename=f"{safe_name(book.data['title'])}.zip")


@app.get("/{token}/mp3/{chapter_id}")
def chapter(token: str, chapter_id: str) -> FileResponse:
    book = _book(token)
    for c, name in ready(book):
        if c["id"] == chapter_id:
            return FileResponse(book.folder / name, media_type="audio/mpeg", filename=name)
    raise HTTPException(404, "Ese capítulo no está.")
