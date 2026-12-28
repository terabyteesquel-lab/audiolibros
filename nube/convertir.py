"""Convierte un libro de a tandas cortas.

Vercel corta cada tarea a los 5 minutos. Por eso una tanda trabaja unos 3, deja
todo guardado y llama a la siguiente. Si una se corta, la que viene ve qué
fragmentos ya están y sigue desde ahí: no se recuerda ningún "por dónde iba".
"""

from __future__ import annotations

import asyncio
import hashlib
import tempfile
import time
import uuid
from pathlib import Path

from app import audio
from app.voice import VoiceEngine, VoiceError

from .datos import Store
from .drive import Drive, DriveError, PermissionLost
from .libros import file_name, has_audio, included, is_current, read_text, signature, stamp

TURN = 190        # segundos pidiendo voz antes de pasarle la posta a otra tanda
LIMIT = 270       # después de esto no se empieza nada nuevo (Vercel corta a los 300)
LEASE = 320       # cuánto se reserva el libro: si la tanda muere, otra lo puede tomar después
PARALLEL = 3
WAITS = (3, 10, 25)
MAX_FAILURES = 4  # tandas seguidas sin lograr nada antes de avisar


class Stopped(Exception):
    """Se pausó, se canceló o se borró mientras trabajaba."""


def chunk_key(book: dict, chunk: str) -> str:
    return hashlib.sha256(f"{book['voice']}|{book['rate']}|{chunk}".encode()).hexdigest()[:24]


class Turn:
    """Una tanda de trabajo sobre un libro."""

    def __init__(self, store: Store, drive: Drive, engine: VoiceEngine, path: str, waits=WAITS, turn=TURN):
        self.store, self.drive, self.engine, self.path = store, drive, engine, path
        self.waits, self.turn = waits, turn
        self.me, self.began = uuid.uuid4().hex, time.monotonic()
        self.reporting = asyncio.Lock()  # las lecturas en paralelo anotan de a una: si no, se traban entre ellas

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self.began

    async def run(self) -> bool:
        """Devuelve True si queda trabajo para otra tanda."""
        if not await asyncio.to_thread(self.store.change, self.path, self._take):
            return False
        try:
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
                self.temp = Path(temp)
                more = await self._work()
            fields = {} if more else {"status": "terminado", "error": "", "progress": {}}
        except Stopped:
            more, fields = False, {}
        except PermissionLost as exc:
            more, fields = False, {"status": "error", "error": str(exc)}
        except (VoiceError, DriveError, ValueError) as exc:
            failures = (await asyncio.to_thread(self.store.get, self.path) or {}).get("failures", 0) + 1
            more = failures < MAX_FAILURES and "lleno" not in str(exc)
            fields = {"failures": failures} if more else {
                "failures": 0, "status": "error", "error": f"{exc} Lo hecho está guardado: tocá Reanudar más tarde."}

        def release(book: dict) -> dict | None:
            if book.get("lease") != self.me:
                return None
            # Si la persona lo pausó en el medio, manda lo que eligió la persona.
            return {"lease_until": 0} | (fields if book["status"] == "generando" else {})

        await asyncio.to_thread(self.store.change, self.path, release)
        return more

    def _take(self, book: dict) -> dict | None:
        if book["status"] != "generando" or book.get("lease_until", 0) > time.time():
            return None
        return {"lease": self.me, "lease_until": time.time() + LEASE}

    async def _work(self) -> bool:
        book = await asyncio.to_thread(self.store.get, self.path)
        fragments = dict(await asyncio.to_thread(self.store.list, f"{self.path}/fragmentos"))
        plan: list[tuple[dict, list[str]]] = []
        for chapter in included(book):
            if is_current(book, chapter):
                continue
            chunks = []
            if not has_audio(book, chapter):
                text = await asyncio.to_thread(read_text, self.store, self.path, chapter["id"])
                chunks = audio.split_chunks(text, audio.chunk_limit(book["voice"]))
                if not chunks:
                    continue  # un capítulo sin letras no tiene nada para leer
            plan.append((chapter, chunks))
        if not plan and not any(c.get("file") for c in included(book)):
            raise ValueError("No hay texto para leer: incluí al menos un capítulo con texto.")

        waiting = [c for _, chunks in plan for c in chunks]
        ready = sum(c["chars"] for c in included(book) if has_audio(book, c))
        self.total = ready + sum(map(len, waiting))
        self.done = self.initial = ready + sum(len(c) for c in waiting if chunk_key(book, c) in fragments)

        for chapter, chunks in plan:
            missing = {chunk_key(book, c): c for c in chunks if chunk_key(book, c) not in fragments}
            if missing:
                fragments |= await self._fetch_all(book, chapter, missing)
                if any(key not in fragments for key in missing):
                    return True
            if self.elapsed > 20 and self.elapsed + 15 + 0.04 * chapter["estimate"] > LIMIT:
                return True  # armar este MP3 no entra en lo que queda: que lo haga la próxima
            await self._report(chapter, "Armando el MP3…")
            await asyncio.to_thread(self._build, book, chapter, chunks, fragments)
        await asyncio.to_thread(self._clean, book)
        return False

    # -- voz -------------------------------------------------------------------

    async def _fetch_all(self, book: dict, chapter: dict, missing: dict[str, str]) -> dict[str, dict]:
        if not book.get("work"):
            book["work"] = await asyncio.to_thread(self.drive.folder, "En proceso (se borra solo)", book["folder"])
            await asyncio.to_thread(self.store.update, self.path, {"work": book["work"]})
        queue, made = list(missing.items()), {}
        await self._report(chapter)

        async def reader() -> None:
            while queue and self.elapsed < self.turn:
                key, chunk = queue.pop(0)
                try:
                    made[key] = await self._fetch(book, key, chunk)
                except VoiceError:
                    if self.elapsed + self.waits[-1] < self.turn or self.done == self.initial:
                        raise
                    return  # se acabó el tiempo y la tanda avanzó: este lo pide la próxima
                self.done += len(chunk)
                await self._report(chapter)

        tasks = [asyncio.create_task(reader()) for _ in range(PARALLEL)]
        try:
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        return made

    async def _fetch(self, book: dict, key: str, chunk: str) -> dict:
        dest = self.temp / f"{key}.mp3"
        for wait in (*self.waits, None):
            try:
                sentences = await self.engine.synthesize(chunk.strip(), book["voice"], book["rate"], dest)
                try:
                    seconds = await asyncio.to_thread(audio.duration, dest)
                except Exception as exc:
                    raise VoiceError("El audio llegó dañado.") from exc
                if not audio.plausible(chunk, seconds, book["rate"]):
                    raise VoiceError("El audio llegó incompleto.")
                break
            except VoiceError:
                if wait is None or self.elapsed + wait >= self.turn:
                    raise  # sin tiempo para otro intento antes de que Vercel corte
                await asyncio.sleep(wait)
        file_id = await asyncio.to_thread(self.drive.upload, dest, f"{key}.mp3", book["work"])
        fragment = {"file": file_id, "pauses": audio.paragraph_starts(chunk, sentences)}
        # Se anota al final: si está anotado, el sonido está completo en Drive.
        await asyncio.to_thread(self.store.set, f"{self.path}/fragmentos/{key}", fragment)
        return fragment

    async def _report(self, chapter: dict, message: str = "") -> None:
        """Avisa cómo va y, de paso, se fija si hay que parar."""
        def write(book: dict) -> dict | None:
            if book["status"] != "generando" or book.get("lease") != self.me:
                return None
            new = self.done - self.initial
            eta = self.elapsed / new * (self.total - self.done) if new > 3000 else None  # con muy poco hecho, el cálculo disparata
            return {"progress": {"total": self.total, "done": self.done, "chapter": chapter["title"],
                                 "message": message, "eta": eta}} | ({"failures": 0} if new else {})

        async with self.reporting:
            if not await asyncio.to_thread(self.store.change, self.path, write):
                raise Stopped

    # -- armado ----------------------------------------------------------------

    def _build(self, book: dict, chapter: dict, chunks: list[str], fragments: dict[str, dict]) -> None:
        target = self.temp / f"{chapter['id']}.mp3"
        old, wanted, label = chapter.get("file"), signature(book, chapter), stamp(book, chapter)
        if chunks:
            parts = []
            for chunk in chunks:
                key = chunk_key(book, chunk)
                piece = self.temp / f"{key}.mp3"
                if not piece.exists():
                    self.drive.download(fragments[key]["file"], piece)
                parts.append((piece, fragments[key]["pauses"], chunk.endswith("\n")))
            length = round(audio.join_chunks(parts, target), 1)
        else:  # el audio sirve: sólo cambiaron el nombre o el número
            self.drive.download(old, target)
            length = chapter["duration"]
        cover = self.temp / "portada.jpg"
        if not cover.exists():
            image = (self.store.get(f"{self.path}/portada/imagen") or {}).get("jpg")
            if image:
                cover.write_bytes(image)
        audio.write_tags(target, title=label[0], book=label[1], author=label[2], number=label[3], total=label[4],
                         cover=cover)
        # Siempre un archivo nuevo: si algo falla a mitad de camino, el anterior sigue sano.
        new = self.drive.upload(target, file_name(book, chapter), book["folder"])
        fields = {"file": new, "signature": wanted, "stamp": label, "duration": length}

        def commit(fresh: dict) -> dict | None:
            for item in fresh["chapters"]:
                if item["id"] == chapter["id"] and item["include"] and signature(fresh, item) == wanted:
                    item.update(fields)
                    return {"chapters": fresh["chapters"]}
            return None

        if not self.store.change(self.path, commit):
            self.drive.delete(new)
            raise Stopped
        if old:
            self.drive.delete(old)
        for path in self.temp.glob("*.mp3"):
            path.unlink()

    def _clean(self, book: dict) -> None:
        clear_fragments(self.store, self.drive, self.path, book)


def clear_fragments(store: Store, drive: Drive, path: str, book: dict) -> None:
    for key, _ in store.list(f"{path}/fragmentos"):
        store.delete(f"{path}/fragmentos/{key}")
    if book.get("work"):
        store.update(path, {"work": None})
        drive.delete(book["work"])  # en Drive, borrar la carpeta borra lo de adentro
