"""Genera el audio de a un libro por vez. Se puede pausar, cancelar y reanudar.

La reanudación no depende de recordar "por dónde iba": cada fragmento queda
guardado con un nombre que sale de su contenido. Al volver a empezar, los que ya
están no se piden de nuevo, se haya cortado como se haya cortado.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import Callable
from pathlib import Path

from . import audio, config
from .library import Book, Library
from .voice import OfflineError, VoiceEngine, VoiceError

WAITS = (5, 15, 30, 60, 120, 300)  # segundos entre reintentos
MAX_SERVICE_FAILURES = 8
GAP = 0.5  # respiro entre pedidos, para no saturar el servicio


class Worker:
    def __init__(self, library: Library, engine: VoiceEngine, waits: tuple[float, ...] = WAITS, gap: float = GAP,
                 on_finish: Callable[[Book], None] = lambda book: None):
        self.library, self.engine, self.waits, self.gap = library, engine, waits, gap
        self.on_finish = on_finish
        self.queue: list[str] = []
        self.current: str | None = None
        self.task: asyncio.Task | None = None
        self.progress: dict = {}

    # -- órdenes de la pantalla ---------------------------------------------

    def start(self, book: Book) -> None:
        if book.id == self.current or book.id in self.queue:
            return
        self.queue.append(book.id)
        self._status(book, "cola")
        self._next()

    async def stop(self, book: Book, status: str) -> None:
        """Pausa o cancela. Al cancelar se borran los fragmentos, no los MP3 terminados."""
        if book.id in self.queue:
            self.queue.remove(book.id)
        if book.id == self.current and self.task:
            task = self.task
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if status == "cancelado":
            book.clear_chunks()
        self._status(book, status)

    def resume_all(self) -> None:
        """Al abrir la app sigue con lo que quedó por la mitad."""
        pending = [b for b in self.library.books.values() if b.data["status"] in ("generando", "cola")]
        for book in sorted(pending, key=lambda b: b.data["status"] != "generando"):
            self.start(book)

    async def shutdown(self) -> None:
        """Cierre de la app: el libro queda como "generando" para seguir después."""
        self.queue.clear()
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    # -- por dentro ----------------------------------------------------------

    def _status(self, book: Book, status: str, error: str = "") -> None:
        book.data["status"], book.data["error"] = status, error
        book.save()

    def _next(self) -> None:
        if self.current or not self.queue:
            return
        self.current = self.queue.pop(0)
        self.task = asyncio.create_task(self._run(self.library.books[self.current]))

    async def _run(self, book: Book) -> None:
        try:
            self._status(book, "generando")
            await self.generate(book)
            self.progress["message"] = "Copiando a la nube…"
            await asyncio.to_thread(self.on_finish, book)
            self._status(book, "terminado")
        except asyncio.CancelledError:
            pass  # el estado lo pone quien canceló
        except VoiceError as exc:
            self._status(book, "error", str(exc))
        except Exception as exc:  # disco lleno, archivo abierto por otro programa…
            self._status(book, "error", f"No se pudo guardar el audio: {exc}")
        finally:
            self.current, self.task, self.progress = None, None, {}
            self._next()

    async def generate(self, book: Book) -> None:
        folder = book.work / "fragmentos"
        folder.mkdir(parents=True, exist_ok=True)
        for leftover in [*folder.glob("*.tmp"), *book.folder.glob("*.tmp")]:
            config.discard(leftover)
        used = {c.get("file") for c in book.chapters}
        for orphan in book.folder.glob("~*.mp3"):  # MP3 a medio ubicar de un corte
            if orphan.name not in used:
                config.discard(orphan)
        pending = []
        for chapter in book.included:
            if not book.is_done(chapter):
                chunks = audio.split_chunks(book.text(chapter), audio.chunk_limit(book.data["voice"]))
                if chunks:
                    pending.append((chapter, chunks))
        if not any(c for c in book.included) or (not pending and not any(book.audio_path(c) for c in book.included)):
            raise VoiceError("No hay texto para leer: incluí al menos un capítulo con texto.")
        # Se cuenta el libro entero, para que al reanudar no vuelva a decir 0 %.
        ready = sum(c["chars"] for c in book.included if book.is_done(c))
        total = ready + sum(len(c) for _, chunks in pending for c in chunks)
        done = ready + sum(len(c) for _, chunks in pending for c in chunks if book.chunk_path(c).exists())
        self.progress = {"total": total, "done": done, "message": "", "retry_at": None, "eta": None}
        began, initial = time.monotonic(), done
        for chapter, chunks in pending:
            self.progress["chapter"] = chapter["title"]
            for chunk in chunks:
                if book.chunk_path(chunk).exists():
                    continue
                await self._fetch(book, chunk)
                done += len(chunk)
                self.progress["done"] = done
                self.progress["eta"] = (time.monotonic() - began) / (done - initial) * (total - done)
                await asyncio.sleep(self.gap)
            self.progress["message"] = "Armando el MP3…"
            signature = book.signature(chapter)
            parts = [(book.chunk_path(c), json.loads(book.chunk_path(c).with_suffix(".json").read_text("utf-8")),
                      c.endswith("\n")) for c in chunks]
            target = book.folder / f"~{chapter['id']}.mp3"
            length = await asyncio.to_thread(audio.join_chunks, parts, target)
            old = book.audio_path(chapter)
            if old and old != target:
                old.unlink()
            chapter.update(file=target.name, signature=signature, duration=round(length, 1))
            chapter.pop("tags", None)
            await asyncio.to_thread(book.organize)
            self.progress["message"] = ""
        await asyncio.to_thread(book.organize)
        book.clear_chunks()

    async def _fetch(self, book: Book, chunk: str) -> None:
        """Pide un fragmento. Sin internet insiste siempre; si falla el servicio, se rinde."""
        dest = book.chunk_path(chunk)
        failures = attempt = 0
        while True:
            tmp = dest.with_name(f"{uuid.uuid4().hex}.tmp")
            try:
                sentences = await self.engine.synthesize(chunk.strip(), book.data["voice"], book.data["rate"], tmp)
                await asyncio.to_thread(self._check, tmp, chunk, book.data["rate"])
                pauses = audio.paragraph_starts(chunk, sentences)
                dest.with_suffix(".json").write_text(json.dumps(pauses), encoding="utf-8")
                await asyncio.to_thread(config.replace_file, tmp, dest)  # va último: si el MP3 está, el fragmento está completo
                self.progress.update(message="", retry_at=None)
                return
            except VoiceError as exc:
                if not isinstance(exc, OfflineError):
                    failures += 1
                    if failures >= MAX_SERVICE_FAILURES:
                        raise VoiceError(f"{exc} Se probó {failures} veces con el texto que empieza "
                                         f"“{chunk.strip()[:60]}…”. Lo hecho está guardado: tocá Reanudar más tarde.") from exc
                wait = self.waits[min(attempt, len(self.waits) - 1)]
                attempt += 1
                self.progress.update(message=str(exc), retry_at=time.time() + wait)
                await asyncio.sleep(wait)
            finally:
                config.discard(tmp)

    @staticmethod
    def _check(path: Path, chunk: str, rate: int) -> None:
        try:
            seconds = audio.duration(path)
        except Exception as exc:
            raise VoiceError("El audio llegó dañado.") from exc
        if not audio.plausible(chunk, seconds, rate):
            raise VoiceError("El audio llegó incompleto.")
