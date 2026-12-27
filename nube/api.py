"""Servidor de la versión en la nube."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from cryptography.fernet import Fernet
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from app import audio
from app.pdf_text import PdfError
from app.voice import VoiceError, get_engine

from . import drive as google
from . import libros
from .convertir import Turn, clear_fragments
from .datos import FirestoreStore, MemoryStore, Store
from .drive import DiskDrive, Drive, DriveError, GoogleDrive, PermissionLost
from .libros import book_path

HERE = Path(__file__).parent
VERSION = json.loads((HERE / "version.json").read_text(encoding="utf-8"))
# En la PC, sin cuentas: datos en memoria y un Drive de mentira.
LOCAL = os.environ.get("NUBE_LOCAL", "")
SESSION_DAYS = 180
MAX_PDF = 200 * 1024 * 1024
ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")

engine = get_engine()
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
_store: Store | None = None
_local_drive: DiskDrive | None = None


def store() -> Store:
    global _store
    if _store is None:
        _store = MemoryStore() if LOCAL else FirestoreStore()
    return _store


def drive_for(user: dict) -> Drive:
    global _local_drive
    if LOCAL:
        _local_drive = _local_drive or DiskDrive(Path(LOCAL))
        return _local_drive
    return GoogleDrive(box().decrypt(user["refresh"]).decode())


# --------------------------------------------------------------- seguridad --

def secret(purpose: str) -> bytes:
    """Una clave distinta para cada uso, todas derivadas de SECRETO."""
    return hmac.new(os.environ.get("SECRETO", "sólo para la PC").encode(), purpose.encode(), hashlib.sha256).digest()


def box() -> Fernet:
    return Fernet(base64.urlsafe_b64encode(secret("permiso de drive")))


def sign(purpose: str, data: dict, seconds: float) -> str:
    body = base64.urlsafe_b64encode(json.dumps(data | {"exp": time.time() + seconds}).encode()).decode()
    return f"{body}.{hmac.new(secret(purpose), body.encode(), hashlib.sha256).hexdigest()}"


def verify(purpose: str, value: str | None) -> dict | None:
    body, _, mark = (value or "").partition(".")
    if not hmac.compare_digest(mark.encode(), hmac.new(secret(purpose), body.encode(), hashlib.sha256).hexdigest().encode()):
        return None
    data = json.loads(base64.urlsafe_b64decode(body))
    return data if data["exp"] > time.time() else None


def base_url(request: Request) -> str:
    return os.environ.get("DIRECCION") or f"{request.url.scheme}://{request.url.netloc}"


def allowed(email: str) -> bool:
    return email in [e.strip().lower() for e in os.environ.get("PERMITIDOS", "").split(",") if e.strip()]


@app.middleware("http")
async def same_site(request: Request, call_next):
    """Que otra página abierta en el navegador no pueda manejar la app."""
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD") and origin and urlsplit(origin).netloc != urlsplit(base_url(request)).netloc:
        return JSONResponse({"detail": "No permitido."}, 403)
    response = await call_next(request)
    response.headers.setdefault("Cache-Control", "no-store")
    return response


@app.exception_handler(PermissionLost)
async def permission_lost(_: Request, exc: PermissionLost):
    return JSONResponse({"detail": str(exc), "code": "entrar"}, 401)


@app.exception_handler(DriveError)
async def drive_failed(_: Request, exc: DriveError):
    return JSONResponse({"detail": str(exc)}, 502)


class Person:
    def __init__(self, uid: str, data: dict):
        self.uid, self.data = uid, data

    @property
    def drive(self) -> Drive:
        return drive_for(self.data)


NEW_USER = {"voice": "es-AR-ElenaNeural", "rate": 0}


def person(request: Request) -> Person:
    if LOCAL:
        if not store().get("usuarios/local"):
            store().set("usuarios/local", NEW_USER | {"email": "local"})
        return Person("local", store().get("usuarios/local"))
    session = verify("sesion", request.cookies.get("sesion"))
    data = store().get(f"usuarios/{session['uid']}") if session else None
    if not data or not allowed(data["email"]):
        raise PermissionLost("Entrá con tu cuenta de Google.")
    return Person(session["uid"], data)


Me = Depends(person)


# ----------------------------------------------------------------- entrada --

@app.get("/api/entrar")
def login(request: Request):
    state = secrets.token_urlsafe(16)
    answer = RedirectResponse(google.login_url(f"{base_url(request)}/api/vuelta", state), 303)
    answer.set_cookie("estado", state, max_age=900, httponly=True, secure=True, samesite="lax", path="/api/vuelta")
    return answer


@app.get("/api/vuelta")
def login_back(request: Request, code: str = "", state: str = ""):
    def back(reason: str) -> RedirectResponse:
        return RedirectResponse(f"/#entrar/{reason}", 303)

    if not code or not hmac.compare_digest(state.encode(), request.cookies.get("estado", "").encode()):
        return back("cancelado")
    try:
        who = google.finish_login(code, f"{base_url(request)}/api/vuelta")
    except (PermissionLost, httpx.HTTPError):
        return back("fallo")
    if not allowed(who["email"]):
        return back("cuenta")
    if not who["drive"] or not who["refresh"]:
        return back("permiso")
    path = f"usuarios/{who['uid']}"
    fields = {"email": who["email"], "refresh": box().encrypt(who["refresh"].encode())}
    if store().get(path):
        store().update(path, fields)
    else:
        store().set(path, NEW_USER | fields)
    answer = RedirectResponse("/", 303)
    answer.set_cookie("sesion", sign("sesion", {"uid": who["uid"]}, SESSION_DAYS * 86400), max_age=SESSION_DAYS * 86400,
                      httponly=True, secure=True, samesite="lax")
    answer.delete_cookie("estado", path="/api/vuelta")
    return answer


@app.post("/api/salir")
def logout() -> Response:
    answer = JSONResponse({"ok": True})
    answer.delete_cookie("sesion")
    return answer


# ------------------------------------------------------------------ tandas --

def kick(request: Request, uid: str, book_id: str) -> None:
    """Pone a trabajar una tanda y no espera a que termine."""
    ticket = sign("tarea", {"uid": uid, "book": book_id}, 120)
    try:
        httpx.post(f"{base_url(request)}/api/tarea", headers={"x-tarea": ticket}, timeout=httpx.Timeout(2.5, connect=10))
    except httpx.ReadTimeout:
        pass  # es lo esperado: quedó trabajando
    except httpx.HTTPError:
        pass  # si no arrancó, la pantalla o el repaso diario la vuelven a llamar


def start(request: Request, uid: str, book_id: str) -> None:
    """Un libro por vez: si ya hay uno en marcha, este espera su turno."""
    others = [k for k, b in store().list(f"usuarios/{uid}/libros") if b["status"] == "generando" and k != book_id]
    store().update(book_path(uid, book_id), {"status": "cola" if others else "generando", "error": "", "failures": 0,
                                             "progress": {}, "kicked": time.time()})
    if not others:
        kick(request, uid, book_id)


def next_in_queue(request: Request, uid: str) -> None:
    books = store().list(f"usuarios/{uid}/libros")
    if any(b["status"] == "generando" for _, b in books):
        return
    waiting = sorted((b["kicked"], k) for k, b in books if b["status"] == "cola")
    if waiting:
        start(request, uid, waiting[0][1])


def wake(request: Request, uid: str, books: list[tuple[str, dict]]) -> None:
    """Si una tanda se perdió por el camino, llama a otra."""
    now = time.time()
    for book_id, book in books:
        if book["status"] == "generando" and book.get("lease_until", 0) < now and book.get("kicked", 0) < now - 25:
            store().update(book_path(uid, book_id), {"kicked": now})
            kick(request, uid, book_id)


@app.post("/api/tarea")
async def work(request: Request, x_tarea: str = Header("")) -> dict:
    task = verify("tarea", x_tarea)
    if not task:
        raise HTTPException(403, "No permitido.")
    uid, book_id = task["uid"], task["book"]
    user = await asyncio.to_thread(store().get, f"usuarios/{uid}")
    more = await Turn(store(), drive_for(user), engine, book_path(uid, book_id)).run()
    await asyncio.to_thread(kick, request, uid, book_id) if more else await asyncio.to_thread(next_in_queue, request, uid)
    return {"more": more}


@app.get("/api/repaso")
def daily(request: Request, authorization: str = Header("")) -> dict:
    """Lo llama Vercel una vez por día, por si algo quedó trabado con la app cerrada."""
    expected = f"Bearer {os.environ.get('CRON_SECRET', '')}"
    if len(expected) < 20 or not hmac.compare_digest(authorization.encode(), expected.encode()):
        raise HTTPException(403, "No permitido.")
    for uid, _ in store().list("usuarios"):
        wake(request, uid, store().list(f"usuarios/{uid}/libros"))
        next_in_queue(request, uid)
    return {"ok": True}


# ------------------------------------------------------------------ libros --

@app.get("/api/estado")
def state(request: Request, me: Person = Me) -> dict:
    books = store().list(f"usuarios/{me.uid}/libros")
    wake(request, me.uid, books)
    return {"version": VERSION["version"], "news": VERSION["novedades"], "voices": engine.voices, "email": me.data["email"],
            "settings": {"voice": me.data["voice"], "rate": me.data["rate"]},
            "books": sorted((libros.summary(k, b) for k, b in books), key=lambda b: b["created"], reverse=True)}


class Voice(BaseModel):
    voice: str | None = None
    rate: int | None = Field(None, ge=-50, le=100)

    def fields(self) -> dict:
        if self.voice is not None and self.voice not in engine.voices:
            raise HTTPException(422, "Esa voz no existe.")
        return {k: v for k, v in (("voice", self.voice), ("rate", self.rate)) if v is not None}


@app.put("/api/ajustes")
def change_settings(body: Voice, me: Person = Me) -> dict:
    store().update(f"usuarios/{me.uid}", body.fields())
    return {"ok": True}


class Upload(BaseModel):
    name: str = Field(max_length=300)
    size: int = Field(gt=0)


@app.post("/api/subidas")
def start_upload(body: Upload, request: Request, me: Person = Me) -> dict:
    if body.size > MAX_PDF:
        raise HTTPException(422, "El PDF pesa más de 200 MB, que es el máximo.")
    drive = me.drive
    folder = libros.root_folder(store(), drive, me.uid)
    origin = request.headers.get("origin") or base_url(request)
    return {"url": drive.start_upload("Subiendo un libro.pdf", folder, "application/pdf", body.size, origin)}


class NewBook(BaseModel):
    file: str = Field(pattern=ID.pattern)
    name: str = Field(max_length=300)
    password: str = Field("", max_length=200)


@app.post("/api/libros")
def add_book(body: NewBook, me: Person = Me):
    try:
        return show(me, libros.create(store(), me.drive, me.uid, body.file, body.name, body.password or None))
    except PdfError as exc:
        if exc.code != "clave":  # con la clave correcta se vuelve a usar el mismo archivo
            me.drive.delete(body.file)
        return JSONResponse({"detail": exc.message, "code": exc.code}, 422)


def get_book(me: Person, book_id: str) -> dict:
    book = store().get(book_path(me.uid, book_id)) if ID.match(book_id) else None
    if not book:
        raise HTTPException(404, "Ese libro ya no está.")
    return book


def show(me: Person, book_id: str) -> dict:
    return libros.detail(book_id, get_book(me, book_id))


@app.get("/api/libros/{book_id}")
def show_book(book_id: str, me: Person = Me) -> dict:
    return show(me, book_id)


class ChapterEdit(BaseModel):
    id: str
    title: str = Field(max_length=200)
    include: bool


class BookEdit(Voice):
    title: str | None = Field(None, max_length=200)
    author: str | None = Field(None, max_length=200)
    chapters: list[ChapterEdit] = Field([], max_length=2000)


def edit(me: Person, book_id: str, action) -> dict:
    """Cambia el libro si no se está generando. `action` recibe el libro y lo modifica."""
    get_book(me, book_id)
    busy = False

    def change(book: dict) -> dict | None:
        nonlocal busy
        busy = book["status"] in ("generando", "cola")
        return None if busy else action(book)

    store().change(book_path(me.uid, book_id), change)
    if busy:
        raise HTTPException(409, "El libro se está generando. Pausalo para cambiarlo.")
    return show(me, book_id)


@app.put("/api/libros/{book_id}")
def edit_book(book_id: str, body: BookEdit, me: Person = Me) -> dict:
    fields = body.fields()
    if body.title is not None and body.title.strip():
        fields["title"] = body.title.strip()
    if body.author is not None:
        fields["author"] = body.author.strip()
    changes = {c.id: c for c in body.chapters}
    removed: list[str] = []

    def action(book: dict) -> dict:
        removed.clear()
        for chapter in book["chapters"]:
            if change := changes.get(chapter["id"]):
                chapter["title"] = change.title.strip() or chapter["title"]
                chapter["include"] = change.include
                if not change.include and chapter.get("file"):
                    removed.append(chapter["file"])
                    for key in ("file", "signature", "stamp", "duration"):
                        chapter.pop(key, None)
        return fields | {"chapters": book["chapters"]}

    result = edit(me, book_id, action)
    for file_id in removed:
        me.drive.delete(file_id)
    return result


@app.delete("/api/libros/{book_id}")
def delete_book(book_id: str, request: Request, me: Person = Me) -> dict:
    get_book(me, book_id)
    libros.delete(store(), me.drive, me.uid, book_id)
    next_in_queue(request, me.uid)
    return {"ok": True}


def get_chapter(book: dict, chapter_id: str) -> dict:
    for chapter in book["chapters"]:
        if chapter["id"] == chapter_id:
            return chapter
    raise HTTPException(404, "Ese capítulo no está.")


@app.get("/api/libros/{book_id}/capitulos/{chapter_id}/texto")
def read_text(book_id: str, chapter_id: str, me: Person = Me) -> dict:
    get_chapter(get_book(me, book_id), chapter_id)
    return {"text": libros.read_text(store(), book_path(me.uid, book_id), chapter_id)}


class Text(BaseModel):
    text: str = Field(max_length=2_000_000)


@app.put("/api/libros/{book_id}/capitulos/{chapter_id}/texto")
def write_text(book_id: str, chapter_id: str, body: Text, me: Person = Me) -> dict:
    book = get_book(me, book_id)
    get_chapter(book, chapter_id)
    if book["status"] in ("generando", "cola"):
        raise HTTPException(409, "El libro se está generando. Pausalo para cambiarlo.")
    fields = libros.save_text(store(), book_path(me.uid, book_id), chapter_id, body.text)

    def action(fresh: dict) -> dict:
        get_chapter(fresh, chapter_id).update(fields)
        return {"chapters": fresh["chapters"]}

    return edit(me, book_id, action)


@app.post("/api/libros/{book_id}/{action}")
def control(book_id: str, action: str, request: Request, me: Person = Me) -> dict:
    book, path = get_book(me, book_id), book_path(me.uid, book_id)
    if action == "generar":
        if book["status"] not in ("generando", "cola"):
            start(request, me.uid, book_id)
    elif action in ("pausar", "cancelar"):
        store().update(path, {"status": "pausado" if action == "pausar" else "cancelado", "progress": {}, "error": ""})
        if action == "cancelar":
            clear_fragments(store(), me.drive, path, book)
        next_in_queue(request, me.uid)
    else:
        raise HTTPException(404, "No existe esa acción.")
    return show(me, book_id)


class Position(BaseModel):
    chapter: str = Field(max_length=20)
    seconds: float = Field(ge=0)
    at: float = Field(ge=0)  # cuándo se escuchó: gana lo último, aunque llegue tarde


@app.put("/api/libros/{book_id}/posicion")
def save_position(book_id: str, body: Position, me: Person = Me) -> dict:
    get_chapter(get_book(me, book_id), body.chapter)
    new = body.model_dump() | {"at": min(body.at, time.time())}
    store().change(book_path(me.uid, book_id),
                   lambda b: {"position": new} if new["at"] >= (b.get("position") or {}).get("at", 0) else None)
    return {"ok": True}


@app.get("/api/libros/{book_id}/portada")
def cover(book_id: str, me: Person = Me) -> Response:
    image = (store().get(f"{book_path(me.uid, book_id)}/portada/imagen") or {}).get("jpg") if ID.match(book_id) else None
    if not image:
        raise HTTPException(404, "Sin portada.")
    return Response(image, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=31536000, immutable"})


@app.get("/api/llave")
def key(me: Person = Me) -> dict:
    """Permiso de una hora para que el navegador baje los MP3 derecho de Drive.
    Sirve sólo para los archivos que creó esta app."""
    return {"token": me.drive.token(), "url": "/api/local/{id}" if LOCAL else f"{google.FILES}/{{id}}?alt=media"}


# ----------------------------------------------------------------- muestra --

SAMPLE = ("Había una vez, en un pueblo de la cordillera, un relojero que arreglaba el tiempo. "
          "Cada mañana abría su taller, encendía la estufa y escuchaba.")


class SampleRequest(BaseModel):
    voice: str
    rate: int = Field(0, ge=-50, le=100)
    book: str | None = None


def sample_text(me: Person, book_id: str) -> str:
    """Un pedacito del propio libro: el primer párrafo largo."""
    book = get_book(me, book_id)
    for chapter in libros.included(book)[:3]:
        text = libros.read_text(store(), book_path(me.uid, book_id), chapter["id"])
        if long := next((p for p in text.split("\n\n") if len(p) > 150), None):
            chosen = ""
            for sentence in audio.split_sentences(long):
                if chosen and len(chosen) + len(sentence) > 300:
                    break
                chosen = f"{chosen} {sentence}".strip()
            return chosen[:600]
    return SAMPLE


@app.post("/api/muestra")
async def sample(body: SampleRequest, me: Person = Me) -> Response:
    if body.voice not in engine.voices:
        raise HTTPException(422, "Esa voz no existe.")
    text = await asyncio.to_thread(sample_text, me, body.book) if body.book else SAMPLE
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        path = Path(temp) / "muestra.mp3"
        try:
            await engine.synthesize(text, body.voice, body.rate, path)
        except VoiceError as exc:
            raise HTTPException(503, f"{exc} Probá de nuevo en un rato.") from exc
        return Response(path.read_bytes(), media_type="audio/mpeg")


if LOCAL:
    from fastapi.staticfiles import StaticFiles

    @app.put("/api/local/{file_id}")
    async def local_upload(file_id: str, request: Request) -> dict:
        (drive_for({}).root / file_id).write_bytes(await request.body())
        return {"id": file_id}

    @app.get("/api/local/{file_id}")
    def local_file(file_id: str) -> Response:
        return Response((drive_for({}).root / file_id).read_bytes(), media_type="audio/mpeg")

    app.mount("/", StaticFiles(directory=HERE / "web", html=True))
