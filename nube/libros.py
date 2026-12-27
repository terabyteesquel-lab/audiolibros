"""Los libros en la nube: los datos en la base y los archivos en el Drive de cada persona.

usuarios/{uid}                              cuenta, permiso y ajustes
usuarios/{uid}/libros/{id}                  el libro y su lista de capítulos
usuarios/{uid}/libros/{id}/textos/{cap}     lo que se lee en cada capítulo
usuarios/{uid}/libros/{id}/fragmentos/{f}   audio a medio hacer (el sonido está en Drive)
"""

from __future__ import annotations

import hashlib
import tempfile
import time
import uuid
import zlib
from pathlib import Path

from app import audio
from app.archivos import safe_name
from app.chapters import split_chapters
from app.pdf_text import read_pdf, save_cover

from .datos import Store
from .drive import Drive

ROOT_NAME = "Audiolibros"


def book_path(uid: str, book_id: str) -> str:
    return f"usuarios/{uid}/libros/{book_id}"


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:20]


def save_text(store: Store, path: str, chapter_id: str, text: str) -> dict:
    """Guarda el texto y devuelve lo que cambia en el capítulo."""
    store.set(f"{path}/textos/{chapter_id}", {"z": zlib.compress(text.encode())})
    return {"chars": len(text), "estimate": round(audio.estimate_seconds(text)), "hash": digest(text)}


def read_text(store: Store, path: str, chapter_id: str) -> str:
    return zlib.decompress(store.get(f"{path}/textos/{chapter_id}")["z"]).decode()


# ---------------------------------------------------------------- capítulos --

def included(book: dict) -> list[dict]:
    return [c for c in book["chapters"] if c["include"]]


def signature(book: dict, chapter: dict) -> str:
    """Cambia si cambian el texto, la voz o la velocidad: ahí hay que rehacer el audio."""
    return f"{book['voice']}|{book['rate']}|{chapter['hash']}"


def stamp(book: dict, chapter: dict) -> list:
    """Lo que va escrito adentro del MP3. Si cambia, alcanza con reescribir las etiquetas."""
    listed = [c["id"] for c in included(book)]
    return [chapter["title"], book["title"], book["author"], listed.index(chapter["id"]) + 1, len(listed)]


def has_audio(book: dict, chapter: dict) -> bool:
    return bool(chapter.get("file")) and chapter.get("signature") == signature(book, chapter)


def is_current(book: dict, chapter: dict) -> bool:
    return has_audio(book, chapter) and chapter.get("stamp") == stamp(book, chapter)


def file_name(book: dict, chapter: dict) -> str:
    title, _, _, number, total = stamp(book, chapter)
    return f"{number:0{max(2, len(str(total)))}d} - {safe_name(title)}.mp3"


# ------------------------------------------------------------ para la pantalla --

def summary(book_id: str, book: dict) -> dict:
    done = [c for c in included(book) if c.get("file")]
    return {"id": book_id, "title": book["title"], "author": book["author"], "status": book["status"],
            "chapters": len(included(book)), "done": len(done), "duration": sum(c["duration"] for c in done),
            "position": book.get("position"), "created": book["created"], "error": book.get("error", ""),
            "progress": book.get("progress") or {}}


def detail(book_id: str, book: dict) -> dict:
    rate = 1 + book["rate"] / 100
    return summary(book_id, book) | {
        "voice": book["voice"], "rate": book["rate"], "pages": book["pages"], "method": book["method"],
        "warnings": book["warnings"], "folder": f"https://drive.google.com/drive/folders/{book['folder']}",
        "list": [{"id": c["id"], "title": c["title"], "include": c["include"], "chars": c["chars"],
                  "minutes": c["estimate"] / 60 / rate, "ready": bool(c.get("file")), "file": c.get("file"),
                  "version": digest(f"{c.get('file')}{c.get('signature')}"),
                  "current": c["include"] and (not c["chars"] or is_current(book, c)), "duration": c.get("duration", 0)}
                 for c in book["chapters"]]}


# ------------------------------------------------------------- crear y borrar --

def root_folder(store: Store, drive: Drive, uid: str) -> str:
    folder = (store.get(f"usuarios/{uid}") or {}).get("folder")
    if not folder or not drive.exists(folder):
        folder = drive.folder(ROOT_NAME)
        store.update(f"usuarios/{uid}", {"folder": folder})
    return folder


def create(store: Store, drive: Drive, uid: str, pdf_id: str, filename: str, password: str | None) -> str:
    """Lee el PDF que ya está en Drive y arma el libro. No crea nada si no se puede leer."""
    user = store.get(f"usuarios/{uid}")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        pdf, cover = Path(temp) / "libro.pdf", Path(temp) / "portada.jpg"
        drive.download(pdf_id, pdf)
        doc = read_pdf(pdf, password, fallback_title=Path(filename).stem.replace("_", " ").strip())
        chapters, method = split_chapters(doc)
        save_cover(pdf, cover, password)
        image = cover.read_bytes() if cover.exists() else b""
    book_id = uuid.uuid4().hex[:12]
    path = book_path(uid, book_id)
    folder = drive.folder(safe_name(doc.title), user["folder"])
    drive.move(pdf_id, "Libro original.pdf", user["folder"], folder)
    listed = []
    for n, chapter in enumerate(chapters, 1):
        item = {"id": f"c{n:03d}", "title": chapter.title, "include": chapter.include}
        listed.append(item | save_text(store, path, item["id"], chapter.text))
    store.set(f"{path}/portada/imagen", {"jpg": image})
    store.set(path, {
        "title": doc.title, "author": doc.author, "pages": doc.pages, "created": time.time(), "status": "revision",
        "method": method, "warnings": doc.warnings, "voice": user["voice"], "rate": user["rate"],
        "folder": folder, "chapters": listed})
    return book_id


def delete(store: Store, drive: Drive, uid: str, book_id: str) -> None:
    """Los archivos van a la papelera de Drive, donde quedan 30 días por si fue un error."""
    path = book_path(uid, book_id)
    book = store.get(path)
    drive.trash(book["folder"])
    store.delete(path)  # primero el libro: si había una conversión en marcha, se entera y para
    for group in ("textos", "fragmentos", "portada"):
        for name, _ in store.list(f"{path}/{group}"):
            store.delete(f"{path}/{group}/{name}")
