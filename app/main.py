"""Servidor local: une la pantalla con el resto de la app."""

from __future__ import annotations

import asyncio
import os
import shutil
import sys
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import audio, cloud, config, phone, updater
from .library import Book, Library
from .pdf_text import PdfError
from .voice import VoiceError, get_engine
from .worker import Worker

STATIC = Path(__file__).parent / "static"
UPDATE_EXIT = 42  # el lanzador entiende este número como "instalá la versión nueva"
LOCAL = {"127.0.0.1", "localhost", "testserver"}

engine = get_engine()
library = Library(config.data_dir())
worker = Worker(library, engine, on_finish=cloud.save_if_enabled)
server: uvicorn.Server | None = None
exit_code = 0


@asynccontextmanager
async def lifespan(_: FastAPI):
    shutil.rmtree(temp_dir(), ignore_errors=True)
    worker.resume_all()
    yield
    await worker.shutdown()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def only_local(request: Request, call_next):
    """Que otra página abierta en el navegador no pueda manejar la app."""
    origin = request.headers.get("origin")
    if request.url.hostname not in LOCAL or (origin and urlsplit(origin).hostname not in LOCAL):
        return JSONResponse({"detail": "No permitido."}, 403)
    response = await call_next(request)
    if not request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-cache"  # tras actualizar se ve la pantalla nueva
    return response


def temp_dir() -> Path:
    return config.data_dir() / ".temporal"


def temp_file(suffix: str) -> Path:
    temp_dir().mkdir(exist_ok=True)
    return temp_dir() / f"{uuid.uuid4().hex}{suffix}"


def get_book(book_id: str) -> Book:
    if book_id not in library.books:
        raise HTTPException(404, "Ese libro ya no está.")
    return library.books[book_id]


def get_chapter(book: Book, chapter_id: str) -> dict:
    try:
        return book.chapter(chapter_id)
    except StopIteration:
        raise HTTPException(404, "Ese capítulo no está.") from None


def detail(book: Book) -> dict:
    saved = book.data.get("cloud") or {}
    return book.detail() | {"cloud": {"folder": saved.get("folder"), "current": cloud.up_to_date(book),
                                      "error": book.data.get("cloud_error", "")}}


def editable(book: Book) -> None:
    if book.data["status"] in ("generando", "cola"):
        raise HTTPException(409, "El libro se está generando. Pausalo para cambiarlo.")


# ----------------------------------------------------------------- estado --

@app.get("/api/estado")
def state() -> dict:
    books = sorted(library.books.values(), key=lambda b: b.data["created"], reverse=True)
    return {"app": "audiolibros", "version": config.VERSION, "books": [b.summary() for b in books],
            "current": worker.current, "progress": worker.progress, "voices": engine.voices}


@app.get("/api/ajustes")
def settings() -> dict:
    return config.load_settings() | {"folder": str(config.data_dir()), "accounts": cloud.accounts()}


class Settings(BaseModel):
    voice: str | None = None
    rate: int | None = Field(None, ge=-50, le=100)
    repository: str | None = None
    cloud: str | None = None


@app.put("/api/ajustes")
def change_settings(body: Settings) -> dict:
    if body.voice is not None and body.voice not in engine.voices:
        raise HTTPException(422, "Esa voz no existe.")
    if body.cloud and body.cloud not in [a["path"] for a in cloud.accounts()]:
        raise HTTPException(422, "Esa cuenta de Google Drive no está conectada en esta PC.")
    try:
        return config.save_settings(body.model_dump())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


# ----------------------------------------------------------------- libros --

@app.post("/api/libros")
def add_book(file: UploadFile = File(), password: str = Form("")):
    path = temp_file(".pdf")
    try:
        with open(path, "wb") as f:
            shutil.copyfileobj(file.file, f)
        book = library.create(path, file.filename or "libro.pdf", password or None,
                              datetime.now().isoformat(timespec="seconds"))
        return detail(book)
    except PdfError as exc:
        return JSONResponse({"detail": exc.message, "code": exc.code}, 422)
    finally:
        config.discard(path)


@app.get("/api/libros/{book_id}")
def show_book(book_id: str) -> dict:
    return detail(get_book(book_id))


class ChapterEdit(BaseModel):
    id: str
    title: str = Field(max_length=200)
    include: bool


class BookEdit(BaseModel):
    title: str | None = Field(None, max_length=200)
    author: str | None = Field(None, max_length=200)
    voice: str | None = None
    rate: int | None = Field(None, ge=-50, le=100)
    chapters: list[ChapterEdit] = []


@app.put("/api/libros/{book_id}")
def edit_book(book_id: str, body: BookEdit) -> dict:
    book = get_book(book_id)
    editable(book)
    if body.voice is not None and body.voice not in engine.voices:
        raise HTTPException(422, "Esa voz no existe.")
    if body.title is not None and body.title.strip():
        book.data["title"] = body.title.strip()
    if body.author is not None:
        book.data["author"] = body.author.strip()
    for key in ("voice", "rate"):
        if getattr(body, key) is not None:
            book.data[key] = getattr(body, key)
    for change in body.chapters:
        chapter = get_chapter(book, change.id)
        chapter["title"] = change.title.strip() or chapter["title"]
        chapter["include"] = change.include
    try:
        book.organize()
    except PermissionError as exc:
        book.save()
        raise HTTPException(409, "Un MP3 de este libro está abierto en otro programa. Cerralo y probá de nuevo.") from exc
    return detail(book)


@app.delete("/api/libros/{book_id}")
async def delete_book(book_id: str) -> dict:
    book = get_book(book_id)
    await worker.stop(book, "cancelado")
    phone.unshare(book)
    try:
        await asyncio.to_thread(library.delete, book)
    except OSError as exc:
        raise HTTPException(409, "No se pudo borrar: hay un archivo del libro abierto en otro programa.") from exc
    return {"ok": True}


@app.get("/api/libros/{book_id}/capitulos/{chapter_id}/texto")
def read_text(book_id: str, chapter_id: str) -> dict:
    book = get_book(book_id)
    return {"text": book.text(get_chapter(book, chapter_id))}


class Text(BaseModel):
    text: str = Field(max_length=5_000_000)


@app.put("/api/libros/{book_id}/capitulos/{chapter_id}/texto")
def write_text(book_id: str, chapter_id: str, body: Text) -> dict:
    book = get_book(book_id)
    editable(book)
    book.set_text(get_chapter(book, chapter_id), body.text)
    book.save()
    return detail(book)


@app.post("/api/libros/{book_id}/{action}")
async def control(book_id: str, action: str) -> dict:
    book = get_book(book_id)
    if action in ("generar", "reanudar"):
        worker.start(book)
    elif action == "pausar":
        await worker.stop(book, "pausado")
    elif action == "cancelar":
        await worker.stop(book, "cancelado")
    elif action == "celular":
        if not phone.ready(book):
            raise HTTPException(409, "Este libro todavía no tiene audio para pasar.")
        try:
            return phone.share(book)
        except OSError as exc:
            raise HTTPException(409, str(exc)) from exc
    elif action == "nube":
        editable(book)
        if not phone.ready(book):
            raise HTTPException(409, "Este libro todavía no tiene audio para guardar.")
        try:
            await asyncio.to_thread(cloud.save, book)
        except OSError as exc:
            raise HTTPException(409, str(exc)) from exc
        book.data["cloud_error"] = ""
        book.save()
    elif action == "carpeta":
        os.startfile(book.folder)
    else:
        raise HTTPException(404, "No existe esa acción.")
    return book.summary()


class Position(BaseModel):
    chapter: str
    seconds: float = Field(ge=0)


@app.put("/api/libros/{book_id}/posicion")
def save_position(book_id: str, body: Position) -> dict:
    book = get_book(book_id)
    get_chapter(book, body.chapter)
    book.data["position"] = body.model_dump()
    book.save()
    return {"ok": True}


@app.get("/api/libros/{book_id}/portada")
def cover(book_id: str) -> FileResponse:
    return FileResponse(get_book(book_id).cover)


@app.get("/api/libros/{book_id}/audio/{chapter_id}")
def chapter_audio(book_id: str, chapter_id: str) -> FileResponse:
    book = get_book(book_id)
    path = book.audio_path(get_chapter(book, chapter_id))
    if not path:
        raise HTTPException(404, "Ese capítulo todavía no tiene audio.")
    return FileResponse(path, media_type="audio/mpeg")


# ---------------------------------------------------------------- muestra --

SAMPLE = ("Había una vez, en un pueblo de la cordillera, un relojero que arreglaba el tiempo. "
          "Cada mañana abría su taller, encendía la estufa y escuchaba.")


class SampleRequest(BaseModel):
    voice: str
    rate: int = Field(0, ge=-50, le=100)
    book: str | None = None


@app.post("/api/muestra")
async def sample(body: SampleRequest):
    if body.voice not in engine.voices:
        raise HTTPException(422, "Esa voz no existe.")
    text = SAMPLE
    if body.book:
        # Un pedacito del propio libro: el párrafo largo del primer capítulo.
        book = get_book(body.book)
        for chapter in book.included[:3]:
            long = next((p for p in book.text(chapter).split("\n\n") if len(p) > 150), None)
            if long:
                text = ""
                for sentence in audio.split_sentences(long):
                    if text and len(text) + len(sentence) > 300:
                        break
                    text = f"{text} {sentence}".strip()
                text = text[:600]
                break
    path = temp_file(".mp3")
    try:
        await engine.synthesize(text, body.voice, body.rate, path)
        data = path.read_bytes()
    except VoiceError as exc:
        raise HTTPException(503, f"{exc} Para escuchar la muestra hace falta internet.") from exc
    finally:
        config.discard(path)
    return Response(data, media_type="audio/mpeg")


# ---------------------------------------------------------- actualización --

@app.get("/api/actualizacion")
def check_update() -> dict:
    try:
        info = updater.check()
        return {k: info[k] for k in ("current", "latest", "available", "notes")}
    except updater.UpdateError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/api/actualizar")
async def update() -> dict:
    global exit_code
    try:
        version = await asyncio.to_thread(updater.prepare)
    except updater.UpdateError as exc:
        raise HTTPException(409, str(exc)) from exc
    exit_code = UPDATE_EXIT
    if server:
        asyncio.get_running_loop().call_later(1, setattr, server, "should_exit", True)
    return {"version": version}


app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")


def main() -> None:
    global server
    port = int(os.environ.get("AUDIOLIBROS_PUERTO", "8765"))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning",
                                           timeout_graceful_shutdown=3))
    server.run()
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
